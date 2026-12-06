# -*- coding: utf-8 -*-
"""NVIDIA driver installation engine.

How it works: for the selected method (nvk / repo / run) and distribution
family, ONE bash script is generated and run via pkexec — the user enters
the password only once. The script prints markers:
    @STEP@ desc   — start of the next step (the GUI updates the progress bar)
    @ERROR@ desc   — human-readable error description before aborting
    @SUCCESS@      — all steps finished
The entire output goes to the live log in the GUI and to the installation
history file.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass

try:
    from PySide6.QtCore import QThread, Signal
except ImportError:
    # The CLI version (a separate project) imports build_plan and _ROOT_RUNNER
    # from here without Qt installed — the stubs allow the module to load, and
    # the InstallThread class simply isn't used then (the GUI always has PySide6)
    QThread = object

    def Signal(*_args, **_kwargs):  # noqa: N802 — Qt API stub
        return None

from app.i18n import tr, tr_prefix

from . import gpu, history, nvidia_versions, utils
from .distro import DistroInfo


@dataclass
class InstallOptions:
    """Installation parameters chosen by the user in the GUI."""

    method: str                 # "nvk" | "repo" | "run"
    distro: DistroInfo
    open_modules: bool = False  # open kernel modules (Turing+)
    run_version: str = ""       # version for the "run" method, e.g. "580.95.05"
    repo_package: str = ""      # package for Kubuntu/Mint, e.g. "nvidia-driver-580"
    repo_source: str = ""       # plain Debian: "debian" (non-free) | "nvidia"
    use_backports: bool = False  # NVK on plain Debian with RTX 50xx
    boot_report: bool = False   # boot report service (opt-in from Settings)
    snapshot: bool = False      # Timeshift snapshot first (opt-in, install page)
    gpu_name: str = ""          # detected card model — G0X generation pick on openSUSE
    gpu_pci_id: str = ""        # PCI device ID (e.g. "2c05") — fallback when the name is generic
    # Secure Boot on: hash of the one-time MOK password (`mokutil
    # --generate-hash`, made by the GUI). Empty = no enrollment step.
    mok_password_hash: str = ""
    # Secure Boot on, Ubuntu-based repo method: the kernel modules prebuilt
    # and signed by Canonical instead of DKMS — see _ubuntu_signed_install.
    ubuntu_signed_modules: bool = False
    # Debian family, .run, i386 not enabled: the user agreed in the GUI to
    # `dpkg --add-architecture i386`, so the driver's 32-bit libraries go in
    enable_i386: bool = False


# Runs a script supplied on standard input (the pkexec path).
# Root rewrites the script from the pipe into its OWN temporary file (0600,
# root) and only then executes it — the contents cannot be swapped between
# authorization and execution (TOCTOU), as they could with a user file in
# /tmp. Executing from a file (not `bash -s`) leaves stdin at EOF, so no step
# will "eat" the rest of the script if it happens to read standard input.
_ROOT_RUNNER = (
    'tmp="$(mktemp)" && cat > "$tmp" && bash "$tmp"; rc=$?; rm -f "$tmp"; exit $rc'
)

# Last resort when the script stops with an error. Several plans take the old
# driver away before a step that can fail (the .run installer not building on
# a new kernel, a package manager without network): the module is gone, while
# a nouveau blacklist written by an earlier installation still sits in
# /etc/modprobe.d — the next boot has no driver at all, a black screen or a
# desktop on the CPU. Conditioned on the state, not on where the script
# stopped: only when NO installed kernel has an nvidia module any more are the
# blacklist files of this program and of nvidia-installer removed, so nouveau
# can take the card again (a blacklist in the root filesystem is what stops
# udev from loading it; the copy inside an old initramfs does not matter after
# the root switch). With a module still in place — the old driver untouched, or
# the new one already installed — nothing changes. Blacklists owned by
# distribution packages are left alone. The marker lets the GUI say so.
_RESCUE_FILES = (
    "/etc/modprobe.d/blacklist-nouveau.conf",
    "/etc/modprobe.d/nvidia-installer-disable-nouveau.conf",
    "/usr/lib/modprobe.d/nvidia-installer-disable-nouveau.conf",
)
_RESCUE_FUNC = """nv_rescue() {
  local k f removed=""
  command -v modinfo >/dev/null 2>&1 || return 0
  for k in /lib/modules/*/; do
    modinfo -k "$(basename "$k")" nvidia >/dev/null 2>&1 && return 0
  done
  for f in %s; do
    [ -f "$f" ] || continue
    rm -f "$f" && removed=1
  done
  if [ -n "$removed" ]; then
    echo "No nvidia module is left for any kernel — the nouveau blacklist was removed, the system will start on nouveau"
    echo "@NOUVEAU_RESTORED@"
  fi
  return 0
}""" % " ".join(_RESCUE_FILES)

# Header of every generated script — helper functions and non-interactive mode
_SCRIPT_HEADER = """#!/bin/bash
# Script generated automatically by NVIDIA Driver Installer.
set -o pipefail
export DEBIAN_FRONTEND=noninteractive
step() { echo "@STEP@ $1"; }
""" + _RESCUE_FUNC + """
error() { echo "@ERROR@ $1"; nv_rescue; exit 1; }
"""

# modprobe configuration for the NVIDIA driver: nouveau blacklist + KMS (Wayland)
_MODPROBE_CONFIG = """mkdir -p /etc/modprobe.d
cat > /etc/modprobe.d/blacklist-nouveau.conf <<'EOF'
# Generated by NVIDIA Driver Installer - nouveau driver blacklist
blacklist nouveau
options nouveau modeset=0
EOF
cat > /etc/modprobe.d/nvidia-modeset.conf <<'EOF'
# Generated by NVIDIA Driver Installer - KMS for NVIDIA (Wayland)
options nvidia_drm modeset=1 fbdev=1
EOF
# Our early-KMS-for-nouveau configuration has to go — with the NVIDIA driver
# in place, forcing nouveau into the initramfs would put two drivers for the
# same card in there. Only files we generated ourselves are removed.
rm -f /etc/dracut.conf.d/10-nouveau-installer.conf
rm -f /etc/mkinitcpio.conf.d/10-nouveau-installer.conf
MODLIST=/etc/initramfs-tools/modules
if [ -f "$MODLIST" ]; then
  sed -i '/^# nvidia-driver-installer: early KMS for nouveau$/,+1d' "$MODLIST"
fi
true"""

# nvidia_drm has the fbdev parameter only since the 545 branch (545.23.06
# release notes: framebuffer console with modeset=1 and fbdev=1; on by
# default since 570.124.04). Legacy 470/390/340 drivers do not know it — the
# kernel ignores it with an "unknown parameter" warning in the log, which only
# misleads when troubleshooting. Those branches get modeset=1 alone; every
# other plan keeps the config above unchanged.
_MODPROBE_CONFIG_LEGACY = _MODPROBE_CONFIG.replace(
    "options nvidia_drm modeset=1 fbdev=1", "options nvidia_drm modeset=1")
_FBDEV_MIN_MAJOR = 545


def _modprobe_config(opts: "InstallOptions") -> str:
    """Modprobe config for the driver branch the plan installs."""
    major = 0
    if opts.method == "run":
        m = re.match(r"(\d+)", opts.run_version or "")
        major = int(m.group(1)) if m else 0
    elif opts.distro.ubuntu_based:
        m = re.search(r"-(\d{3})(?:-|$)", opts.repo_package or "")
        major = int(m.group(1)) if m else 0
    elif opts.distro.family == "suse":
        gens = _suse_generations(opts.gpu_name, opts.gpu_pci_id)
        if gens and all(g in ("G03", "G04", "G05") for g in gens):
            major = 470  # legacy generations: 470 / 390 / 340
    legacy = 0 < major < _FBDEV_MIN_MAJOR
    return _MODPROBE_CONFIG_LEGACY if legacy else _MODPROBE_CONFIG

# Removes our configuration (for the NVK method, where nouveau should work).
# Additionally: orphaned dracut files forcing nvidia modules into initramfs
# (force_drivers/add_drivers) — left behind by distribution tools
# (e.g. nvidia-inst on EndeavourOS creates /etc/dracut.conf.d/eos_nvidia_open.conf,
# which no package or hook cleans up; the EndeavourOS 2026-07-05 case).
# After the driver is uninstalled such a file tells dracut to force nonexistent
# modules (FAILED during build) and writes rd.driver.pre=nvidia into the
# initramfs cmdline — load errors on every boot. We only remove files whose
# content actually forces nvidia modules (conditioned on system state, not the
# distribution name); without such files the loop changes nothing.
#
# The same problem on the Debian side comes from /etc/initramfs-tools/modules:
# the nvidia packages list the modules there so that they land in the initramfs.
# Once the driver is gone the entries remain and every initramfs rebuild spits
# out "could not get modinfo from 'nvidia'" plus libkmod errors, for each
# installed kernel — Ubuntu 26.04 (dracut as the initramfs-tools backend),
# 2026-08-11. Only whole lines with our four modules are removed, so entries
# added by the user survive; without the file the step changes nothing.
_REMOVE_MODPROBE_CONFIG = (
    "rm -f /etc/modprobe.d/blacklist-nouveau.conf"
    " /etc/modprobe.d/nvidia-modeset.conf"
    " /etc/modprobe.d/nvidia-drm.conf"
    " /etc/modprobe.d/nvidia-installer-disable-nouveau.conf"
    " /usr/lib/modprobe.d/nvidia-installer-disable-nouveau.conf\n"
    "for f in /etc/dracut.conf.d/*.conf; do\n"
    '  [ -e "$f" ] || continue\n'
    "  if grep -qE '^[^#]*(force_drivers|add_drivers)[+ ]?=.*nvidia' \"$f\"; then\n"
    '    echo "Removing NVIDIA module forcing in the dracut configuration: $f"\n'
    '    rm -f "$f"\n'
    "  fi\n"
    "done\n"
    "MODLIST=/etc/initramfs-tools/modules\n"
    "NVMOD='^[[:space:]]*nvidia(_drm|_modeset|_uvm)?([[:space:]].*)?$'\n"
    'if [ -f "$MODLIST" ] && grep -qE "$NVMOD" "$MODLIST"; then\n'
    '  echo "Removing NVIDIA module entries from $MODLIST"\n'
    '  sed -i -E "/$NVMOD/d" "$MODLIST"\n'
    "fi\n"
    "true"
)

# Removes NVIDIA driver forcing in environment variables — left behind by
# other tools (e.g. nvidia-driver-manager). Without the NVIDIA driver they
# break EGL initialization and the desktop falls back to CPU software rendering
_REMOVE_GL_ENV = """rm -f /etc/environment.d/99-nvidia-wayland.conf
if [ -f /etc/environment ]; then
  sed -i -E '/^(GBM_BACKEND|__GLX_VENDOR_LIBRARY_NAME|__EGL_VENDOR_LIBRARY_FILENAMES|__EGL_VENDOR_LIBRARY_FILELIST|LIBVA_DRIVER_NAME|VDPAU_DRIVER)=.*nvidia/d' /etc/environment
fi
true"""

# Removes nvidia-drm parameters from the kernel command line — a leftover from
# the proprietary driver. A non-critical step: errors don't abort the installation
_REMOVE_KERNEL_PARAMS = """if [ -f /etc/default/grub ] && grep -qE 'nvidia[-_]drm\\.' /etc/default/grub; then
  sed -i -E 's/ ?nvidia[-_]drm\\.[a-z]+=[0-9]+//g' /etc/default/grub
  if command -v update-grub >/dev/null 2>&1; then update-grub || true
  elif command -v grub2-mkconfig >/dev/null 2>&1; then grub2-mkconfig -o /boot/grub2/grub.cfg || true
  elif command -v grub-mkconfig >/dev/null 2>&1; then grub-mkconfig -o /boot/grub/grub.cfg || true
  fi
fi
if command -v grubby >/dev/null 2>&1; then
  grubby --update-kernel=ALL --remove-args="nvidia-drm.modeset=1 nvidia-drm.fbdev=1 nvidia_drm.modeset=1 nvidia_drm.fbdev=1" 2>/dev/null || true
fi
true"""

# Blacklists the experimental nova driver (nova_core + nova_drm). Its PCI
# aliases match every NVIDIA display device, the same as nouveau and nvidia,
# so udev loads it too and whichever probes first gets the card. Since 7.2 it
# knows Blackwell (GB20x) and wins — but it has no display support yet, so
# the desktop is left with simpledrm only and the greeter hangs (Pop!_OS
# 24.04, kernel 7.2.6, RTX 5070 Ti, 2026-11-02; on 7.0 it logged
# "Unsupported chipset" and backed off). It would take the card from the
# proprietary driver the same way. Needed by both methods, so the NVK
# removal step leaves the file alone. Conditioned on the state: written only
# when an installed kernel ships the module, otherwise nothing changes.
# Remove the file by hand once nova gains real display support.
_BLOCK_NOVA = """NOVA=$(find /lib/modules /usr/lib/modules -name 'nova-core.ko*' -o -name 'nova_core.ko*' 2>/dev/null | head -n1)
if [ -n "$NOVA" ]; then
  mkdir -p /etc/modprobe.d
  cat > /etc/modprobe.d/blacklist-nova.conf <<'EOF'
# Generated by NVIDIA Driver Installer - experimental nova driver blacklist
# (no display support yet; it takes the card from nouveau/nvidia since 7.2).
# Delete this file once nova officially supports your card.
blacklist nova_core
blacklist nova_drm
EOF
  echo "Blacklisted the nova driver (module found: $NOVA)"
fi
true"""

# Forces nouveau into the initramfs (early KMS). Without it nouveau is loaded
# only later, by udev, and on RTX cards finishes initializing the GSP firmware
# around the 9th second of boot — exactly when the display manager starts the
# autologin session. The session then loses the race for the GPU: SDDM logs
# "sddm-helper (--autologin) crashed (exit code 1)" and brings up the greeter
# instead, so instead of the desktop the user gets a login screen (openSUSE
# Tumbleweed + RTX 5070 Ti, 2026-09-18: nouveau took over fb0 at 9.732 s,
# sddm-helper died at 9.744 s — 12 ms later; with the driver from the repo the
# same machine has a 1.2 s margin and the autologin goes through).
# Conditioned on the actual state: without the nouveau module, and on a system
# whose initramfs generator we do not recognise, the step changes nothing.
_FORCE_NOUVEAU_EARLY_KMS = """if ! modinfo nouveau >/dev/null 2>&1; then
  echo "WARNING: no nouveau module for the running kernel"
  echo "         — skipping early KMS (the desktop may start before the GPU)"
else
  if command -v dracut >/dev/null 2>&1 && [ -d /etc/dracut.conf.d ]; then
    cat > /etc/dracut.conf.d/10-nouveau-installer.conf <<'EOF'
# Generated by NVIDIA Driver Installer - early KMS for nouveau
force_drivers+=" nouveau "
EOF
  fi
  if command -v mkinitcpio >/dev/null 2>&1 && [ -d /etc/mkinitcpio.conf.d ]; then
    cat > /etc/mkinitcpio.conf.d/10-nouveau-installer.conf <<'EOF'
# Generated by NVIDIA Driver Installer - early KMS for nouveau
MODULES+=(nouveau)
EOF
  fi
  MODLIST=/etc/initramfs-tools/modules
  if [ -f "$MODLIST" ] && ! grep -qE '^[[:space:]]*nouveau[[:space:]]*$' "$MODLIST"; then
    { echo '# nvidia-driver-installer: early KMS for nouveau'
      echo nouveau; } >> "$MODLIST"
  fi
fi
true"""

# Checks for GSP firmware presence — without it nouveau won't drive RTX cards
# (Turing and newer); only a warning, on older cards GSP does not exist.
# Only the nouveau layout counts: a chip directory with a gsp subdirectory
# (nvidia/gb202/gsp/gsp-570.144.bin). The closed driver's own firmware
# (nvidia/550.163.01/gsp_ga10x.bin) stays behind after switching to NVK and
# used to satisfy the old `-name 'gsp*'` pattern — a false "present"
# (the same fix testy/weryfikacja.sh got on 2026-09-16).
_GSP_FIRMWARE_CHECK = (
    "find /lib/firmware/nvidia -mindepth 2 -maxdepth 2 -type d -name gsp"
    " 2>/dev/null | grep -q ."
    ' || echo "WARNING: no GSP firmware files in /lib/firmware/nvidia'
    ' — on RTX cards nouveau will not start"\ntrue'
)

# Checks for the nouveau module for the running kernel — without it, after the
# NVIDIA driver is uninstalled the desktop falls back to CPU rendering
_NOUVEAU_MODULE_CHECK = (
    "modinfo nouveau >/dev/null 2>&1"
    ' || echo "WARNING: no nouveau module for the running kernel'
    ' — the desktop may fall back to CPU software rendering"\ntrue'
)

# Fedora: the nouveau module lives in the kernel-modules package, which may be
# missing — installing akmod-nvidia can pull in a new kernel only partially
# (kernel-core and kernel-devel as dependencies, without kernel-modules). After
# switching to NVK such a kernel comes up with no GPU driver at all. Install
# kernel-modules for every installed kernel that is missing nouveau.
_NOUVEAU_KERNEL_MODULES_FEDORA = """for k in /lib/modules/*/; do
  k="$(basename "$k")"
  [ -e "/lib/modules/$k/vmlinuz" ] || continue
  modinfo -k "$k" nouveau >/dev/null 2>&1 && continue
  dnf -y install "kernel-modules-$k" || echo "WARNING: failed to install the kernel-modules-$k package"
done
true"""

# Nobara: its own repository (nobara-nvidia-production) provides akmod-nvidia
# in a version newer than RPMFusion, but userspace is packaged the negativo17
# way (nvidia-driver*), not the RPMFusion way (xorg-x11-drv-nvidia*). The fixed
# list "akmod-nvidia xorg-x11-drv-nvidia-cuda" then mixes two stacks: the kernel
# module comes from the distribution repo (the higher version wins), the CUDA
# libraries from RPMFusion (the only provider of that name), and the actual GL
# driver (libGLX_nvidia) is not installed at all — the desktop falls back to
# llvmpipe, nvidia-smi reports "Driver/library version mismatch" (the Nobara 43
# case, 2026-07-03). We condition the package set on the repository state, not
# the distribution name: if the latest akmod-nvidia has an nvidia-driver
# counterpart in the same version, and xorg-x11-drv-nvidia in that version does
# not exist, we install the native set (first removing any xorg-x11-drv-nvidia*
# leftovers — the same files under different package names cause conflicts). On
# plain Fedora nvidia-driver does not exist in any repository, the condition
# does not hold and the set stays exactly as before.
_FEDORA_REPO_INSTALL = """PKGS="akmod-nvidia xorg-x11-drv-nvidia-cuda"
AKMOD_V="$(dnf -q repoquery --qf '%{version}\\n' akmod-nvidia 2>/dev/null | sort -V | tail -n1)"
if [ -n "$AKMOD_V" ] \\
   && dnf -q repoquery --qf '%{version}\\n' nvidia-driver 2>/dev/null | grep -qxF "$AKMOD_V" \\
   && ! dnf -q repoquery --qf '%{version}\\n' xorg-x11-drv-nvidia 2>/dev/null | grep -qxF "$AKMOD_V"; then
  echo "The distribution repository packages the driver as nvidia-driver ($AKMOD_V) — installing the native set"
  PKGS="akmod-nvidia nvidia-driver nvidia-driver-cuda"
  dnf -y remove 'xorg-x11-drv-nvidia*' 2>/dev/null || true
fi
dnf -y install $PKGS || error "Instalacja pakietów nie powiodła się\""""

# openSUSE: the driver generation (G06, G07, ...) changes over time — NVIDIA
# retires architectures into legacy generations, so a hardcoded name would rot.
# openSUSE driver generations (G0X) are driver BRANCHES with overlapping,
# mutually exclusive card ranges — the newest generation present in the repo
# is NOT automatically right for the card (G07 = Turing+ only; a Pascal card
# offered G07 would get a driver that does not support it). The allowed list
# is therefore computed from the DETECTED CARD's architecture (gpu.py) and
# only then narrowed by repository availability, newest first. zypper's own
# modalias autoselection (`zypper inr`) was verified on live Tumbleweed
# 2026-07-15 and rejected: restricted to the NVIDIA repo it selects nothing
# (the signed kmp lives in the OSS repo), and unrestricted it picks the older
# G06 branch and drags in unrelated system recommends (snapper, btrfs tools).
# Unrecognized card names are treated like new cards (by far the most common
# case). Legacy architectures map 1:1 to their openSUSE generation
# (470→G05, 390→G04, 340→G03); if the repo no longer ships it, the loop ends
# in a clear error and such cards are steered to the legacy .run path anyway.
def _suse_generations(gpu_name: str, gpu_pci_id: str = "") -> list[str]:
    """G0X generations allowed for the detected card, newest first."""
    if not gpu_name or gpu.is_turing_or_newer(gpu_name, gpu_pci_id):
        return ["G09", "G08", "G07", "G06"]
    info = gpu.recommended_driver_info(gpu_name, gpu_pci_id)
    if info["max_major"] == 580:        # Maxwell/Pascal/Volta — G07+ excluded
        return ["G06"]
    legacy_gen = {"470": "G05", "390": "G04", "340": "G03"}.get(info["legacy"] or "")
    if legacy_gen:
        return [legacy_gen]
    # A non-empty name with an UNRECOGNIZED architecture (e.g. the placeholder
    # "NVIDIA (nieznany model, ID …)" when neither nvidia-smi nor vulkaninfo
    # could name the card) — treat like a new card, same as the empty name:
    # capping such a card at G06 would rot once cards outgrow the 580 branch.
    return ["G09", "G08", "G07", "G06"]


# openSUSE ships the driver packages with modalias supplements, so a plain
# `zypper dup` INSTALLS them by itself the moment an NVIDIA card is present and
# the NVIDIA repository is enabled (openSUSE-repos-*-NVIDIA enables it without
# being asked). Next to a .run installation that is a trap: the packages land
# beside it, the kmp is built only for the NEW kernel, while every library
# symlink still points at the .run version. The module and userspace then come
# from two different driver releases — EGL fails to initialize, the compositor
# crashes in a loop and the machine boots to a black screen. Verified on live
# Tumbleweed: .run 595.84 from July met packaged 580.178.04 from a September
# `dup` (see the "Usuwanie sterownika z pliku .run" step, which only guards the
# reverse order — our own repo installation).
#
# Locks are the openSUSE-sanctioned defence: a locked name is not pulled in by
# supplements and not updated. They are set right after a successful .run
# installation and lifted wherever we hand the card back to packages (repo
# method, NVK) or wipe the driver. Patterns are name globs, so they also cover
# generations that do not exist yet. libnvidia-egl-gbm1 / -egl-wayland1 are
# deliberately NOT locked — they are independent projects, not tied to the
# driver release, and locking them would block unrelated updates.
_SUSE_LOCK_PATTERNS = "'nvidia*' 'libnvidia-gpucomp*' 'x11-video-nvidia*'"

_SUSE_ADD_LOCKS = (
    f"zypper -n al {_SUSE_LOCK_PATTERNS} >/dev/null 2>&1 || true\n"
    'echo "NVIDIA packages locked in zypper — a system update will no longer'
    ' install a second driver next to the .run one."\n'
    'echo "To lift the lock: zypper rl \'nvidia*\' \'libnvidia-gpucomp*\''
    ' \'x11-video-nvidia*\'"'
)

# Lifting a lock that was never set is not an error for us — hence `|| true`
# and the silent output; without locks the step is a no-op.
_SUSE_REMOVE_LOCKS = f"zypper -n rl {_SUSE_LOCK_PATTERNS} >/dev/null 2>&1 || true"


# The generation comes from _suse_generations() (card architecture ceiling)
# narrowed by the repository state, per the official SDB:NVIDIA_drivers
# packaging: open kernel modules = nvidia-open-driver-G0X-signed-kmp-FLAVOR
# (signed for Secure Boot; in the openSUSE OSS repo), proprietary =
# nvidia-driver-G0X-kmp-FLAVOR (NVIDIA repo). Userspace for both:
# nvidia-video-G0X + nvidia-compute-utils-G0X (--recommends pulls in the GL
# libraries), and those live only in the NVIDIA repo.
#
# A generation is usable only when BOTH halves are present, and the two repos
# are not in step: Leap 16.0 ships the G07 open kmp but no nvidia-video-G07
# (userspace stops at G06), while on Tumbleweed the proprietary line stops at
# G06 even though G07 userspace exists. Picking the generation from one half
# alone therefore lands on a set that cannot be installed — hence one loop
# that accepts a generation only when its userspace AND a matching kmp exist.
#
# The kmp suffix is the kernel flavor (the tail of `uname -r`): kmp-default
# fits only kernel-default, and Tumbleweed also ships kernel-longterm, Leap
# 16.1 kernel-rt, Leap 15.6 kernel-azure — each with its own kmp. Installing
# kmp-default on such a system makes zypper drag in kernel-default instead of
# building for the running kernel. The exact flavor is tried first, then
# -kmp-meta (the variant SUSE recommends, which resolves the flavor itself but
# can be ambiguous between the cuda and non-cuda kmp), then -kmp-default as a
# last resort for an unusual flavor with no package of its own.
def _suse_repo_install(open_modules: bool, generations: list[str]) -> str:
    """zypper installation script: generation detection + the package set."""
    if open_modules:
        prefix, kmp_infix = "nvidia-open-driver", "signed-kmp"
        conflict = "'^nvidia-driver-G0[0-9]+-kmp'"
    else:
        prefix, kmp_infix = "nvidia-driver", "kmp"
        conflict = "'^nvidia-open-driver-'"
    kmp_candidates = " ".join(
        f'"{prefix}-$g-{kmp_infix}-{suffix}"'
        for suffix in ("${FLAVOR}", "meta", "default")
    )
    return (
        # flavor of the RUNNING kernel: "6.17.4-1-default" -> "default"
        'FLAVOR="$(uname -r)"; FLAVOR="${FLAVOR##*-}"\n'
        'GEN=""; KMP=""\n'
        f"for g in {' '.join(generations)}; do\n"
        # no userspace for this generation in the NVIDIA repo = unusable
        '  zypper -n se -x -t package "nvidia-video-$g" >/dev/null 2>&1'
        " || continue\n"
        f"  for k in {kmp_candidates}; do\n"
        '    if zypper -n se -x -t package "$k" >/dev/null 2>&1; then\n'
        '      GEN="$g"; KMP="$k"; break 2\n'
        "    fi\n"
        "  done\n"
        "done\n"
        '[ -n "$GEN" ] || error "Nie znaleziono pakietów sterownika NVIDIA w repozytoriach"\n'
        'echo "Detected driver generation: $GEN (kernel flavor: $FLAVOR)"\n'
        'echo "Kernel module package: $KMP"\n'
        # a leftover kernel module of the other flavor conflicts with the new
        # one (same files); on a system without it xargs gets nothing = no-op.
        # --qf '%{NAME}': zypper takes a capability (NAME[.ARCH][OP EDITION]),
        # so a bare `rpm -qa` line ("nvidia-video-G07-595.99.02-1.1.x86_64")
        # matches no package and the removal silently does nothing
        "rpm -qa --qf '%{NAME}\\n' | grep -E "
        f"{conflict} | xargs -r zypper -n rm || true\n"
        # Packages of ANOTHER driver generation (G06 installed, G07 chosen)
        # conflict with the new ones ("conflicts with 'nvidia-video-G06 <
        # 590.44.01'"). Tumbleweed puts G06 in on its own (zypper dup with the
        # NVIDIA repo present, 2026-11-03), so this is the usual starting
        # point. They are removed in the SAME zypper transaction ("!name" in
        # zypper install, man zypper) — if the install fails, the old driver
        # stays instead of leaving the system without one.
        "OLD_GEN=\"$(rpm -qa --qf '%{NAME}\\n'"
        " | grep -E '^(lib)?nvidia-.*-G0[0-9]+(-|$)'"
        " | grep -vE -- \"-${GEN}(-|\\$)\" | sed 's/^/!/' | tr '\\n' ' ')\"\n"
        '[ -z "$OLD_GEN" ] || echo "Replacing packages of another driver'
        ' generation: $OLD_GEN"\n'
        # NVIDIA userspace packages carry an EULA; in non-interactive mode
        # zypper answers the license prompt with its default "No" and aborts —
        # the flag accepts it, exactly as zypper's own abort message instructs
        # (live Tumbleweed, 2026-07-15)
        'zypper -n in --auto-agree-with-licenses --recommends'
        ' "$KMP" "nvidia-video-${GEN}"'
        ' "nvidia-compute-utils-${GEN}" $OLD_GEN'
        ' || error "Instalacja pakietów nie powiodła się"'
    )


# Kernel built with Clang and LTO (e.g. CachyOS with ThinLTO): the .run
# installer's own module build compiles LLVM bitcode (it detects CC itself from
# CONFIG_CC_VERSION_TEXT), but its Makefile has `LD ?= ld` and passes
# `"LD=$(LD)"` to kbuild, so linking is done by GNU ld and fails
# ("/usr/bin/ld: unrecognised emulation mode: llvm"). Thanks to `?=` the
# environment LD=ld.lld takes precedence; LLVM=1 switches the rest of the kbuild
# tools (llvm-ar/nm/objcopy), and IGNORE_CC_MISMATCH=1 disables the compiler
# version comparison, which is confused by the ", LLD" suffix in such a kernel's
# CONFIG_CC_VERSION_TEXT. The LLVM tools are guaranteed: the headers of a kernel
# built with Clang depend on clang/llvm/lld. dkms detects Clang kernels itself
# (grep CONFIG_CC_IS_CLANG per kernel), which is why we pass the variables via
# `env` only to the .run installer, and don't export them to further steps. On a
# kernel built with GCC (plain Arch, Debian, Fedora, Mint) the condition does
# not hold, NV_TOOLCHAIN_ENV stays empty and nothing changes. The kernel is a
# parameter: on Arch the module may be built for a kernel other than the
# running one (see _ARCH_RUN_TARGET_KERNEL), and it is that kernel's .config
# that counts.
def _llvm_kernel_env(kernel: str = "$(uname -r)") -> str:
    """Bash that puts the LLVM toolchain variables into NV_TOOLCHAIN_ENV."""
    return (
        'NV_TOOLCHAIN_ENV=""\n'
        f"if grep -qs '^CONFIG_CC_IS_CLANG=y' \"/lib/modules/{kernel}/build/.config\"; then\n"
        '  echo "Kernel built with Clang/LLVM — the module will be built with the LLVM toolchain"\n'
        '  NV_TOOLCHAIN_ENV="LLVM=1 LD=ld.lld OBJDUMP=llvm-objdump IGNORE_CC_MISMATCH=1"\n'
        "fi"
    )

# The .run installer builds the DKMS module only for the running kernel. When
# GRUB boots a different kernel by default (e.g. installing from an older one
# while the newest is the default), the system would come up without a driver
# and without nouveau (blacklisted) — the desktop would fall back to CPU
# rendering. Build the module for every kernel that has headers.
_DKMS_ALL_KERNELS = """for k in /lib/modules/*/; do
  k="$(basename "$k")"
  [ "$k" = "$(uname -r)" ] && continue
  [ -e "/lib/modules/$k/build" ] || continue
  dkms autoinstall -k "$k" || echo "WARNING: building the DKMS module for kernel $k failed"
done
true"""

# Arch: fixing "ghost packages" — a package is listed in the pacman database,
# but its files were deleted from disk outside pacman (e.g. cleanup after a .run
# driver by another tool). `pacman -S --needed` won't touch such a package, and
# without the libnvidia-egl-* libraries the GBM EGL platform doesn't come up and
# the desktop falls back to a TTY, even though the installation and kernel
# module are correct (the CachyOS case, 2026-07-03: no libnvidia-egl-gbm.so.1
# with egl-gbm "installed"). On a healthy system the step only reads state
# (`pacman -Qk`) and changes nothing. The -Qk result is logged unconditionally
# for every package: on 2026-07-04 the step reported nothing in real runs
# despite files missing on disk — since then the installation log always
# documents the observed package state.
_ARCH_VERIFY_EGL_PACKAGES = """for p in nvidia-utils egl-gbm egl-wayland egl-wayland2 egl-x11 eglexternalplatform libglvnd; do
  if ! pacman -Qq "$p" >/dev/null 2>&1; then
    echo "Package $p: not installed"
    continue
  fi
  stan="$(LANG=C pacman -Qk "$p" 2>/dev/null)"
  echo "Package ${stan:-$p: pacman -Qk gave no response}"
  if echo "$stan" | grep -qE ', [1-9][0-9]* missing'; then
    echo "Package $p has missing files on disk — reinstalling"
    pacman -S --noconfirm "$p" || error "Naprawa pakietu nie powiodła się ($p)"
  fi
done
true"""

# Enables the non-free sections in plain Debian's APT sources (repo and firmware)
_DEBIAN_NONFREE_SECTIONS = (
    "if [ -f /etc/apt/sources.list.d/debian.sources ]; then\n"
    "  sed -i 's/^Components:.*/Components: main contrib non-free non-free-firmware/'"
    " /etc/apt/sources.list.d/debian.sources\nfi\n"
    "if [ -f /etc/apt/sources.list ]; then\n"
    "  sed -i '/^deb /{/non-free/!s/ main/ main contrib non-free non-free-firmware/}'"
    " /etc/apt/sources.list\nfi\n"
    'apt-get update || error "apt-get update nie powiodło się"'
)

# Removes the official NVIDIA repository — when returning to packages from the
# Debian repository, newer versions from the NVIDIA repo would shadow them
_REMOVE_NVIDIA_REPO = (
    "apt-get -y purge cuda-keyring 2>/dev/null || true\n"
    "rm -f /etc/apt/sources.list.d/cuda-debian*.list\ntrue"
)

# Arch retired the closed-module packages on 2025-12-20: `nvidia` became
# `nvidia-open`, `nvidia-dkms` -> `nvidia-open-dkms`, `nvidia-lts` ->
# `nvidia-open-lts`. The repositories now carry open modules only, so the
# hardcoded `nvidia-dkms` aborted every closed-variant installation with
# "target not found: nvidia-dkms". The cycles never hit it — they ran on a
# Blackwell card, where the open checkbox is forced.
#
# We do not hardcode the reverse either: the script asks pacman whether the
# closed package still exists and falls back to the open one only when it does
# not — the day the package returns, the step changes nothing (conditioned on
# the actual repository state, not on the distribution name). Pre-Turing cards
# cannot run open modules at all, so silently swapping the package would
# install a driver that does not support the card: there the step stops with an
# error pointing at the .run method (Arch itself sends such cards to the AUR
# package nvidia-580xx-dkms, which this program does not use).
def _arch_closed_package(turing_plus: bool) -> str:
    """Bash that puts the closed-variant kernel module package into NV_PKG."""
    if turing_plus:
        zapas = (
            '  echo "The nvidia-dkms package is gone from the repositories'
            ' (Arch retired the closed kernel modules) — installing'
            ' nvidia-open-dkms instead"\n'
            '  NV_PKG="nvidia-open-dkms"'
        )
    else:
        zapas = (
            '  error "Repozytorium nie ma już zamkniętych modułów jądra'
            ' (pakiet nvidia-dkms), a Twoja karta nie obsługuje otwartych'
            ' — użyj metody .run z zalecaną wersją"'
        )
    return (
        'NV_PKG="nvidia-dkms"\n'
        "if ! pacman -Si nvidia-dkms >/dev/null 2>&1; then\n"
        f"{zapas}\n"
        "fi\n"
    )


# Arch, repo method: the 32-bit half of the driver. The .run and NVK methods
# remove lib32-nvidia-utils together with the rest of the driver (see
# _removal_commands), and the repo method never put it back — after one pass
# through .run or NVK, 32-bit games (Steam, 32-bit Proton titles) were left on
# lib32-mesa's software rendering next to a working 64-bit driver, and Steam's
# lib32-vulkan-driver dependency stayed unsatisfied. CachyOS's own chwd
# installs it with every NVIDIA profile. Conditioned on the multilib
# repository being enabled (pacman knows the package); without multilib
# NV_LIB32 stays empty and the command is as before.
_ARCH_LIB32_DRIVER = (
    'NV_LIB32=""\n'
    "if pacman -Si lib32-nvidia-utils >/dev/null 2>&1; then\n"
    '  NV_LIB32="lib32-nvidia-utils"\n'
    "fi"
)

# Arch, NVK method: the 32-bit half of Mesa. Removing the driver with
# `pacman -Rns` also takes the dependencies nothing else needs — lib32-mesa
# came in as a dependency of lib32-nvidia-utils, so it went with it, and the
# NVK install below put back only the 64-bit mesa (CachyOS, 2026-09-29: the
# NVK log removed lib32-mesa, lib32-llvm-libs and friends). 32-bit games then
# had no OpenGL/Vulkan driver at all. Each package is added only when pacman
# knows it (multilib enabled; lib32-vulkan-nouveau split out of lib32-mesa in
# newer Mesa packaging); without multilib NV_LIB32 stays empty and the
# command is as before.
_ARCH_LIB32_MESA = (
    'NV_LIB32=""\n'
    "for p in lib32-mesa lib32-vulkan-nouveau; do\n"
    '  pacman -Si "$p" >/dev/null 2>&1 && NV_LIB32="$NV_LIB32 $p"\n'
    "done"
)

# Debian family, NVK method: the 32-bit half of Mesa, as _ARCH_LIB32_MESA on
# Arch. Removing the driver drops what only it needed — mesa-libgallium:i386,
# libgbm1:i386 and friends came in with libnvidia-gl-<branch>:i386 and went
# with it, while the NVK install below puts back only the 64-bit Mesa (Mint
# 22.3, 2026-12-04). 32-bit games (Steam, Wine/Proton) were then left with no
# OpenGL/Vulkan driver at all. Only with i386 enabled; the :i386 packages
# must match the amd64 version (Multi-Arch: same), so they come from the same
# source — `apt_opt` is the extra apt option (`-t "$BP"`) or empty. A
# failure here does not stop the 64-bit driver.
def _debian_lib32_mesa(apt_opt: str = "") -> str:
    opt = apt_opt + " " if apt_opt else ""
    return (
        "if dpkg --print-foreign-architectures | grep -qx i386; then\n"
        f"  apt-get -y {opt}install mesa-vulkan-drivers:i386 libgl1-mesa-dri:i386"
        ' || echo "WARNING: 32-bit Mesa (mesa-vulkan-drivers:i386 libgl1-mesa-dri:i386)'
        ' could not be installed — 32-bit games will have no graphics driver"\n'
        "else\n"
        '  echo "The i386 architecture is not enabled — 32-bit Mesa'
        ' (32-bit games, Steam) will not be installed"\n'
        "fi"
    )


# Detects the kernel package on Arch (linux / linux-lts / linux-cachyos etc.),
# to install the matching headers needed by DKMS
_ARCH_KERNEL_HEADERS = (
    'KERNEL_PKG="$(pacman -Qqo "/usr/lib/modules/$(uname -r)/vmlinuz"'
    ' 2>/dev/null || echo linux)"'
)

# Arch, .run method: `pacman -Syu` in the dependency step may upgrade the kernel
# package itself. Pacman then removes the running kernel's module tree
# (/lib/modules/$(uname -r) with its `build` link) and installs headers only for
# the new version — the .run installer, which by default builds for
# `uname -r`, stops with "Unable to find the kernel source tree for the
# currently running kernel" (CachyOS 2026-09-27: 7.2.7 running, the upgrade
# pulled in 7.2.8). The older headers are gone from the repository, so the only
# way forward is to build the module for the newly installed kernel of the same
# package — the one the bootloader will start after the restart — with
# --kernel-name. On a system that is up to date the running kernel's `build`
# exists, NV_KERNEL stays `uname -r`, NV_KERNEL_FLAG stays empty and the .run
# command is as before.
_ARCH_RUN_TARGET_KERNEL = """NV_KERNEL="$(uname -r)"
NV_KERNEL_FLAG=""
if [ ! -e "/lib/modules/$NV_KERNEL/build" ]; then
  nowe="$(pacman -Qlq "$KERNEL_PKG" 2>/dev/null | sed -n 's#^/usr/lib/modules/\\([^/]*\\)/vmlinuz$#\\1#p' | head -n 1)"
  if [ -n "$nowe" ] && [ -e "/lib/modules/$nowe/build" ]; then
    echo "The update replaced the running kernel $NV_KERNEL with $nowe — the module will be built for $nowe (active after the restart)"
    NV_KERNEL="$nowe"
    NV_KERNEL_FLAG="--kernel-name=$nowe"
  else
    error "Brak nagłówków jądra — zrestartuj komputer i spróbuj ponownie ($NV_KERNEL, ${KERNEL_PKG}-headers)"
  fi
fi"""


# Fedora and openSUSE, .run method: the same trap as _ARCH_RUN_TARGET_KERNEL,
# reached by another road. Neither installs headers for the running kernel:
# Fedora's dkms requires kernel-devel-matched, which pulls the NEWEST
# kernel-devel together with its kernel-core (checked in the Fedora dkms and
# kernel specs, 2026-09-29), and openSUSE's kernel-<flavor>-devel is always
# the newest one — Tumbleweed carries no older kernels at all. On a system
# updated but not restarted (or not updated), the running kernel has no
# `build` and the .run installer stops with "Unable to find the kernel source
# tree". The module is then built for the newest installed kernel NEWER than
# the running one — the one the bootloader starts by default after the restart
# on both families — and, on openSUSE, of the same flavor (kernel-default vs
# kernel-longterm). With no such kernel: a clear error instead of the .run
# installer's log. On an up-to-date system the running kernel has `build`,
# NV_KERNEL_FLAG stays empty and the .run command is as before.
def _run_target_kernel_newest(same_flavor: bool) -> str:
    """Bash that picks the kernel for the .run module (NV_KERNEL, NV_KERNEL_FLAG)."""
    if same_flavor:
        # openSUSE: "6.17.4-1-default" — the flavor is the tail after the last "-"
        wariant = '    case "$k" in *-"${NV_KERNEL##*-}") ;; *) continue ;; esac\n'
    else:
        # Fedora: a debug kernel ("...x86_64+debug") is never the default one
        wariant = '    case "$k" in *+debug) continue ;; esac\n'
    return (
        'NV_KERNEL="$(uname -r)"\n'
        'NV_KERNEL_FLAG=""\n'
        'if [ ! -e "/lib/modules/$NV_KERNEL/build" ]; then\n'
        '  nowe=""\n'
        "  for k in $(ls -1 /lib/modules 2>/dev/null | sort -V); do\n"
        + wariant +
        '    [ -e "/lib/modules/$k/build" ] || continue\n'
        '    [ -e "/lib/modules/$k/vmlinuz" ] || [ -e "/boot/vmlinuz-$k" ] || continue\n'
        '    [ "$(printf \'%s\\n\' "$NV_KERNEL" "$k" | sort -V | tail -n 1)" = "$k" ] || continue\n'
        '    nowe="$k"\n'
        "  done\n"
        '  if [ -n "$nowe" ] && [ "$nowe" != "$NV_KERNEL" ]; then\n'
        '    echo "The running kernel $NV_KERNEL has no headers (they were installed'
        ' for $nowe) — the module will be built for $nowe (active after the restart)"\n'
        '    NV_KERNEL="$nowe"\n'
        '    NV_KERNEL_FLAG="--kernel-name=$nowe"\n'
        "  else\n"
        '    error "Brak nagłówków uruchomionego jądra — zaktualizuj system,'
        ' zrestartuj komputer i spróbuj ponownie ($NV_KERNEL)"\n'
        "  fi\n"
        "fi"
    )


# Secure Boot on plain Debian — the procedure from wiki.debian.org/SecureBoot
# ("DKMS"): DKMS signs every module it builds with its own Machine Owner Key
# (generated on the first build, `mok_certificate` in /etc/dkms/framework.conf
# can point elsewhere), and the owner enrolls that certificate once with
# `mokutil --import`; the firmware then asks to confirm it at the next boot
# (MokManager). Without the enrollment the signed module is still rejected —
# nouveau is blacklisted, so the desktop ends up on the CPU or a black screen.
#
# The password is the one mokutil itself asks for; the GUI asks the user,
# turns it into a hash with `mokutil --generate-hash` (as the user, reading
# stdin) and only the hash reaches this script — through mokutil's own
# `--hash-file` option, so the plain password never touches root or the logs.
# A certificate already enrolled, or already waiting for confirmation, is left
# alone. The module of the running kernel must carry a signature — otherwise
# enrolling would not help, so the step stops with an error instead.
_MOK_HASH_RE = re.compile(r"^\$[0-9a-z]+\$[./A-Za-z0-9]+\$[./A-Za-z0-9]+$")


#
# Plain Fedora follows the RPM Fusion howto (rpmfusion.org/Howto/Secure Boot):
# the repository method signs with the akmods key, the .run method with the
# DKMS key, exactly as on Debian. Three facts from the akmods 0.6.2 sources
# shape the akmods branch:
# * akmod-nvidia starts a background build in %posttrans, so the key has to
#   exist BEFORE the package goes in (_AKMODS_KEY_STEP); `kmodgenca -a` leaves
#   an existing pair alone, so repeating it is safe;
# * `akmods --force` only retries failed builds. It keeps an up-to-date module
#   that has no signature, which takes `--rebuild` (not in the howto: read from
#   the akmods script);
# * /etc/pki/akmods/certs is root:akmods 0750, so only this root step can read
#   the certificate (for the GUI see utils.akmods_mok_state).
# akmod-nvidia pulls the newest kernel (kernel-devel-matched) and builds only
# for kernels that have kernel-devel; the repositories keep kernel-devel for
# the newest kernel alone, so on a system not updated for a week or two the
# RUNNING kernel ends up with no module at all. Checking just `uname -r`
# stopped such an installation after the driver and the key were already in
# (audit 11.11.2026 — the Debian mistake of 2026-11-08 once more). The check
# therefore walks every installed kernel: a module without a signature is
# rebuilt for that kernel, and one signed module anywhere is enough — the
# newest kernel is the one that boots.
_AKMODS_MOK_CERT = "/etc/pki/akmods/certs/public_key.der"
_AKMODS_KEY_STEP = (
    "Przygotowanie klucza akmods do podpisania modułu",
    'dnf -y install akmods mokutil || error "Instalacja narzędzi akmods i mokutil nie powiodła się"\n'
    'kmodgenca -a || error "Nie udało się utworzyć klucza akmods (kmodgenca)"\n'
    f'[ -e "{_AKMODS_MOK_CERT}" ] || error "Brak certyfikatu akmods ({_AKMODS_MOK_CERT})"\n'
    f'echo "Akmods certificate: {_AKMODS_MOK_CERT}"',
)
_AKMODS_SIGNED_MODULE = (
    'NV_SIGNER=""; NV_K=""\n'
    "for k in $(ls -1 /lib/modules 2>/dev/null | sort -rV); do\n"
    # no nvidia module for this kernel (no kernel-devel for it) — not an error
    '  modinfo -k "$k" -n nvidia >/dev/null 2>&1 || continue\n'
    '  s="$(modinfo -k "$k" -F signer nvidia 2>/dev/null)"\n'
    '  if [ -z "$s" ]; then\n'
    '    echo "The nvidia module for kernel $k has no signature — rebuilding it with the akmods key"\n'
    '    if akmods --rebuild --force --kernels "$k"; then\n'
    '      dracut -f --kver "$k"'
    ' || echo "WARNING: dracut failed — the initramfs of $k may hold the unsigned module"\n'
    '      s="$(modinfo -k "$k" -F signer nvidia 2>/dev/null)"\n'
    "    else\n"
    '      echo "WARNING: rebuilding the module for kernel $k failed"\n'
    "    fi\n"
    "  fi\n"
    '  if [ -n "$s" ] && [ -z "$NV_SIGNER" ]; then NV_SIGNER="$s"; NV_K="$k"; fi\n'
    "done\n"
    '[ -n "$NV_SIGNER" ] || error "Moduł nvidia nie jest podpisany dla żadnego jądra —'
    ' zgłoszenie klucza nic nie da"\n'
    'echo "Module nvidia ($NV_K) signed by: $NV_SIGNER"\n'
)
_ANY_KERNEL_SIGNED_MODULE = (
    'NV_SIGNER=""\n'
    'for NV_K in "$(uname -r)" $(ls -1 /lib/modules 2>/dev/null | sort -rV); do\n'
    '  NV_SIGNER="$(modinfo -k "$NV_K" -F signer nvidia 2>/dev/null)"\n'
    '  [ -n "$NV_SIGNER" ] && break\n'
    "done\n"
    '[ -n "$NV_SIGNER" ] || error "Moduł nvidia nie jest podpisany dla żadnego jądra —'
    ' zgłoszenie klucza nic nie da"\n'
    'echo "Module nvidia ($NV_K) signed by: $NV_SIGNER"\n'
)
_RUNNING_KERNEL_SIGNED_MODULE = (
    'NV_SIGNER="$(modinfo -k "$(uname -r)" -F signer nvidia 2>/dev/null)"\n'
    '[ -n "$NV_SIGNER" ] || error "Moduł nvidia nie jest podpisany dla uruchomionego jądra —'
    ' zgłoszenie klucza nic nie da ($(uname -r))"\n'
    'echo "Module nvidia signed by: $NV_SIGNER"\n'
)


_AKMODS_VERIFY_STEP = ("Kontrola podpisu modułu (akmods)", _AKMODS_SIGNED_MODULE.rstrip("\n"))
_AKMODS_CERTIFICATE = (
    f'MOK_CERT="{_AKMODS_MOK_CERT}"\n'
    'echo "Akmods certificate: $MOK_CERT"\n'
    '[ -f "$MOK_CERT" ] || error "Brak certyfikatu akmods ($MOK_CERT)"\n'
)
_AKMODS_ENROLL_LABEL = "Zgłaszanie klucza akmods do Secure Boot (MOK)"


# `mokutil --test-key` answers (mokutil src/mokutil.c, test_key()): "is not
# enrolled" (exit 1), "is already enrolled" / "is already in the enrollment
# request" (exit 0) — and, also with exit 0, "is already in db", "is blocked
# in dbx", "is blocked in MokListX"; read errors ("Failed to open", "Not a
# valid x509 certificate") go to stderr. Only the first three are matched by
# name. Everything else used to fall into "nothing to do", so a blocked key
# or an unreadable certificate went on as if enrolled, with nouveau about to
# be blacklisted (audit 1.2.0, D1). The same fragments as utils.dkms_mok_state.
def _mok_import_cmds(password_hash: str) -> str:
    """Enrolls $MOK_CERT unless the firmware already knows it or waits for it."""
    if not _MOK_HASH_RE.match(password_hash):
        raise ValueError("Nieprawidłowy skrót hasła MOK")
    return (
        'MOK_STATE="$(LC_ALL=C mokutil --test-key "$MOK_CERT" 2>&1)"\n'
        'echo "$MOK_STATE"\n'
        'case "$MOK_STATE" in\n'
        '  *"not enrolled"*)\n'
        '    MOK_HASH_FILE="$(mktemp)"\n'
        f"    printf '%s\\n' '{password_hash}' > \"$MOK_HASH_FILE\"\n"
        '    mokutil --import "$MOK_CERT" --hash-file "$MOK_HASH_FILE"; rc=$?\n'
        '    rm -f "$MOK_HASH_FILE"\n'
        '    [ $rc -eq 0 ] || error "mokutil --import nie powiodło się"\n'
        '    mokutil --list-new >/dev/null 2>&1 || error "Klucz nie czeka na potwierdzenie (mokutil --list-new)"\n'
        '    echo "@MOK_PENDING@" ;;\n'
        '  *"is already enrolled"*|*"already in the enrollment request"*)\n'
        '    echo "The certificate is already enrolled or waiting for confirmation — nothing to do" ;;\n'
        '  *) error "Nieoczekiwana odpowiedź mokutil --test-key — klucz nie został zgłoszony'
        ' (szczegóły w logu powyżej)" ;;\n'
        "esac"
    )


def _akmods_enroll_before_install(password_hash: str) -> tuple[str, str]:
    """RPM Fusion: the key is created AND imported before the kmod goes in
    ("critical", rpmfusion.org/Howto/NVIDIA); the signature is checked once
    the module exists (_AKMODS_VERIFY_STEP)."""
    return (_AKMODS_ENROLL_LABEL, _AKMODS_CERTIFICATE + _mok_import_cmds(password_hash))


# Fedora, .run: the same order as for akmods. NVIDIA's README recommends
# trusting the key before installing. Enrolling last left nothing enrolled when
# a later step failed, with nouveau already blacklisted: a full /boot stopped
# the initramfs step and the next boot would have been black (Fedora 44,
# 2026-11-05). `dkms generate_mok` needs the dkms package, so this goes after
# the dependency step; _RUN_MODULE_SIGNING then finds the pair in place.
_DKMS_KEY_LOOKUP = (
    "MOK_KEY=\"$(grep -hsE '^[[:space:]]*mok_signing_key=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    "MOK_CERT=\"$(grep -hsE '^[[:space:]]*mok_certificate=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    'MOK_KEY="${MOK_KEY:-/var/lib/dkms/mok.key}"\n'
    'MOK_CERT="${MOK_CERT:-/var/lib/dkms/mok.pub}"\n'
    'if [ ! -f "$MOK_KEY" ] || [ ! -f "$MOK_CERT" ]; then\n'
    '  dkms generate_mok || error "Nie udało się utworzyć klucza DKMS (dkms generate_mok)"\n'
    "fi\n"
    '[ -f "$MOK_CERT" ] || error "Brak certyfikatu DKMS — moduł nie został podpisany ($MOK_CERT)"\n'
    'echo "DKMS certificate: $MOK_CERT"\n'
)
_RUN_VERIFY_STEP = ("Kontrola podpisu modułu (DKMS)", _ANY_KERNEL_SIGNED_MODULE.rstrip("\n"))


def _dkms_enroll_before_install(password_hash: str) -> tuple[str, str]:
    return ("Zgłaszanie klucza DKMS do Secure Boot (MOK)",
            _DKMS_KEY_LOOKUP + _mok_import_cmds(password_hash))


# Plain Debian, repository: the same order as Fedora. Enrolling last checked
# the module of the RUNNING kernel — a system restored from an old image runs
# a kernel whose headers the mirror no longer has, the driver pulls a newer
# kernel and DKMS builds (and signs) only for that one, so the step stopped
# before enrolling anything, with nouveau already blacklisted and the signed
# module rejected at the next boot (Debian 13, July image, 2026-11-08). Now
# dkms and its key come first, the key is enrolled, and after the driver the
# signature is checked on any installed kernel (_RUN_VERIFY_STEP).
def _debian_dkms_enroll_before_install(password_hash: str) -> tuple[str, str]:
    return ("Zgłaszanie klucza DKMS do Secure Boot (MOK)",
            'apt-get -y install dkms || error "Instalacja pakietu dkms nie powiodła się"\n'
            + _DKMS_KEY_LOOKUP + _mok_import_cmds(password_hash))


_UBUNTU_MOK_CERT = "/var/lib/shim-signed/mok/MOK.der"


def _mok_enroll_step(password_hash: str, akmods: bool = False,
                     any_kernel: bool = False, ubuntu: bool = False) -> tuple[str, str]:
    if akmods:
        # Diagnostics: the driver is already installed, so the signature
        # (a rebuild if it is missing) comes before the enrollment. The
        # akmods check always looks at every installed kernel, so any_kernel
        # only matters for the DKMS branch below.
        return (_AKMODS_ENROLL_LABEL, _AKMODS_CERTIFICATE + _AKMODS_SIGNED_MODULE
                + _mok_import_cmds(password_hash))
    signed = _ANY_KERNEL_SIGNED_MODULE if any_kernel else _RUNNING_KERNEL_SIGNED_MODULE
    return (
        "Zgłaszanie klucza DKMS do Secure Boot (MOK)",
        "MOK_CERT=\"$(grep -hsE '^[[:space:]]*mok_certificate=' /etc/dkms/framework.conf"
        " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
        # the Ubuntu family signs with its own MOK from shim-signed (the .run
        # path, see _UBUNTU_MOK_KEY_LOOKUP) — same step, another default
        f'MOK_CERT="${{MOK_CERT:-{_UBUNTU_MOK_CERT if ubuntu else "/var/lib/dkms/mok.pub"}}}"\n'
        'echo "DKMS certificate: $MOK_CERT"\n'
        '[ -f "$MOK_CERT" ] || error "Brak certyfikatu DKMS — moduł nie został podpisany ($MOK_CERT)"\n'
        + signed + _mok_import_cmds(password_hash),
    )


# Secure Boot on Ubuntu and derivatives — what Ubuntu documents instead of
# MOK (ubuntu.com/server/docs, "Install NVIDIA drivers"): the kernel modules
# prebuilt for every Ubuntu kernel and signed by Canonical, a key the shim
# already trusts — `linux-modules-nvidia-<branch>-<kernel flavour>`. DKMS
# signs with a local key (/var/lib/shim-signed/mok/MOK.der) that the firmware
# does not know, so the module was rejected and the desktop fell back to
# llvmpipe (Kubuntu 26.10, RTX 5070 Ti, 2026-10-30).
#
# The modules package is picked by ubuntu-drivers' own function
# (UbuntuDrivers.detect.get_linux_modules_metapackage — the flavour of the
# installed kernel metapackage, HWE included), read-only. None for this
# kernel (Pop!_OS, a custom kernel) → the step stops BEFORE apt changes
# anything. "None" is not always empty: for a kernel without signed modules
# ubuntu-drivers falls back to nvidia-dkms-<branch> (Pop!_OS 24.04, kernel
# 7.2.6, 2026-11-03), so only a linux-modules-nvidia-* answer counts. The signed modules provide nvidia-dkms-<branch>, so DKMS goes in
# the same apt transaction (`pkg-`): its module in updates/dkms would
# otherwise win over the signed one (depmod searches "updates" first).
_UBUNTU_DRIVER_RE = re.compile(r"^nvidia-driver-[0-9]+(-server)?(-open)?$")


# Which package owns a file. Ubuntu packages record module paths both ways:
# the kernel's own as /usr/lib/modules/…, linux-modules-nvidia-* as
# /lib/modules/… — and `dpkg -S` matches only the recorded form.
_NV_OWNER_FUNC = (
    'nv_owner() { dpkg -S "$1" 2>/dev/null || dpkg -S "/usr${1#/usr}" 2>/dev/null'
    ' || dpkg -S "${1#/usr}" 2>/dev/null; }'
)


def _orphan_nvidia_modules(root: str = "/lib/modules",
                           backup: str = "/var/backups/nvidia-installer/osierocone-moduly") -> str:
    """Move aside nvidia modules in the kernel trees that no package owns.

    `dkms remove` (run by nvidia-uninstall) puts back the module it set aside
    when the .run driver went in. When that was a linux-modules-nvidia module
    of another branch whose package is gone by now, it comes back as an
    orphan next to the freshly installed one: depmod picks the old one, the
    kernel loads 615 while the libraries are 620 — "Driver/library version
    mismatch" and kwin crashing at the login screen (Kubuntu 26.10,
    2026-12-06). Only files with no owning package move, into `backup`
    (nothing is deleted); on a healthy system the loop finds nothing.
    """
    return (
        "NV_ORPHAN_KVERS=\"\"\n"
        "while IFS= read -r f; do\n"
        '  nv_owner "$f" >/dev/null && continue\n'
        f'  k="${{f#{root}/}}"; k="${{k%%/*}}"\n'
        f'  d="{backup}/$k/$(dirname "${{f#{root}/$k/}}")"\n'
        '  mkdir -p "$d" && mv -f "$f" "$d/" && echo "Orphaned module moved aside: $f -> $d/"\n'
        '  rmdir "$(dirname "$f")" 2>/dev/null\n'
        '  case " $NV_ORPHAN_KVERS " in *" $k "*) ;; *) NV_ORPHAN_KVERS="$NV_ORPHAN_KVERS $k" ;; esac\n'
        f"done < <(find -H {root} -path '{root}/*/kernel/*' -regextype posix-extended"
        " -regex '.*/nvidia(-(drm|modeset|uvm|peermem))?\\.ko(\\.(zst|xz|gz))?' 2>/dev/null)\n"
        'for k in $NV_ORPHAN_KVERS; do depmod -a "$k"; done\n'
    )


def _ubuntu_signed_install(pkg: str, required: bool = True) -> tuple[str, str]:
    """Canonical-signed modules for `pkg`.

    required=True (Secure Boot on): no signed modules for this kernel stops
    the installation before apt changes anything. required=False (Secure Boot
    off): the signed modules are still preferred — turning Secure Boot on later
    (by hand, a BIOS update or reset) then needs nothing, where a DKMS module
    would be rejected and the desktop fall back to llvmpipe (Kubuntu 26.10,
    2026-10-30); without them (Pop!_OS, a custom kernel) the plain package
    with DKMS goes in, exactly as before.

    The metapackage may pull a newer kernel than the running one (an HWE
    flavour on a system that was not upgraded): the module check then looks
    at the kernel the modules were built for — that one boots by default.
    """
    if not _UBUNTU_DRIVER_RE.match(pkg):
        raise ValueError(f"Nieobsługiwana nazwa pakietu sterownika: {pkg}")
    branch = pkg[len("nvidia-driver-"):]
    dkms = "nvidia-dkms-" + branch
    prefix = f"linux-modules-nvidia-{branch}-"
    # Line 1: the modules package for `pkg`. Line 2 (Secure Boot only): the
    # series on this system that do have signed modules — the error names
    # them, so a list that went stale between opening the program and the
    # installation (615-open, 2026-12-06) still tells what to pick.
    probe = (
        "import sys, re, apt_pkg\n"
        "from UbuntuDrivers import detect\n"
        "apt_pkg.init()\n"
        "c = apt_pkg.Cache(None)\n"
        "m = lambda p: detect.get_linux_modules_metapackage(c, p) or \"\"\n"
        "print(m(sys.argv[1]))\n"
    )
    if required:
        probe += (
            "ok = [p.name for p in c.packages if p.has_versions"
            " and re.fullmatch(r\"nvidia-driver-[0-9]+(-open)?\", p.name)"
            " and m(p.name).startswith(\"linux-modules-nvidia-\")]\n"
            "ok.sort(key=lambda n: (-int(re.search(r\"[0-9]+\", n).group(0)), n))\n"
            "print(\", \".join(n[len(\"nvidia-driver-\"):] for n in ok))\n"
        )
    detect = (
        f"NV_PROBE=\"$(python3 -c '{probe}' {pkg} 2>/dev/null)\"\n"
        'NV_MODS="$(printf \'%s\\n\' "$NV_PROBE" | sed -n 1p)"\n'
        'case "$NV_MODS" in\n'
        '  linux-modules-nvidia-*) ;;\n'
    )
    if required:
        detect += (
            '  *) NV_OK="$(printf \'%s\\n\' "$NV_PROBE" | sed -n 2p)"\n'
            '     [ -n "$NV_OK" ] && error "Ta seria nie ma modułów podpisanych przez'
            ' Canonical — przy Secure Boot wybierz inną albo wyłącz Secure Boot'
            ' (podpisane mają: $NV_OK)"\n'
            '     error "Brak modułów podpisanych przez Canonical dla tego jądra'
            ' — wyłącz Secure Boot albo użyj jądra Ubuntu ($(uname -r))" ;;\n')
    else:
        detect += '  *) NV_MODS="" ;;\n'
    detect += 'esac\n'
    signed = (
        'echo "Signed kernel modules: $NV_MODS"\n'
        f'apt-get -y install "$NV_MODS" {pkg} {dkms}-'
        f' || error "Instalacja pakietu nie powiodła się ({pkg})"\n'
        # the kernel the signed modules belong to: the package itself when it
        # is kernel-specific, else its dependency, else the running kernel
        'NV_KVER=""\n'
        f'case "$NV_MODS" in {prefix}[0-9]*) NV_KVER="${{NV_MODS#{prefix}}}" ;; esac\n'
        '[ -n "$NV_KVER" ] || NV_KVER="$(dpkg-query -W -f=\'${Depends}\' "$NV_MODS" 2>/dev/null'
        " | tr ',|' '\\n\\n'"
        f' | sed -n "s/^ *{prefix}\\([0-9][^ (]*\\).*/\\1/p" | head -n1)"\n'
        '[ -n "$NV_KVER" ] || NV_KVER="$(uname -r)"\n'
        'if [ "$NV_KVER" != "$(uname -r)" ]; then\n'
        '  echo "Signed modules are for kernel $NV_KVER (running: $(uname -r)) — it starts after the restart"\n'
        'fi\n'
        + _NV_OWNER_FUNC + "\n"
        + _orphan_nvidia_modules()
        + 'NV_FILE="$(modinfo -k "$NV_KVER" -n nvidia 2>/dev/null)"\n'
        'echo "Module nvidia: $NV_FILE"\n'
        'case "$NV_FILE" in\n'
        '  ""|*/updates/dkms/*) error "Moduł nvidia nie pochodzi z pakietu podpisanego'
        ' przez Canonical ($NV_FILE)" ;;\n'
        "esac\n"
        # the module must come from THIS branch's package for that kernel —
        # any other nvidia.ko (an older branch, a leftover) means the kernel
        # and the libraries would not match after the restart
        'NV_OWNER="$(nv_owner "$NV_FILE" | head -n1 | cut -d: -f1)"\n'
        f'if [ "$NV_OWNER" != "{prefix}$NV_KVER" ]; then\n'
        '  error "Jądro załadowałoby moduł nvidia z innego pakietu niż instalowany'
        f' — sterownik nie działałby po restarcie ($NV_FILE, pakiet: ${{NV_OWNER:-żaden}},'
        f' oczekiwany: {prefix}$NV_KVER)"\n'
        "fi\n"
        'echo "Signed by: $(modinfo -k "$NV_KVER" -F signer nvidia 2>/dev/null)"'
    )
    if required:
        body = detect + signed
    else:
        body = (
            detect
            + 'if [ -z "$NV_MODS" ]; then\n'
            '  echo "No Canonical-signed modules for this kernel — the module is built by DKMS"\n'
            f'  apt-get -y install {pkg} || error "Instalacja pakietu nie powiodła się ({pkg})"\n'
            'else\n'
            + "".join("  " + l + "\n" if l else "\n" for l in signed.split("\n"))
            + "fi"
        )
    return (f"Instalacja sterownika z modułami podpisanymi przez Canonical ({pkg})", body)


def mok_enroll_script(password_hash: str, akmods: bool = False,
                      any_kernel: bool = False, ubuntu: bool = False) -> str:
    """The enrollment step on its own — Diagnostics, without an installation.

    The Debian wiki enrolls the DKMS key BEFORE Secure Boot is switched on:
    turning it on first with the driver already installed leaves the module
    rejected and nouveau blacklisted, i.e. a black screen (Debian 13,
    2026-10-30). The step is the same one the installation runs.
    """
    label, cmds = _mok_enroll_step(password_hash, akmods, any_kernel, ubuntu)
    lines = [_SCRIPT_HEADER]
    if akmods:
        # Diagnostics on a driver installed without a key
        lines += [f'step "{_AKMODS_KEY_STEP[0]}"', _AKMODS_KEY_STEP[1]]
    return "\n".join(lines + [f'step "{label}"', cmds, 'echo "@SUCCESS@"']) + "\n"


def _signs_with_own_key(distro: DistroInfo) -> bool:
    """Systems where the program signs the module and enrolls the key itself.

    Plain Debian, and Fedora by its id. Nobara shares the family but is left
    out on purpose: its kernels are unsigned and its wiki says to disable
    Secure Boot ("Nobara's kernel is not compatible with it") — with SB on,
    shim refuses to start the kernel, so there is no driver to sign
    (checked 11.11.2026 on a restored image; opened and reverted the same day).
    """
    return ((distro.family == "debian" and not distro.ubuntu_based)
            or (distro.family == "fedora" and distro.id == "fedora"))


def mok_enrollment_applies(opts: "InstallOptions") -> bool:
    """Whether this installation can enroll a signing key (see _mok_enroll_step).

    Plain Debian with a DKMS-built driver: the repository (both sources) and
    .run (installed with --dkms). Plain Fedora: the repository (akmods key) and
    .run (DKMS key). Ubuntu family: only .run, with Ubuntu's own MOK
    (_UBUNTU_MOK_KEY_LOOKUP) — its repository driver uses Canonical-signed
    modules instead (ubuntu_signed_applies), no key at all.
    """
    return ((_signs_with_own_key(opts.distro) and opts.method in ("repo", "run"))
            or ubuntu_run_signing_applies(opts))


def akmods_key_applies(opts: "InstallOptions") -> bool:
    """Whether this installation signs with the akmods key, not the DKMS one."""
    return opts.distro.family == "fedora" and opts.method == "repo"


def mok_state_for(opts: "InstallOptions") -> str:
    """What the firmware knows about the key this installation signs with."""
    if akmods_key_applies(opts):
        return utils.akmods_mok_state()
    return utils.dkms_mok_state()


def ubuntu_signed_applies(opts: "InstallOptions") -> bool:
    """Whether this installation can use Canonical-signed modules (above)."""
    d = opts.distro
    return d.family == "debian" and d.ubuntu_based and opts.method == "repo"


def suse_signed_kmp_applies(opts: "InstallOptions") -> bool:
    """openSUSE, repository, open modules: the kmp openSUSE signs itself.

    The only Secure Boot case that needs no key and no warning (Tumbleweed,
    2026-11-03). The method matters: a .run module on openSUSE is NOT signed,
    and its kernel rejects it under Secure Boot — that path keeps the warning
    (until 11.11.2026 the exemption ignored the method, so .run with open
    modules got no window at all).
    """
    return (opts.distro.family == "suse" and opts.method == "repo"
            and opts.open_modules)


# System snapshot BEFORE any modification (opt-in: a checkbox on the install
# page, shown only when Timeshift is installed). Runs as the FIRST step of the
# plan, so a restore returns the system to the exact pre-installation state.
# Failure ABORTS the installation — the user explicitly requested the safety
# net, and continuing without it would silently defeat its purpose. The command
# still checks the actual state (timeshift binary present): the GUI hides the
# option without Timeshift, so the error branch only fires when the tool
# disappeared between the click and the script run.
_SNAPSHOT_STEP = (
    "Tworzenie migawki systemu (Timeshift — może potrwać kilka minut)",
    """command -v timeshift >/dev/null 2>&1 \\
  || error "Program Timeshift nie jest zainstalowany — zainstaluj go albo wyłącz opcję migawki"
timeshift --create --comments "NVIDIA Driver Installer" --scripted \\
  || error "Tworzenie migawki Timeshift nie powiodło się — szczegóły w logu powyżej\"""",
)

# Boot report: a systemd service that, after every system startup, writes
# graphics diagnostics (driver, modules, EGL consistency, journal errors) to
# the log directory of the user who launched the installer. The home directory
# usually lies outside the scope of system restore (Timeshift skips /home by
# default, a common layout with /home on a separate partition), so a report from
# a boot that ended in a black screen waits on disk after a snapshot restore —
# without it, restoring wipes the journal and package manager logs from the
# faulty boot. The step only writes files and enables a service that READS state
# — on no distribution does it change the graphics configuration (principle: a
# behavioral no-op). The service is OPT-IN (a checkbox in Settings, disabled by
# default): it stays on the system permanently, so it requires the user's
# informed consent. When the option is disabled, the installation instead runs a
# cleanup step (_BOOT_REPORT_REMOVE_STEP) that removes the service left by
# earlier installations.
#
# The service runs as root (the kernel journal needs it), but the report
# directory belongs to the user — and root must never write, chown or delete
# there itself: a symlink planted under the predictable file name would let
# any process of that user overwrite and then own an arbitrary system file
# (audit 11.11.2026). The report is therefore collected into root's own file
# in /run, and everything inside the user's directory — mkdir, the write, the
# pruning of old reports — is done by `setpriv` with the user's uid and gid
# (util-linux, no PAM session). Without setpriv no report is written at all.
#
# Before 1.2.0 the service's own `mkdir -p` ran as root, so on systems that
# had the report enabled the directory itself belongs to root — the reports,
# now written as the user, would then fail every boot with "Permission
# denied" while the service still exits successfully (Fedora test 3.12.2026).
# Root must not chown it (same reason as above), so the USER moves it aside:
# renaming a directory within its own parent needs write access to the parent
# only, which the user has. The old reports are copied into a fresh
# directory; the root-owned leftover can only be removed by root and is named
# in the log. Run by the step with "$1" = report directory.
_REPORT_DIR_MIGRATION = r"""d="$1"
[ -d "$d" ] && [ ! -L "$d" ] && [ ! -w "$d" ] || exit 0
s="$d-stary-$(date +%Y%m%d-%H%M%S)"
mv -T "$d" "$s" || { echo "WARNING: report directory $d is not writable and could not be moved aside"; exit 0; }
mkdir "$d" && cp -p "$s"/raport-rozruchu-*.txt "$d"/ 2>/dev/null
echo "Boot report: the old root-owned directory was moved to $s (remove it with: sudo rm -r '$s')"
"""

_BOOT_REPORT_STEP = (
    "Włączanie raportu rozruchu (diagnostyka po restarcie)",
    r"""u="${PKEXEC_UID:-${SUDO_UID:-}}"
home=""
[ -n "$u" ] && home="$(getent passwd "$u" | cut -d: -f6)"
if [ -z "$home" ] || [ ! -d "$home" ]; then
  echo "Could not detect the user running the installer — skipping the boot report"
else
  install -d /usr/local/lib/nvidia-installer
  cat > /usr/local/lib/nvidia-installer/raport-rozruchu.sh <<'RAPORT'
#!/bin/bash
# Writes a graphics-state report from the current boot (state reads only).
sleep 25
d="$RAPORT_KATALOG"; [ -n "$d" ] || exit 0
uid="${RAPORT_WLASCICIEL%%:*}"; gid="${RAPORT_WLASCICIEL##*:}"
[ -n "$uid" ] && [ -n "$gid" ] || exit 0
command -v setpriv >/dev/null 2>&1 || exit 0
n="raport-rozruchu-$(date +%Y%m%d-%H%M%S).txt"
f="$(mktemp /run/nvidia-installer-raport.XXXXXX)" || exit 0
{
  echo "=== Boot report $(date '+%F %T') | kernel: $(uname -r)"
  echo "--- cmdline: $(cat /proc/cmdline)"
  echo "--- GPU (lspci -nnk):"
  command -v lspci >/dev/null && lspci -nnk | grep -iA3 -E 'vga|3d controller'
  echo "--- nvidia/nouveau modules:"
  lsmod | grep -E '^(nvidia|nouveau)' || echo "(none loaded)"
  echo "--- nvidia-smi:"
  if command -v nvidia-smi >/dev/null; then timeout 10 nvidia-smi; else echo "(unavailable)"; fi
  echo "--- EGL libraries referenced by JSON files:"
  for j in /usr/share/egl/egl_external_platform.d/*.json /usr/share/glvnd/egl_vendor.d/*.json; do
    [ -e "$j" ] || continue
    lib="$(grep -o '"library_path"[[:space:]]*:[[:space:]]*"[^"]*"' "$j" | cut -d'"' -f4)"
    [ -n "$lib" ] || continue
    case "$lib" in
      /*) if [ -e "$lib" ]; then st="OK  "; else st="BRAK"; fi ;;
      *) if [ -e "/usr/lib/$lib" ] || ldconfig -p 2>/dev/null | grep -qF "$lib"; then st="OK  "; else st="BRAK"; fi ;;
    esac
    echo "$st $j -> $lib"
  done
  if command -v pacman >/dev/null; then
    echo "--- pacman -Qk of NVIDIA/EGL packages:"
    for p in nvidia-utils egl-gbm egl-wayland egl-wayland2 egl-x11 eglexternalplatform libglvnd; do
      pacman -Qq "$p" >/dev/null 2>&1 && LANG=C pacman -Qk "$p" 2>/dev/null
    done
  fi
  echo "--- kernel graphics errors in this boot:"
  journalctl -b -k -p err --no-pager 2>/dev/null | grep -iE 'nvrm|nvidia|nouveau|drm' | tail -30
  echo "--- compositor / graphics session:"
  journalctl -b --no-pager 2>/dev/null | grep -iE 'kwin|gnome-shell|mutter|Xorg|sddm|gdm' \
    | grep -iE 'fail|error|crash|segfault|core|EGL|DRI' | tail -30
} > "$f" 2>&1
# the user's directory is touched only with the user's own rights
setpriv --reuid="$uid" --regid="$gid" --clear-groups sh -c '
  mkdir -p "$1" && cat > "$1/$2"
  ls -1t "$1"/raport-rozruchu-*.txt 2>/dev/null | tail -n +11 | xargs -r rm -f
' sh "$d" "$n" < "$f"
rm -f "$f"
RAPORT
  chmod 755 /usr/local/lib/nvidia-installer/raport-rozruchu.sh
  cat > /etc/systemd/system/nvidia-installer-raport.service <<UNIT
[Unit]
Description=NVIDIA Driver Installer boot report (graphics diagnostics)

[Service]
Type=simple
Environment=RAPORT_KATALOG=$home/.local/share/nvidia-installer-gui/raporty
Environment=RAPORT_WLASCICIEL=$u:$(id -g "$u")
ExecStart=/usr/local/lib/nvidia-installer/raport-rozruchu.sh

[Install]
WantedBy=multi-user.target
UNIT
  if command -v setpriv >/dev/null 2>&1; then
    setpriv --reuid="$u" --regid="$(id -g "$u")" --clear-groups sh -c '"""
    + _REPORT_DIR_MIGRATION.replace("'", "'\\''")
    + r"""' sh "$home/.local/share/nvidia-installer-gui/raporty" || true
  fi
  systemctl daemon-reload
  if systemctl enable nvidia-installer-raport.service; then
    echo "Boot report: $home/.local/share/nvidia-installer-gui/raporty"
  else
    echo "WARNING: failed to enable the boot report service"
  fi
fi
true""",
)

# Cleans up the boot report service when the option is disabled in Settings —
# removes the service left by earlier installations (until 2026-07-05 it was
# enabled unconditionally). Conditioned on the actual system state (the service
# file exists); without it the step changes nothing (no-op on a clean system).
_BOOT_REPORT_REMOVE_STEP = (
    "Porządkowanie usługi raportu rozruchu (opcja wyłączona)",
    """if [ -f /etc/systemd/system/nvidia-installer-raport.service ]; then
  echo "Removing the boot report service from a previous installation"
  systemctl disable --now nvidia-installer-raport.service 2>/dev/null || true
  rm -f /etc/systemd/system/nvidia-installer-raport.service
  rm -rf /usr/local/lib/nvidia-installer
  systemctl daemon-reload
fi
true""",
)


def _removal_commands(family: str) -> str:
    """Commands to completely remove the NVIDIA driver (repo and .run)."""
    # A .run installation leaves its own uninstaller — use it first
    common = 'if [ -x /usr/bin/nvidia-uninstall ]; then nvidia-uninstall --silent || true; fi\n'
    if family == "arch":
        # -Rns removes the driver together with its now-unused dependencies,
        # but pacman refuses the WHOLE transaction when something outside the
        # pattern still needs one of these packages (cuda depends on
        # opencl-nvidia, which matches, while cuda itself does not) — and the
        # trailing `|| true` swallowed that refusal, so the step silently left
        # the driver in place and the installation carried on. The fallback
        # removes just the driver packages (-Rdd, no dependency check); the
        # dependent package stays installed but without the driver it would
        # not work anyway. On a system where -Rns succeeds the fallback never
        # runs, so nothing changes there.
        #
        # Precompiled kernel-module packages are driver packages too, even
        # though their names start with the kernel: CachyOS installs
        # linux-cachyos-nvidia-open (one per cachyos kernel) by default —
        # chwd's nvidia-open-dkms profile falls back to nvidia-open-dkms only
        # when no cachyos kernel is present. Left behind they keep an nvidia.ko
        # in the module tree and depend on nvidia-utils=<exact version>. On
        # the .run path the next kernel update upgrades them and pacman pulls
        # nvidia-utils back in — its files collide with the .run ones and the
        # whole system update fails ("exists in filesystem"). On the NVK path
        # the same pull re-installs /usr/lib/modprobe.d/nvidia-utils.conf,
        # which blacklists nouveau. They are found by what they provide
        # (NVIDIA-MODULE), not by name: a name pattern like linux*-nvidia*
        # would also hit linux-firmware-nvidia — the GSP firmware nouveau
        # needs. lib32-opencl-nvidia joins the name list: it is a split of
        # the same driver release and its name slipped past the pattern.
        # Without such packages both lists stay as before.
        return common + (
            "NV_PKGS=\"$(pacman -Qq 2>/dev/null"
            " | grep -E '^(nvidia|lib32-nvidia|opencl-nvidia|lib32-opencl-nvidia)'"
            " | tr '\\n' ' ')\"\n"
            # LC_ALL, not LANG: the sudo fallback may pass LC_ALL through, and
            # it overrides LANG — localized labels would match nothing
            "for m in $(LC_ALL=C pacman -Qi 2>/dev/null"
            " | awk '/^Name/ {n=$3} /^Provides/ && /NVIDIA-MODULE/ {print n}'); do\n"
            '  case " $NV_PKGS " in\n'
            '    *" $m "*) ;;\n'
            '    *) echo "Kernel module package of the driver: $m"; NV_PKGS="$NV_PKGS$m " ;;\n'
            "  esac\n"
            "done\n"
            'if [ -n "$NV_PKGS" ]; then\n'
            "  if ! pacman -Rns --noconfirm $NV_PKGS; then\n"
            '    echo "Removal with dependencies was refused — another package'
            ' still requires the driver (e.g. cuda needs opencl-nvidia);'
            ' removing the driver packages alone"\n'
            "    pacman -Rdd --noconfirm $NV_PKGS || true\n"
            "  fi\n"
            "fi\ntrue"
        )
    if family == "fedora":
        return common + (
            "dnf -y remove '*nvidia*' --exclude='nvidia-gpu-firmware' || true\ntrue"
        )
    if family == "suse":
        # Package list per the official openSUSE removal procedure, extended
        # with x11-video-nvidiaG0X — the userspace name of the old G04/G05
        # generations, which does not start with "nvidia". zypper rm
        # additionally cleans up dependencies. kernel-firmware-nvidia (nouveau
        # GSP firmware) matches none of the patterns, so it stays installed.
        # --qf '%{NAME}': zypper takes a capability (NAME[.ARCH][OP EDITION]),
        # never a whole rpm -qa line with version and architecture glued on —
        # those match no package and the removal silently does nothing.
        return common + (
            # a lock from an earlier .run installation blocks the removal of
            # the very packages it covers — lift it first, and do not leave it
            # behind on a system that no longer has the driver
            _SUSE_REMOVE_LOCKS + "\n"
            "rpm -qa --qf '%{NAME}\\n'"
            " | grep -E '^(nvidia|libnvidia|x11-video-nvidia)'"
            " | grep -v container"
            " | xargs -r zypper -n rm || true\n"
            # nvidia-common-G0X edits its own 50-nvidia.conf in %post (video
            # GID), so rpm keeps it as .rpmsave on removal (Tumbleweed
            # 2026-11-03). Harmless — modprobe reads only *.conf — but it is
            # a leftover of a driver that is gone
            "rm -f /usr/lib/modprobe.d/50-nvidia.conf.rpmsave"
            " /etc/modprobe.d/50-nvidia.conf.rpmsave\ntrue"
        )
    # debian / ubuntu / mint
    # A bare `apt-get autoremove` also took everything that had been an
    # orphan BEFORE the driver was touched — on Debian 13 (2026-10-29) that
    # was two older kernels (linux-image-6.12.86, 6.12.90), removed silently
    # by a driver installer. Now only what the purge itself orphaned goes:
    # the autoremove list (simulated, -s) is taken before and after the
    # purge and just the difference is removed. Kernel images are never
    # taken here even if they show up in it. On a system without earlier
    # orphans the difference is the whole list, so the result is as before.
    return common + (
        "NV_AUTO_BEFORE=\"$(LC_ALL=C apt-get -s autoremove 2>/dev/null"
        " | awk '/^Remv /{print $2}' | tr '\\n' ' ')\"\n"
        # Packages of a kernel FLAVOUR named nvidia (linux-image-…-nvidia,
        # linux-modules-…-nvidia, linux-nvidia — Ubuntu ships one) matched
        # /nvidia/ too: purging them took kernels away, and the running one
        # made the whole purge fail and left the old driver in place (audit
        # 1.2.0, W5). Names starting with linux- stay out, except the driver's
        # own linux-(modules|objects|signatures)-nvidia-* packages.
        "dpkg -l | awk '/^ii/ && $2 ~ /nvidia/"
        " && ($2 !~ /^linux-/ || $2 ~ /^linux-(modules|objects|signatures)-nvidia-/)"
        " {print $2}' | grep -v firmware"
        " | xargs -r apt-get -y purge || true\n"
        "NV_AUTO_NEW=\"\"\n"
        "for p in $(LC_ALL=C apt-get -s autoremove 2>/dev/null"
        " | awk '/^Remv /{print $2}'); do\n"
        '  case "$p" in linux-image-*) continue ;; esac\n'
        '  case " $NV_AUTO_BEFORE " in\n'
        '    *" $p "*) ;;\n'
        '    *) NV_AUTO_NEW="$NV_AUTO_NEW$p " ;;\n'
        "  esac\n"
        "done\n"
        'if [ -n "$NV_AUTO_BEFORE" ]; then\n'
        '  echo "Left in place (unused already before the driver removal,'
        ' e.g. older kernels): $NV_AUTO_BEFORE"\n'
        "fi\n"
        'if [ -n "$NV_AUTO_NEW" ]; then\n'
        "  apt-get -y remove $NV_AUTO_NEW || true\n"
        "fi\ntrue"
    )


def _initramfs_step(distro: DistroInfo) -> tuple[str, str]:
    """initramfs update step using the command specific to the distribution."""
    return (
        "Aktualizacja initramfs",
        f'{distro.initramfs_cmd} || error "Aktualizacja initramfs nie powiodła się"',
    )


# ---------------------------------------------------------------------------
# Steps for the individual installation methods
# ---------------------------------------------------------------------------

def _steps_repo(opts: InstallOptions, keyring: str = "") -> list[tuple[str, str]]:
    """Installation from the distribution repository (or the official NVIDIA repo)."""
    fam = opts.distro.family
    steps: list[tuple[str, str]] = []

    # The .run-file driver must be removed BEFORE installing packages.
    # Otherwise distribution mechanisms (e.g. nvidia-installer-cleanup on
    # Ubuntu) will fire nvidia-uninstall during unpacking and delete files
    # that the packages have just installed (including glvnd 10_nvidia.json),
    # causing the desktop to fall back to CPU software rendering.
    steps.append((
        "Usuwanie sterownika z pliku .run (jeśli obecny)",
        "if [ -x /usr/bin/nvidia-uninstall ]; then"
        " nvidia-uninstall --silent || true; fi\n"
        # a lock left by an earlier .run installation would make the packages
        # below uninstallable — the card goes back to packages, so it goes
        + (_SUSE_REMOVE_LOCKS + "\n" if fam == "suse" else "")
        + "true",
    ))

    if fam == "arch":
        # the open variant stays a literal package name (that plan is
        # unchanged); the closed one is resolved by the script at run time —
        # see _arch_closed_package. An empty gpu_name means an unrecognized
        # card, which the whole program treats as a new one (Turing+).
        wybor_pakietu = ""
        if opts.open_modules:
            pkg = "nvidia-open-dkms"
        else:
            wybor_pakietu = _arch_closed_package(
                not opts.gpu_name
                or gpu.is_turing_or_newer(opts.gpu_name, opts.gpu_pci_id)
            )
            pkg = '"$NV_PKG"'
        steps.append((
            "Usuwanie konfliktującej odmiany sterownika",
            "for p in nvidia nvidia-lts nvidia-open nvidia-open-dkms nvidia-dkms; do\n"
            '  pacman -Qq "$p" >/dev/null 2>&1 && pacman -Rdd --noconfirm "$p"\n'
            "done; true",
        ))
        steps.append((
            "Instalacja sterownika z repozytorium (pełna aktualizacja systemu)",
            f"{_ARCH_KERNEL_HEADERS}\n{wybor_pakietu}{_ARCH_LIB32_DRIVER}\n"
            f"pacman -Syu --noconfirm --needed {pkg} nvidia-utils nvidia-settings"
            ' $NV_LIB32 "${KERNEL_PKG}-headers"'
            ' || error "Instalacja pakietów nie powiodła się"',
        ))
        steps.append((
            "Kontrola integralności pakietów EGL (naprawa brakujących plików)",
            _ARCH_VERIFY_EGL_PACKAGES,
        ))

    elif fam == "fedora":
        # RPMFusion only when no enabled repository already provides
        # akmod-nvidia — distributions with their own driver repo
        # (e.g. Nobara) keep theirs, plain Fedora gets RPMFusion
        steps.append((
            "Włączanie repozytorium RPMFusion (free + nonfree)",
            "if dnf -q repoquery --qf '%{name}\\n' akmod-nvidia 2>/dev/null | grep -q .; then\n"
            '  echo "A repository with the NVIDIA driver is already available — skipping RPMFusion"\n'
            "else\n"
            '  dnf -y install'
            ' "https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm"'
            ' "https://mirrors.rpmfusion.org/nonfree/fedora/rpmfusion-nonfree-release-$(rpm -E %fedora).noarch.rpm"'
            " || true\nfi\ntrue",
        ))
        if opts.open_modules:
            # RPMFusion macro switching akmod-nvidia to open modules;
            # it must exist before akmods builds the module
            steps.append((
                "Włączanie otwartych modułów jądra (makro RPMFusion)",
                "printf '%%_with_kmod_nvidia_open 1\\n' > /etc/rpm/macros.nvidia-kmod"
                ' || error "Nie udało się zapisać makra RPM"',
            ))
        else:
            # The mirror branch: the macro file was written by an earlier
            # installation and NOTHING ever removed it, so every later
            # installation kept building open modules even with the checkbox
            # cleared. Without the macro RPMFusion decides for itself (the
            # spec has a "Runtime detection of kmod_nvidia_open" branch that
            # reads the card's PCI id), which is exactly what the user asked
            # for by clearing the box. Conditioned on the file being there —
            # on a system that never used open modules the step does nothing.
            steps.append((
                "Wyłączanie otwartych modułów jądra (makro RPMFusion)",
                """if [ -f /etc/rpm/macros.nvidia-kmod ]; then
  echo "Removing the open kernel module macro left by an earlier installation"
  rm -f /etc/rpm/macros.nvidia-kmod
fi
true""",
            ))
        # Only with a MOK password from the GUI — before the package, whose
        # %posttrans starts building at once (see _AKMODS_KEY_STEP)
        akmods_signing = bool(opts.mok_password_hash and mok_enrollment_applies(opts))
        if akmods_signing:
            steps.append(_AKMODS_KEY_STEP)
            steps.append(_akmods_enroll_before_install(opts.mok_password_hash))
        steps.append((
            "Instalacja sterownika (akmod-nvidia)",
            _FEDORA_REPO_INSTALL,
        ))
        steps.append((
            "Budowanie modułu jądra (akmods — może potrwać kilka minut)",
            'akmods --force || error "Budowanie modułu jądra nie powiodło się"',
        ))
        if akmods_signing:
            steps.append(_AKMODS_VERIFY_STEP)

    elif fam == "suse":
        # The official NVIDIA repository provides the userspace packages
        # (nvidia-video-G0X); added only when no repo points at it yet —
        # a system with the repo already configured is left untouched.
        repo_url = nvidia_versions.suse_repo_url(opts.distro)
        steps.append((
            "Dodawanie repozytorium NVIDIA (zypper)",
            # Three states, not two: the repository can be missing, present and
            # enabled, or present but DISABLED. `zypper lr` lists disabled ones
            # too, so testing for the URL alone would treat a disabled repo as
            # ready — and the installation would then fail on packages nothing
            # provides. A disabled NVIDIA repo is a real setup: it is what you
            # switch off to keep a system update from pulling the driver in by
            # itself (openSUSE installs it via modalias supplements).
            'NV_ALIAS="$(zypper -n lr -u 2>/dev/null'
            " | awk -F'|' '/download\\.nvidia\\.com\\/opensuse/"
            ' {gsub(/^ +| +$/,"",$2); print $2; exit}\')"\n'
            'if [ -z "$NV_ALIAS" ]; then\n'
            f"  zypper -n ar -f '{repo_url}' NVIDIA"
            ' || error "Dodawanie repozytorium NVIDIA nie powiodło się"\n'
            "elif ! zypper -n lr -u -E 2>/dev/null"
            " | grep -q 'download.nvidia.com/opensuse'; then\n"
            '  echo "The NVIDIA repository is disabled — enabling it ($NV_ALIAS)"\n'
            '  zypper -n mr -e "$NV_ALIAS"'
            ' || error "Włączenie repozytorium NVIDIA nie powiodło się"\n'
            "fi\n"
            "zypper -n --gpg-auto-import-keys refresh"
            ' || error "Odświeżanie repozytoriów nie powiodło się"',
        ))
        steps.append((
            "Instalacja sterownika z repozytorium (zypper)",
            _suse_repo_install(opts.open_modules,
                               _suse_generations(opts.gpu_name,
                                                 opts.gpu_pci_id)),
        ))

    else:  # debian family
        # plain Debian with a MOK password: key first, signature after the
        # driver (see _debian_dkms_enroll_before_install)
        debian_signing = bool(opts.mok_password_hash and mok_enrollment_applies(opts))
        if opts.distro.ubuntu_based:
            pkg = opts.repo_package or "nvidia-driver-580"
            steps.append((
                "Odświeżanie listy pakietów",
                'apt-get update || error "apt-get update nie powiodło się"',
            ))
            if opts.ubuntu_signed_modules:
                steps.append(_ubuntu_signed_install(pkg))
            elif _UBUNTU_DRIVER_RE.match(pkg):
                # Secure Boot off: Canonical-signed modules all the same,
                # DKMS only when this kernel has none (decision 2026-11-08)
                steps.append(_ubuntu_signed_install(pkg, required=False))
            else:
                steps.append((
                    f"Instalacja sterownika ({pkg})",
                    f'apt-get -y install {pkg} || error "Instalacja pakietu nie powiodła się ({pkg})"',
                ))
        elif opts.repo_source == "nvidia":
            # Plain Debian, the official NVIDIA repository — the only package
            # source for RTX 50xx cards (the Debian repo ends at 550).
            # Debian and NVIDIA packages must not mix, hence the cleanup.
            # Always nvidia-open: "cuda-drivers" used for the closed variant
            # depends only on nvidia-open (debian13 repo, 2026-10-29), and even
            # nvidia-driver there requires nvidia-kernel-open-dkms — the
            # "closed" choice silently installed open modules. The GUI locks
            # the checkbox on for this source; a closed request (CLI) gets
            # the same open package instead of a misleading name.
            pkg = "nvidia-open"
            steps.append((
                "Odinstalowanie sterownika z repozytorium Debiana (jeśli obecny)",
                _removal_commands("debian"),
            ))
            steps.append((
                "Dodawanie oficjalnego repozytorium NVIDIA (cuda-keyring)",
                f'apt-get -y install "{keyring}"'
                ' || error "Instalacja pakietu cuda-keyring nie powiodła się"\n'
                'apt-get update || error "apt-get update nie powiodło się"',
            ))
            if debian_signing:
                steps.append(_debian_dkms_enroll_before_install(opts.mok_password_hash))
            steps.append((
                f"Instalacja sterownika z repozytorium NVIDIA ({pkg})",
                f"apt-get -y install linux-headers-amd64 {pkg}"
                f' || error "Instalacja pakietu nie powiodła się ({pkg})"',
            ))
            if debian_signing:
                steps.append(_RUN_VERIFY_STEP)
        else:
            steps.append((
                "Odinstalowanie sterownika z repozytorium NVIDIA (jeśli obecny)",
                _removal_commands("debian") + "\n" + _REMOVE_NVIDIA_REPO,
            ))
            steps.append((
                "Włączanie sekcji contrib / non-free / non-free-firmware",
                # Debian may use the classic sources.list or the deb822 format
                _DEBIAN_NONFREE_SECTIONS,
            ))
            if debian_signing:
                steps.append(_debian_dkms_enroll_before_install(opts.mok_password_hash))
            steps.append((
                "Instalacja sterownika (nvidia-driver)",
                "apt-get -y install nvidia-driver firmware-misc-nonfree"
                " linux-headers-amd64"
                ' || error "Instalacja pakietów nie powiodła się"',
            ))
            if debian_signing:
                steps.append(_RUN_VERIFY_STEP)

    # Common configuration after installing from the repository
    steps.append(("Konfiguracja modprobe (blokada nouveau, modeset)", _modprobe_config(opts)))
    steps.append(("Blokada eksperymentalnego sterownika nova", _BLOCK_NOVA))
    steps.append(_initramfs_step(opts.distro))
    return steps


def _steps_nvk(opts: InstallOptions) -> list[tuple[str, str]]:
    """Switching to the open NVK / Mesa driver (nouveau)."""
    fam = opts.distro.family
    extra: list[tuple[str, str]] = []  # extra steps depending on the distribution
    if fam == "arch":
        install = (
            f"{_ARCH_LIB32_MESA}\n"
            "pacman -Syu --noconfirm --needed mesa vulkan-nouveau vulkan-icd-loader"
            ' vulkan-tools $NV_LIB32 || error "Instalacja pakietów Mesa nie powiodła się"'
        )
        firmware = (
            "pacman -S --noconfirm --needed linux-firmware"
            ' || error "Instalacja pakietu linux-firmware nie powiodła się"'
        )
    elif fam == "fedora":
        extra.append((
            "Uzupełnianie modułu nouveau (pakiet kernel-modules)",
            _NOUVEAU_KERNEL_MODULES_FEDORA,
        ))
        install = (
            "dnf -y install mesa-vulkan-drivers mesa-dri-drivers vulkan-tools"
            ' || error "Instalacja pakietów Mesa nie powiodła się"'
        )
        firmware = (
            "dnf -y install nvidia-gpu-firmware"
            ' || error "Instalacja pakietu nvidia-gpu-firmware nie powiodła się"'
        )
    elif fam == "suse":
        # The NVK Vulkan driver (libvulkan_nouveau) exists in Tumbleweed;
        # older Leap releases ship a Mesa without it — then only the warning
        # fires and the desktop still runs on nouveau OpenGL.
        install = (
            "zypper -n in Mesa Mesa-dri libvulkan1 vulkan-tools"
            ' || error "Instalacja pakietów Mesa nie powiodła się"\n'
            "if zypper -n se -x -t package libvulkan_nouveau >/dev/null 2>&1; then\n"
            "  zypper -n in libvulkan_nouveau"
            ' || error "Instalacja pakietu nie powiodła się (libvulkan_nouveau)"\n'
            "else\n"
            '  echo "WARNING: the libvulkan_nouveau (NVK) package is not available'
            ' in the repositories — only OpenGL (nouveau) will work"\n'
            "fi"
        )
        firmware = (
            "zypper -n in kernel-firmware-nvidia"
            ' || error "Instalacja pakietu nie powiodła się (kernel-firmware-nvidia)"'
        )
    elif opts.use_backports and not opts.distro.ubuntu_based:
        # Plain Debian with an RTX 50xx (Blackwell) card: the stable release is
        # too old in three places at once — the kernel (nouveau without GB20x),
        # Mesa < 25.2 (NVK without Blackwell) and firmware without GSP r570.
        # All three components come from the official backports.
        extra.append((
            "Włączanie oficjalnych backportów Debiana",
            ". /etc/os-release\n"
            'BP="${VERSION_CODENAME}-backports"\n'
            'if ! apt-cache policy | grep -q "$BP"; then\n'
            '  echo "deb http://deb.debian.org/debian ${BP} main contrib'
            ' non-free non-free-firmware"'
            " > /etc/apt/sources.list.d/nvidia-installer-backports.list\n"
            "fi\n" + _DEBIAN_NONFREE_SECTIONS,
        ))
        extra.append((
            "Instalacja nowszego jądra z backportów (wymagane dla RTX 50xx)",
            'apt-get -y -t "$BP" install linux-image-amd64'
            ' || error "Instalacja jądra z backportów nie powiodła się"',
        ))
        # libgl1-mesa-dri from the same version as the Vulkan driver —
        # mixing Mesa versions (GL 25.0 + Vulkan 25.2) breaks the desktop
        install = (
            'apt-get -y -t "$BP" install mesa-vulkan-drivers libgl1-mesa-dri'
            " mesa-utils vulkan-tools"
            ' || error "Instalacja pakietów Mesa z backportów nie powiodła się"'
            + "\n" + _debian_lib32_mesa('-t "$BP"')
        )
        # GSP firmware for nouveau lives in firmware-nvidia-graphics (the
        # backports build carries nvidia/gb202/gsp/gsp-570.144.bin, i.e.
        # Blackwell). firmware-nouveau does not exist in ANY Debian release —
        # that call always failed and only the firmware-misc-nonfree fallback
        # saved it, and only indirectly: that package ships nothing but the
        # tegra* directories and merely RECOMMENDS firmware-nvidia-graphics.
        # With recommends disabled, or when firmware-misc-nonfree is already
        # installed (apt then adds no missing recommends), the card was left
        # without GSP firmware and nouveau could not drive it.
        firmware = (
            'apt-get -y -t "$BP" install firmware-nvidia-graphics'
            ' || apt-get -y -t "$BP" install firmware-misc-nonfree'
            ' || error "Instalacja firmware nouveau nie powiodła się"'
        )
    else:
        install = (
            "apt-get update || true\n"
            "apt-get -y install mesa-vulkan-drivers mesa-utils vulkan-tools"
            ' || error "Instalacja pakietów Mesa nie powiodła się"'
            + "\n" + _debian_lib32_mesa()
        )
        if opts.distro.ubuntu_based:
            firmware = (
                "apt-get -y install linux-firmware"
                ' || error "Instalacja pakietu linux-firmware nie powiodła się"'
            )
        else:
            # Plain Debian: the GSP firmware for nouveau sits in
            # firmware-nvidia-graphics, in the non-free-firmware section (see
            # the comment in the backports branch above). firmware-misc-nonfree
            # stays as the fallback for releases that package firmware
            # differently — it only recommends the right package, so it is the
            # second choice, not the first.
            firmware = (
                _DEBIAN_NONFREE_SECTIONS + "\n"
                "apt-get -y install firmware-nvidia-graphics"
                " || apt-get -y install firmware-misc-nonfree"
                ' || error "Instalacja firmware nouveau nie powiodła się"'
            )
    return [
        ("Odinstalowanie sterownika NVIDIA (jeśli obecny)", _removal_commands(fam)),
        ("Usuwanie blokady nouveau i konfiguracji NVIDIA", _REMOVE_MODPROBE_CONFIG),
        ("Usuwanie wymuszeń NVIDIA w zmiennych środowiskowych", _REMOVE_GL_ENV),
        ("Usuwanie parametrów nvidia-drm z konfiguracji GRUB", _REMOVE_KERNEL_PARAMS),
        *extra,
        ("Instalacja sterownika NVK / Mesa", install),
        (
            "Instalacja firmware GPU (GSP — wymagany na kartach RTX)",
            firmware + "\n" + _GSP_FIRMWARE_CHECK + "\n" + _NOUVEAU_MODULE_CHECK,
        ),
        ("Wymuszanie nouveau w initramfs (wczesny KMS)", _FORCE_NOUVEAU_EARLY_KMS),
        ("Blokada eksperymentalnego sterownika nova", _BLOCK_NOVA),
        _initramfs_step(opts.distro),
    ]


# .run under Secure Boot on plain Debian. nvidia-installer builds the module
# ITSELF and only registers the result with DKMS, so DKMS never signs it; in
# --silent mode the installer answers its own question "Would you like to
# sign the NVIDIA kernel module?" with "Install without signing" (Debian 13,
# 2026-10-30: unsigned 595.112.07 with Secure Boot on and the DKMS key
# enrolled — it would have been rejected at the next boot). NVIDIA's README
# ("Installing the NVIDIA Driver", module signing) has the installer sign
# with a key pair given by --module-signing-secret-key/--module-signing-public-key;
# the pair used is the DKMS one (`mok_signing_key`/`mok_certificate` from
# framework.conf, Debian defaults /var/lib/dkms/mok.*), so the module the
# installer builds and the ones DKMS rebuilds for new kernels carry the same
# signature and one enrolled MOK covers both. A missing pair is created with
# `dkms generate_mok` (man dkms).
#
# The module is signed when Secure Boot is on OR the key pair already exists.
# Deciding by Secure Boot alone left a hole (audit 11.11.2026): with the key
# enrolled ahead ("na zapas") and Secure Boot still off, a later .run
# installation — a driver update — asked for no password and built an
# UNSIGNED module for the running kernel, while Diagnostics kept saying the
# key is enrolled; switching Secure Boot on then ended black. An existing
# pair is also what DKMS signs the other kernels' modules with in this very
# installation, so the running kernel now gets the same signature. Secure
# Boot off and no pair yet: the flags stay empty, as before.
_RUN_SIGN_IF = (
    "if LC_ALL=C mokutil --sb-state 2>/dev/null | grep -q 'SecureBoot enabled'"
    ' || { [ -f "$MOK_KEY" ] && [ -f "$MOK_CERT" ]; }; then'
)
_RUN_MODULE_SIGNING = (
    'NV_SIGN_FLAGS=""\n'
    "MOK_KEY=\"$(grep -hsE '^[[:space:]]*mok_signing_key=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    "MOK_CERT=\"$(grep -hsE '^[[:space:]]*mok_certificate=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    'MOK_KEY="${MOK_KEY:-/var/lib/dkms/mok.key}"\n'
    'MOK_CERT="${MOK_CERT:-/var/lib/dkms/mok.pub}"\n'
    + _RUN_SIGN_IF + "\n"
    '  if [ ! -f "$MOK_KEY" ] || [ ! -f "$MOK_CERT" ]; then\n'
    '    dkms generate_mok || error "Nie udało się utworzyć klucza DKMS (dkms generate_mok)"\n'
    "  fi\n"
    '  echo "The module will be signed with the DKMS key: $MOK_CERT"\n'
    '  NV_SIGN_FLAGS="--module-signing-secret-key=$MOK_KEY --module-signing-public-key=$MOK_CERT"\n'
    "fi"
)


# Ubuntu family (Ubuntu, Kubuntu, Mint, Pop!_OS), .run under Secure Boot:
# Ubuntu's own MOK, the pair its dkms signs every out-of-tree module with —
# dkms maps ID=ubuntu / ID_LIKE starting with ubuntu to
# /var/lib/shim-signed/mok/MOK.priv + MOK.der and creates a missing pair with
# `update-secureboot-policy --new-key` from shim-signed (Ubuntu security docs:
# "DKMS builds include a signing step that uses the MOK"). Signing the .run
# module with that pair makes it and the DKMS rebuilds for new kernels carry
# one signature, covered by one enrolled MOK — the Debian scheme with
# Ubuntu's key. The GUI offers this only when mokutil and
# update-secureboot-policy exist (Pop!_OS 24.04 has no mokutil — it keeps the
# warning). Added 11.11.2026; before, .run there only warned.
_UBUNTU_MOK_KEY_LOOKUP = (
    "MOK_KEY=\"$(grep -hsE '^[[:space:]]*mok_signing_key=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    "MOK_CERT=\"$(grep -hsE '^[[:space:]]*mok_certificate=' /etc/dkms/framework.conf"
    " /etc/dkms/framework.conf.d/*.conf | tail -n1 | cut -d= -f2- | tr -d '\"')\"\n"
    'MOK_KEY="${MOK_KEY:-/var/lib/shim-signed/mok/MOK.priv}"\n'
    'MOK_CERT="${MOK_CERT:-/var/lib/shim-signed/mok/MOK.der}"\n'
    'if [ ! -f "$MOK_KEY" ] || [ ! -f "$MOK_CERT" ]; then\n'
    '  command -v update-secureboot-policy >/dev/null 2>&1 || error "Brak update-secureboot-policy'
    ' (pakiet shim-signed) — nie da się utworzyć klucza MOK Ubuntu"\n'
    '  # the same as dkms: --new-key refuses to run while the certificate exists\n'
    '  rm -f "$MOK_CERT"\n'
    '  SHIM_NOTRIGGER=y update-secureboot-policy --new-key'
    ' || error "Nie udało się utworzyć klucza MOK Ubuntu (update-secureboot-policy --new-key)"\n'
    "fi\n"
    '[ -f "$MOK_KEY" ] && [ -f "$MOK_CERT" ] || error "Brak klucza MOK Ubuntu ($MOK_CERT)"\n'
    'echo "Ubuntu MOK certificate: $MOK_CERT"\n'
)
# Without a password (the GUI warned and the user went on, or no tools) the
# block signs only when it can: the pair exists (whatever the Secure Boot
# state — see _RUN_SIGN_IF), or Secure Boot is on and the pair can be made.
# A missing update-secureboot-policy must not fail the step; the module then
# goes in unsigned as before.
_RUN_SIGN_IF_UBUNTU = (
    "if { [ -f /var/lib/shim-signed/mok/MOK.priv ]"
    " && [ -f /var/lib/shim-signed/mok/MOK.der ]; }"
    " || { LC_ALL=C mokutil --sb-state 2>/dev/null | grep -q 'SecureBoot enabled'"
    " && command -v update-secureboot-policy >/dev/null 2>&1; }; then"
)
_RUN_MODULE_SIGNING_UBUNTU = (
    'NV_SIGN_FLAGS=""\n'
    + _RUN_SIGN_IF_UBUNTU + "\n"
    + "".join("  " + line + "\n" for line in _UBUNTU_MOK_KEY_LOOKUP.rstrip("\n").split("\n"))
    + '  echo "The module will be signed with the Ubuntu MOK: $MOK_CERT"\n'
    '  NV_SIGN_FLAGS="--module-signing-secret-key=$MOK_KEY --module-signing-public-key=$MOK_CERT"\n'
    "fi"
)


def _ubuntu_enroll_before_install(password_hash: str) -> tuple[str, str]:
    return ("Zgłaszanie klucza MOK Ubuntu do Secure Boot",
            _UBUNTU_MOK_KEY_LOOKUP + _mok_import_cmds(password_hash))


def ubuntu_run_signing_applies(opts: "InstallOptions") -> bool:
    """.run on the Ubuntu family — signed with Ubuntu's MOK (see above)."""
    d = opts.distro
    return d.family == "debian" and d.ubuntu_based and opts.method == "run"


# Debian family, .run: the 32-bit half of the driver. nvidia-installer puts
# its 32-bit libraries only into a compat32 directory that already exists
# (/usr/lib/i386-linux-gnu on multiarch) — otherwise "Unable to find a
# suitable destination to install 32-bit compatibility libraries" and 32-bit
# games (Steam, Wine/Proton) are left without the NVIDIA driver. Seen on every
# Debian 13 .run (i386 not enabled) and on Mint 22.3 11.11.2026 (i386 enabled
# but no :i386 package yet, so the directory did not exist). With i386
# enabled, libc6:i386 + libglvnd0:i386 (the dispatch library NVIDIA's 32-bit
# GL plugs into) create the directory; without it the step only says so —
# enabling the architecture is the user's choice (enable_i386, asked in the
# GUI). A failure of the 32-bit packages does not stop the 64-bit driver.
_DEBIAN_RUN_LIB32 = (
    "if dpkg --print-foreign-architectures | grep -qx i386; then\n"
    "  apt-get -y install libc6:i386 libglvnd0:i386"
    ' || echo "WARNING: 32-bit libraries (libc6:i386 libglvnd0:i386) could not be'
    ' installed — the driver will have no 32-bit part"\n'
    "else\n"
    '  echo "The i386 architecture is not enabled — the driver\'s 32-bit libraries'
    ' (32-bit games, Steam) will not be installed"\n'
    "fi"
)


# Debian family, .run: headers come from apt by the running kernel's exact
# name. A system not updated for a few weeks runs a kernel whose headers the
# mirror no longer carries (Debian 13 image from July: 6.12.94 running,
# only 6.12.115 on the mirror) — apt then failed with "Unable to locate
# package" and the step said only "dependencies failed" (audit 1.2.0, W4).
# Checked after apt-get update, before anything is installed: no `build`
# for the running kernel AND apt does not know its headers package → a clear
# error. Headers installed earlier (build present) or available from apt:
# the step goes on exactly as before. Building for a newer kernel
# (--kernel-name, as Arch/Fedora/openSUSE do) is a separate decision.
_DEBIAN_RUN_HEADERS_CHECK = (
    'if [ ! -e "/lib/modules/$(uname -r)/build" ]'
    ' && ! apt-cache show "linux-headers-$(uname -r)" >/dev/null 2>&1; then\n'
    '  error "Brak nagłówków uruchomionego jądra — zaktualizuj system,'
    ' zrestartuj komputer i spróbuj ponownie ($(uname -r))"\n'
    "fi\n"
)


def _steps_run(opts: InstallOptions, runfile: str) -> list[tuple[str, str]]:
    """Installation from a downloaded NVIDIA .run file."""
    fam = opts.distro.family
    if fam == "arch":
        deps = (
            f"{_ARCH_KERNEL_HEADERS}\n"
            "pacman -Syu --noconfirm --needed base-devel dkms"
            ' "${KERNEL_PKG}-headers"'
            ' || error "Instalacja zależności nie powiodła się"'
        )
    elif fam == "fedora":
        deps = (
            "dnf -y install gcc make dkms kernel-devel kernel-headers"
            " libglvnd-devel libglvnd-glx libglvnd-opengl"
            ' || error "Instalacja zależności nie powiodła się"'
        )
    elif fam == "suse":
        # Kernel headers match the running kernel's flavor (default / longterm
        # etc. — the suffix of uname -r). dkms is missing from some Leap
        # releases' repositories: then the .run installer builds the module
        # only for the running kernel (NV_DKMS_FLAG stays empty) instead of
        # failing the whole installation; _DKMS_ALL_KERNELS degrades to
        # warnings the same way.
        deps = (
            "zypper -n --gpg-auto-import-keys refresh || true\n"
            "zypper -n in gcc make libglvnd-devel pkg-config"
            ' || error "Instalacja zależności nie powiodła się"\n'
            'FLAVOR="$(uname -r)"; FLAVOR="${FLAVOR##*-}"\n'
            'zypper -n in "kernel-${FLAVOR}-devel"'
            " || zypper -n in kernel-default-devel"
            ' || error "Instalacja nagłówków jądra nie powiodła się"\n'
            'NV_DKMS_FLAG="--dkms"\n'
            "command -v dkms >/dev/null 2>&1 || zypper -n in dkms || true\n"
            "if ! command -v dkms >/dev/null 2>&1; then\n"
            '  echo "WARNING: the dkms package is unavailable — the module will'
            ' be built only for the running kernel"\n'
            '  NV_DKMS_FLAG=""\n'
            "fi"
        )
    else:
        deps = (
            ('dpkg --add-architecture i386'
             ' || error "Nie udało się włączyć architektury i386"\n'
             if opts.enable_i386 else "")
            + 'apt-get update || error "apt-get update nie powiodło się"\n'
            + _DEBIAN_RUN_HEADERS_CHECK
            + 'apt-get -y install build-essential dkms "linux-headers-$(uname -r)"'
            " libglvnd-dev pkg-config"
            ' || error "Instalacja zależności nie powiodła się"\n'
            + _DEBIAN_RUN_LIB32
        )

    # Module flavor flag depending on the driver version — both ways: since
    # 560 the installer defaults to open, so the closed choice must be explicit
    open_flag = (
        nvidia_versions.open_module_flag(opts.run_version) if opts.open_modules
        else nvidia_versions.closed_module_flag(opts.run_version)
    )
    # suse: --dkms only when dkms is actually available (the deps step above
    # sets NV_DKMS_FLAG); other families keep the literal flag — plans unchanged
    dkms_flag = "$NV_DKMS_FLAG" if fam == "suse" else "--dkms"
    # A loaded nvidia module (.run installation with the driver running,
    # e.g. changing the version from a repository driver): the 595.84 installer
    # then asks to skip the check and in --silent mode ABORTS by default
    # ("Answer: Abort installation" — the EndeavourOS 2026-07-05 case).
    # Consent is given upfront with --allow-installation-with-running-driver;
    # older installers (including Legacy branches) don't know this flag, so the
    # condition checks the actual state (the module in /proc/modules) AND the
    # installer's capabilities (the flag in --advanced-options). With the nvidia
    # module inactive — the nouveau/NVK path, on which previous cycles passed —
    # the variable stays empty and the command is as before.
    allow_running = (
        'NV_ALLOW_RUNNING=""\n'
        "if grep -q '^nvidia ' /proc/modules"
        f' && sh "{runfile}" --advanced-options 2>/dev/null'
        " | grep -q -- --allow-installation-with-running-driver; then\n"
        '  echo "The nvidia module is loaded — passing the installer consent'
        ' to install with the driver running"\n'
        '  NV_ALLOW_RUNNING="--allow-installation-with-running-driver"\n'
        "fi"
    )
    # --skip-module-load is unknown to old installers: 340.108 stopped at once
    # with "unrecognized option" / "Invalid commandline", so no Legacy 340
    # .run could ever install, not even on a kernel it builds for (Mint 22.3,
    # 2026-12-04). Same check as above — the flag in --advanced-options.
    # Without it the installer tries the trial load and fails while nouveau
    # holds the card, which is no worse than before.
    skip_load = (
        'NV_SKIP_LOAD=""\n'
        f'if sh "{runfile}" --advanced-options 2>/dev/null'
        " | grep -q -- --skip-module-load; then\n"
        '  NV_SKIP_LOAD="--skip-module-load"\n'
        "else\n"
        '  echo "This installer has no --skip-module-load option — the trial'
        ' module load is not skipped"\n'
        "fi"
    )
    # Arch: the kernel may have been upgraded by the dependency step — pick the
    # kernel to build for (see _ARCH_RUN_TARGET_KERNEL). Fedora and openSUSE:
    # the headers may exist only for a newer kernel (see
    # _run_target_kernel_newest). Debian asks apt for linux-headers-$(uname -r)
    # by name, so it keeps building for `uname -r` — plans unchanged.
    if fam == "arch":
        target_kernel = _ARCH_RUN_TARGET_KERNEL + "\n"
        toolchain_env = _llvm_kernel_env("$NV_KERNEL")
        kernel_flag = " $NV_KERNEL_FLAG"
    elif fam in ("fedora", "suse"):
        target_kernel = _run_target_kernel_newest(same_flavor=fam == "suse") + "\n"
        toolchain_env = _llvm_kernel_env("$NV_KERNEL")
        kernel_flag = " $NV_KERNEL_FLAG"
    else:
        target_kernel = ""
        toolchain_env = _llvm_kernel_env()
        kernel_flag = ""
    # plain Debian and Fedora: sign the module under Secure Boot (see
    # _RUN_MODULE_SIGNING)
    signing, sign_flag = "", ""
    ubuntu_run = ubuntu_run_signing_applies(opts)
    if _signs_with_own_key(opts.distro) or ubuntu_run:
        signing = _RUN_MODULE_SIGNING_UBUNTU if ubuntu_run else _RUN_MODULE_SIGNING
        if opts.mok_password_hash:
            # enrolling the key ahead of Secure Boot (Secure Boot still off):
            # the module has to be signed now, or the enrolled key would cover
            # nothing and turning Secure Boot on later still ends black
            signing = signing.replace(
                _RUN_SIGN_IF_UBUNTU if ubuntu_run else _RUN_SIGN_IF,
                "if true; then  # MOK enrollment requested — sign regardless of Secure Boot", 1)
        signing, sign_flag = signing + "\n", " $NV_SIGN_FLAGS"
    # Fedora, plain Debian and the Ubuntu family with a MOK password: key
    # enrolled first, signature checked after the module exists (see
    # _dkms_enroll_before_install; Debian since 2026-11-08 — enrolling last
    # checked only the running kernel; Ubuntu's MOK since 2026-11-11)
    enroll_first = bool(opts.mok_password_hash and mok_enrollment_applies(opts))
    return [
        ("Instalacja zależności do budowania modułu jądra", deps),
    ] + ([(_ubuntu_enroll_before_install if ubuntu_run else _dkms_enroll_before_install)(
        opts.mok_password_hash)] if enroll_first else []) + [
        ("Odinstalowanie poprzednich sterowników", _removal_commands(fam)),
        ("Blokada eksperymentalnego sterownika nova", _BLOCK_NOVA),
        (
            "Instalacja sterownika NVIDIA z pliku .run (może potrwać kilka minut)",
            # The installation happens from a running desktop, so nouveau (or
            # the old nvidia module) still holds the card: --no-nouveau-check
            # then doesn't abort the installation, and --skip-module-load skips
            # the trial module load, which would fail. The nouveau blacklist is
            # written only AFTER this step: the installer is the step most
            # likely to fail (a module that does not build on a new kernel),
            # and with the old driver already removed a blacklist written
            # first left the next boot without any driver (audit 11.11.2026).
            # A blacklist left by an earlier installation is handled by
            # nv_rescue in the script header.
            target_kernel + toolchain_env + "\n" + allow_running + "\n" + skip_load + "\n" + signing
            + f'env $NV_TOOLCHAIN_ENV sh "{runfile}" --silent --accept-license {dkms_flag} --no-x-check'
            f' --no-nouveau-check $NV_SKIP_LOAD $NV_ALLOW_RUNNING{kernel_flag}{sign_flag}{open_flag}'
            ' || error "Instalator NVIDIA zwrócił błąd — szczegóły w /var/log/nvidia-installer.log"',
        ),
        ("Konfiguracja modprobe (blokada nouveau, modeset)", _modprobe_config(opts)),
        ("Budowanie modułu DKMS dla pozostałych jąder", _DKMS_ALL_KERNELS),
    ] + ([_RUN_VERIFY_STEP] if enroll_first else []) + ([(
        # only openSUSE pulls the driver in by itself on an update — see the
        # comment at _SUSE_LOCK_PATTERNS
        "Blokada pakietów NVIDIA w zypperze (ochrona instalacji .run)",
        _SUSE_ADD_LOCKS,
    )] if fam == "suse" else []) + [
        _initramfs_step(opts.distro),
    ]


# Free space on /boot BEFORE anything changes. Every method rebuilds the
# initramfs and the repository / .run ones may pull a new kernel; a full /boot
# stopped the initramfs step halfway with nouveau already blacklisted — the
# next boot would have been black (Fedora 44, 2026-11-05: rescue images left
# by old machine-ids). Needed: two of the largest regular initramfs (one being
# rewritten, one for a pulled kernel) + 30 MB for vmlinuz, at least 100 MB.
# Rescue images do not count — they are not rebuilt. No initramfs in /boot
# (systemd-boot keeping them on the ESP, openSUSE) — nothing to check, a no-op.
_BOOT_SPACE_STEP = (
    "Kontrola wolnego miejsca na /boot",
    r"""BIG_KB=0
for f in /boot/initrd* /boot/initramfs*; do
  [ -f "$f" ] || continue
  case "$f" in *rescue*) continue ;; esac
  s="$(du -k "$f" 2>/dev/null | cut -f1)"
  [ "${s:-0}" -gt "$BIG_KB" ] && BIG_KB="$s"
done
if [ "$BIG_KB" -eq 0 ]; then
  echo "No initramfs in /boot — nothing to check"
else
  NEED_KB=$((BIG_KB * 2 + 30 * 1024))
  [ "$NEED_KB" -lt 102400 ] && NEED_KB=102400
  FREE_KB="$(df -Pk /boot | awk 'NR==2 {print $4}')"
  echo "/boot: free $((FREE_KB / 1024)) MB, needed about $((NEED_KB / 1024)) MB (largest initramfs $((BIG_KB / 1024)) MB)"
  if [ "${FREE_KB:-0}" -lt "$NEED_KB" ]; then
    echo "Largest files in /boot:"
    ls -lhS /boot 2>/dev/null | sed -n '2,9p'
    error "Za mało miejsca na /boot — nic nie zostało zmienione. Usuń stare jądra albo obrazy ratunkowe (rescue) i spróbuj ponownie (wolne $((FREE_KB / 1024)) MB, potrzeba ok. $((NEED_KB / 1024)) MB)"
  fi
fi""",
)


def build_plan(
    opts: InstallOptions, runfile: str = "", keyring: str = ""
) -> tuple[list[str], str]:
    """Builds the installation plan: (list of step labels, bash script content)."""
    if opts.method == "repo":
        steps = _steps_repo(opts, keyring)
    elif opts.method == "nvk":
        steps = _steps_nvk(opts)
    elif opts.method == "run":
        steps = _steps_run(opts, runfile)
    else:
        raise ValueError(f"Nieznana metoda instalacji: {opts.method}")

    # A common, purely diagnostic step at the end of every method — see the
    # comment near _BOOT_REPORT_STEP. Opt-in: when the option is disabled the
    # installation cleans up the service from earlier installations.
    # Secure Boot: Fedora and plain Debian enroll the key BEFORE the driver
    # (_steps_repo, _steps_run) — enrolling at the end is gone (2026-11-08).
    # _mok_enroll_step stays for Diagnostics (driver already installed).

    steps.append(_BOOT_REPORT_STEP if opts.boot_report else _BOOT_REPORT_REMOVE_STEP)

    # Optional Timeshift snapshot as the very first step — see _SNAPSHOT_STEP.
    # Off by default (opts.snapshot=False), so existing plans stay unchanged.
    if opts.snapshot:
        steps.insert(0, _SNAPSHOT_STEP)
    # ...and before it the /boot check — see _BOOT_SPACE_STEP
    steps.insert(0, _BOOT_SPACE_STEP)

    lines = [_SCRIPT_HEADER]
    for label, cmds in steps:
        lines.append(f'step "{label}"')
        lines.append(cmds)
    lines.append('echo "@SUCCESS@"')
    return [s[0] for s in steps], "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Thread that runs the installation (download + script via pkexec)
# ---------------------------------------------------------------------------

class InstallThread(QThread):
    """Runs the whole installation in the background, reporting progress via Qt signals."""

    sig_log = Signal(str)            # next log line
    sig_step = Signal(int, int, str)  # step number, step count, label
    sig_download = Signal(int)       # .run file download percentage
    sig_finished = Signal(bool, str)  # success?, final message

    def __init__(self, opts: InstallOptions, sudo_password: str = "", parent=None):
        super().__init__(parent)
        self.opts = opts
        # Fallback when the system has no pkexec: password for sudo -S,
        # fetched and verified earlier by the GUI (never goes to the logs)
        self._sudo_password = sudo_password
        # Set by the MOK enrollment step (@MOK_PENDING@) — see _mok_enroll_step
        self.mok_pending = False
        # Set by nv_rescue (@NOUVEAU_RESTORED@): the installation failed with
        # no driver left, so the nouveau blacklist was taken off
        self.nouveau_restored = False

    def _emit(self, text: str) -> None:
        """A download message — to the log file as well, not just the window.

        The download helpers used to emit straight to the GUI, so "Pobieranie:",
        "Suma SHA-256 zgodna…" and "już pobrany — używam kopii lokalnej" never
        reached logs/instalacja-*.log (Ubuntu and Debian 13, 2026-10-29). While
        the thread runs, run() sets _log_line to its log(), which writes the
        file and the window; outside run() (tests) it is the bare signal.
        """
        log_line = getattr(self, "_log_line", None)
        if log_line is not None:
            log_line(text)
        else:
            self.sig_log.emit(text)

    # ---- downloading the .run file ---------------------------------------
    def _verify_runfile(self, path: str) -> bool:
        """Checks the .run installer's built-in checksum (without root).

        Catches files truncated during download (e.g. a hard kill of the
        program leaves a > 50 MB file in the cache that looks complete)
        as well as ones corrupted or swapped along the way.
        """
        self._emit(tr("Sprawdzanie integralności pliku .run..."))
        code, _, _ = utils.run(["sh", path, "--check"], timeout=300)
        return code == 0

    def _verify_sha256(self, path, url: str) -> bool:
        """Compares the file with the .sha256sum NVIDIA publishes next to it.

        The built-in --check only proves the archive is self-consistent; the
        published checksum also ties it to what NVIDIA released. When the
        checksum file cannot be fetched (old branch without one, network
        hiccup) the check is skipped with a note — --check still guards
        against a truncated file.
        """
        import hashlib

        import requests

        try:
            r = requests.get(url + ".sha256sum", timeout=30,
                             headers={"User-Agent": "Mozilla/5.0 (nvidia-installer-gui)"})
            r.raise_for_status()
            expected = r.text.split()[0].lower()
        except Exception:
            self._emit(tr("Brak sumy SHA-256 od NVIDII — pomijam porównanie"))
            return True
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        ok = h.hexdigest() == expected
        self._emit(
            tr("Suma SHA-256 zgodna z opublikowaną przez NVIDIĘ") if ok
            else tr("Suma SHA-256 NIEZGODNA z opublikowaną przez NVIDIĘ")
        )
        return ok

    @staticmethod
    def _prune_runfile_cache(keep) -> None:
        """Keeps the cache at two .run files: the one in use and the newest other.

        Every driver release is ~400 MB and nothing ever removed old ones. The
        second file stays for a quick way back to the previous version.
        """
        others = sorted(
            (p for p in utils.CACHE_DIR.glob("NVIDIA-Linux-x86_64-*.run") if p != keep),
            key=lambda p: p.stat().st_mtime, reverse=True,
        )
        for old in others[1:]:
            old.unlink(missing_ok=True)

    def _download_runfile(self) -> str:
        """Downloads the .run file to the cache; returns the file path."""
        import requests

        ver = self.opts.run_version
        url = nvidia_versions.download_url(ver)
        dest = utils.CACHE_DIR / f"NVIDIA-Linux-x86_64-{ver}.run"

        # File already downloaded earlier — use the copy if it passes the check
        if dest.exists() and dest.stat().st_size > 50_000_000:
            if self._verify_runfile(str(dest)):
                self._emit(
                    tr("Plik {n} już pobrany — używam kopii lokalnej")
                    .format(n=dest.name)
                )
                self.sig_download.emit(100)
                self._prune_runfile_cache(dest)
                return str(dest)
            self._emit(tr("Kopia lokalna uszkodzona — pobieram ponownie"))
            dest.unlink(missing_ok=True)

        self._emit(tr("Pobieranie:") + f" {url}")
        try:
            r = requests.get(
                url,
                stream=True,
                timeout=60,
                headers={"User-Agent": "Mozilla/5.0 (nvidia-installer-gui)"},
            )
            r.raise_for_status()
            total = int(r.headers.get("content-length", 0))
            done = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=256 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    if total:
                        self.sig_download.emit(int(done * 100 / total))
        except Exception:
            # We don't leave an incomplete file in the cache
            dest.unlink(missing_ok=True)
            raise
        if not (self._verify_runfile(str(dest)) and self._verify_sha256(dest, url)):
            dest.unlink(missing_ok=True)
            raise RuntimeError(
                tr("Pobrany plik .run nie przechodzi kontroli integralności"
                   " — spróbuj ponownie")
            )
        self._emit(
            tr("Pobrano:") + f" {dest} ({dest.stat().st_size // (1024*1024)} MB)"
        )
        self._prune_runfile_cache(dest)
        return str(dest)

    def _download_keyring(self) -> str:
        """Downloads the cuda-keyring package (NVIDIA repo); returns the file path."""
        import requests

        url = nvidia_versions.keyring_url(self.opts.distro)
        dest = utils.CACHE_DIR / url.rsplit("/", 1)[-1]
        # Always fetched afresh: the package carries NVIDIA's signing key, and
        # a copy cached once and reused forever would keep a rotated key
        # alive. The cached copy is only the fallback when the download fails
        # (the repository itself needs the network a moment later anyway).
        self._emit(tr("Pobieranie:") + f" {url}")
        try:
            r = requests.get(
                url,
                timeout=60,
                headers={"User-Agent": "Mozilla/5.0 (nvidia-installer-gui)"},
            )
            r.raise_for_status()
            if len(r.content) < 1000:
                raise RuntimeError(tr("Pobrany plik jest za mały"))
            dest.write_bytes(r.content)
        except Exception:
            if dest.exists() and dest.stat().st_size > 1000:
                self._emit(
                    tr("Plik {n} już pobrany — używam kopii lokalnej").format(n=dest.name)
                )
                return str(dest)
            dest.unlink(missing_ok=True)
            raise
        return str(dest)

    # ---- the thread's main work ------------------------------------------
    def run(self):  # noqa: D102 — QThread method
        log_lines: list[str] = []
        # The log also goes to disk line by line — see history.open_live_log
        log_name = history.new_log_name()
        live_log = history.open_live_log(log_name)

        def log(text: str) -> None:
            nonlocal live_log
            log_lines.append(text)
            if live_log is not None:
                try:
                    live_log.write(text + "\n")
                except OSError:
                    live_log = None  # disk full etc. — the in-memory copy stays
            self.sig_log.emit(text)

        self._log_line = log  # download helpers log through it (_emit)
        ok = False
        err_msg = ""
        script_path = ""  # sudo fallback only — removed in `finally`
        try:
            if not utils.is_linux():
                raise RuntimeError(tr("Instalacja działa tylko na Linuksie"))
            use_sudo = False
            if not utils.which("pkexec"):
                # Fallback path without polkit: sudo with the password from the GUI
                if utils.which("sudo") and self._sudo_password:
                    use_sudo = True
                else:
                    raise RuntimeError(
                        tr("Brak poleceń pkexec i sudo — zainstaluj pakiet pkexec"
                           " (polkit) lub sudo")
                    )

            # 1. The .run method requires downloading the installer first,
            #    and the NVIDIA repo on Debian — the cuda-keyring package
            runfile = keyring = ""
            if self.opts.method == "run":
                log(tr("Wersja sterownika:") + f" {self.opts.run_version}")
                runfile = self._download_runfile()
            elif self.opts.method == "repo" and self.opts.repo_source == "nvidia":
                keyring = self._download_keyring()

            # 2. Generate the installation script
            steps, script = build_plan(self.opts, runfile, keyring)
            log(tr("Liczba kroków:") + f" {len(steps)}")

            # 3. Run as root — a single password prompt.
            #    Normally pkexec (the polkit window): the script goes through a
            #    pipe straight to root (_ROOT_RUNNER), without a file in /tmp
            #    whose content another process could swap before execution.
            #    Fallback sudo -S: the pipe carries the password (-p "" disables
            #    the text prompt), so the script must go via a temporary file —
            #    a path tested on Debian without polkit, kept.
            if use_sudo:
                with tempfile.NamedTemporaryFile(
                    "w", suffix=".sh", prefix="nvidia-installer-",
                    delete=False, encoding="utf-8",
                ) as f:
                    f.write(script)
                    script_path = f.name
                os.chmod(script_path, 0o700)
                log(tr("Skrypt instalacyjny:") + f" {script_path}")
                cmd = ["sudo", "-S", "-k", "-p", "", "bash", script_path]
            else:
                log(tr("Skrypt instalacyjny przekazany potokiem (bez pliku w /tmp)"))
                cmd = ["pkexec", "bash", "-c", _ROOT_RUNNER]
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            if use_sudo:
                proc.stdin.write(self._sudo_password + "\n")
                proc.stdin.flush()
                proc.stdin.close()
            else:
                # The script fits in the pipe buffer — the write won't block
                # the thread even while the polkit authorization window awaits the password
                proc.stdin.write(script)
                proc.stdin.close()
            idx = 0
            success_marker = False
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line.startswith("@STEP@"):
                    idx += 1
                    label = line[len("@STEP@"):].strip()
                    self.sig_step.emit(idx, len(steps), label)
                    # Translate the marker for the log (the step indicator is
                    # translated separately in the GUI via tr_prefix)
                    line = "@STEP@ " + tr_prefix(label)
                elif line.startswith("@ERROR@"):
                    # Error text goes both to the log and the final dialog,
                    # translated to the interface language
                    err_msg = tr_prefix(line[len("@ERROR@"):].strip())
                    line = "@ERROR@ " + err_msg
                elif line.strip() == "@SUCCESS@":
                    success_marker = True
                elif line.strip() == "@MOK_PENDING@":
                    # the GUI shows the MokManager instructions at the end
                    self.mok_pending = True
                    line = tr("Klucz zgłoszony — potwierdź go przy najbliższym"
                              " uruchomieniu komputera (niebieski ekran MokManager).")
                elif line.strip() == "@NOUVEAU_RESTORED@":
                    self.nouveau_restored = True
                    line = tr("Sterownik NVIDIA nie jest zainstalowany — blokada"
                              " nouveau została zdjęta, system uruchomi się na"
                              " sterowniku nouveau.")
                log(line)
            code = proc.wait()
            ok = code == 0 and success_marker

            if not ok and not err_msg:
                if code in (126, 127):
                    err_msg = tr("Anulowano autoryzację administratora (pkexec)")
                else:
                    err_msg = tr("Skrypt zakończył się kodem") + f" {code}"
        except Exception as e:
            err_msg = str(e)
            log(tr("BŁĄD:") + f" {err_msg}")
        finally:
            # The sudo path leaves the root script in /tmp — delete it once
            # bash has finished with it (nothing else ever cleaned it up)
            if script_path:
                try:
                    os.unlink(script_path)
                except OSError:
                    pass

        # 4. Add an installation history entry with the full log
        wersja = (
            self.opts.run_version
            or self.opts.repo_package
            or ("NVK / Mesa" if self.opts.method == "nvk"
                else "repozytorium NVIDIA" if self.opts.repo_source == "nvidia"
                else "repozytorium")
        )
        if live_log is not None:
            try:
                live_log.close()
            except OSError:
                pass  # add_entry below rewrites the file with the full log anyway
        try:
            history.add_entry(
                metoda=self.opts.method,
                wersja=wersja,
                dystrybucja=self.opts.distro.name,
                status="sukces" if ok else "błąd",
                log_text="\n".join(log_lines),
                log_name=log_name,
            )
        except Exception:
            pass  # a history-write problem must not ruin the result

        self.sig_finished.emit(ok, err_msg)


class MokEnrollThread(QThread):
    """Runs mok_enroll_script as root (pkexec, sudo -S fallback) in the background."""

    sig_finished = Signal(bool, str, bool)  # success?, error message, key pending?

    def __init__(self, password_hash: str, sudo_password: str = "", parent=None,
                 akmods: bool = False, any_kernel: bool = False,
                 ubuntu: bool = False):
        super().__init__(parent)
        self._script = mok_enroll_script(password_hash, akmods, any_kernel, ubuntu)
        self._sudo_password = sudo_password

    def run(self):  # noqa: D102
        err_msg, pending, success = "", False, False
        script_path = ""
        try:
            if self._sudo_password:
                with tempfile.NamedTemporaryFile(
                    "w", suffix=".sh", prefix="nvidia-installer-",
                    delete=False, encoding="utf-8",
                ) as f:
                    f.write(self._script)
                    script_path = f.name
                os.chmod(script_path, 0o700)
                cmd = ["sudo", "-S", "-k", "-p", "", "bash", script_path]
                stdin = self._sudo_password + "\n"
            else:
                cmd = ["pkexec", "bash", "-c", _ROOT_RUNNER]
                stdin = self._script
            p = subprocess.run(cmd, input=stdin, capture_output=True, text=True)
            for line in p.stdout.splitlines():
                line = line.strip()
                if line.startswith("@ERROR@"):
                    err_msg = tr_prefix(line[len("@ERROR@"):].strip())
                elif line == "@MOK_PENDING@":
                    pending = True
                elif line == "@SUCCESS@":
                    success = True
            if not success and not err_msg:
                err_msg = (tr("Anulowano autoryzację administratora (pkexec)")
                           if p.returncode in (126, 127)
                           else tr("Skrypt zakończył się kodem") + f" {p.returncode}")
        except OSError as e:
            err_msg = str(e)
        finally:
            if script_path:
                try:
                    os.unlink(script_path)
                except OSError:
                    pass
        self.sig_finished.emit(success, err_msg, pending)
