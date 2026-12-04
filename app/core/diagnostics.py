# -*- coding: utf-8 -*-
"""System diagnostics for the NVIDIA driver.

Each check returns a CheckResult with a status:
  ok    — everything is fine
  uwaga — works, but something needs attention (e.g. Secure Boot)
  blad  — a problem preventing the driver from working correctly
  info  — neutral information
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime

from app.i18n import tr

from .distro import DistroInfo, detect_distro
from .gpu import (
    detect_gpus,
    detect_installed_driver,
    driver_bound,
    driver_description,
    is_turing_or_newer,
)
from .utils import (
    akmods_mok_state, dkms_mok_state, fedora_driver_mok_key, is_linux,
    module_signatures_enforced, read_file, run, secure_boot_state,
    ubuntu_mok_tools, which,
)


@dataclass
class CheckResult:
    """Result of a single diagnostic check."""

    kategoria: str  # check name, e.g. "Secure Boot"
    status: str     # "ok" | "uwaga" | "blad" | "info"
    opis: str       # details in the interface language (tr() when created)


def _check_gpu() -> CheckResult:
    gpus = detect_gpus()
    if gpus:
        nazwy = ", ".join(g.name for g in gpus)
        return CheckResult(
            tr("Karta graficzna NVIDIA"), "ok", tr("Wykryto:") + f" {nazwy}"
        )
    return CheckResult(
        tr("Karta graficzna NVIDIA"), "blad",
        tr("Nie wykryto karty NVIDIA (lspci) — sterownik nie ma czego obsługiwać"),
    )


def _check_driver() -> CheckResult:
    info = detect_installed_driver()
    if info["typ"]:
        return CheckResult(
            tr("Zainstalowany sterownik"), "ok", driver_description(info)
        )
    return CheckResult(
        tr("Zainstalowany sterownik"), "uwaga",
        tr("Brak aktywnego sterownika NVIDIA (ani proprietary, ani nouveau)"),
    )


def _check_module_loaded() -> CheckResult:
    modules = read_file("/proc/modules")
    # The driver must not only be loaded, but also claim the card —
    # a module without a bound device means a failed probe (card without
    # a driver, the desktop then runs on CPU software rendering)
    if re.search(r"^nvidia\s", modules, re.M):
        if driver_bound("nvidia"):
            return CheckResult(
                tr("Moduł jądra"), "ok", tr("Moduł nvidia obsługuje kartę")
            )
        return CheckResult(
            tr("Moduł jądra"), "blad",
            tr("Moduł nvidia jest załadowany, ale NIE przejął karty — sterownik nie"
               " działa, szczegóły w kontroli „Log jądra”"),
        )
    if re.search(r"^nouveau\s", modules, re.M):
        if driver_bound("nouveau"):
            return CheckResult(
                tr("Moduł jądra"), "ok", tr("Moduł nouveau obsługuje kartę (NVK)")
            )
        return CheckResult(
            tr("Moduł jądra"), "blad",
            tr("Moduł nouveau jest załadowany, ale NIE przejął karty — sterownik nie"
               " działa (na kartach RTX typowa przyczyna to brak firmware GSP),"
               " szczegóły w kontroli „Log jądra”"),
        )
    return CheckResult(
        tr("Moduł jądra"), "uwaga",
        tr("Żaden moduł graficzny NVIDIA nie jest załadowany — możliwy brak"
           " sterownika lub konieczny restart"),
    )


def _check_nvidia_smi() -> CheckResult:
    code, out, err = run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"])
    if code == 0:
        return CheckResult(
            "nvidia-smi", "ok", tr("Działa — GPU:") + f" {out.splitlines()[0]}"
        )
    if code == 127:
        return CheckResult(
            "nvidia-smi", "info",
            tr("Narzędzie nvidia-smi niezainstalowane (normalne przy NVK/nouveau)"),
        )
    return CheckResult(
        "nvidia-smi", "uwaga",
        tr("nvidia-smi zwraca błąd:") + f" {err or out or tr('brak komunikatu')}",
    )


def _check_version_match() -> CheckResult:
    """A mismatch between the kernel module and library versions happens after an update."""
    kernel_ver = read_file("/sys/module/nvidia/version").strip()
    if not kernel_ver:
        return CheckResult(
            tr("Zgodność wersji sterownika"), "info",
            tr("Moduł nvidia nieaktywny — pominięto"),
        )
    code, out, _ = run(
        ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"]
    )
    user_ver = out.splitlines()[0].strip() if code == 0 and out else ""
    if user_ver and user_ver != kernel_ver:
        return CheckResult(
            tr("Zgodność wersji sterownika"), "blad",
            tr("Moduł jądra ({k}) ≠ biblioteki ({u}) — wymagany restart lub"
               " ponowna instalacja").format(k=kernel_ver, u=user_ver),
        )
    return CheckResult(
        tr("Zgodność wersji sterownika"), "ok",
        tr("Moduł i biblioteki zgodne") + f" ({kernel_ver})",
    )


def _check_suse_mixed_install(distro: DistroInfo) -> CheckResult:
    """openSUSE: a .run installation and driver packages living side by side.

    The trap is specific to openSUSE: the driver packages carry modalias
    supplements, so `zypper dup` installs them by itself once the NVIDIA
    repository is enabled — even though a .run driver is already in place. The
    kmp is then built only for the newly installed kernel, while every library
    symlink keeps pointing at the .run version, so the module and userspace
    come from two different releases. The desktop dies on EGL initialization
    and the machine boots to a black screen (live Tumbleweed, 2026-09-14).

    _check_version_match() does not catch it: with mismatched libraries
    nvidia-smi usually fails to answer at all, and the check then has nothing
    to compare. Here the two installation sources are checked directly.
    """
    name = tr("Źródła sterownika")
    if distro.family != "suse":
        return CheckResult(name, "info", tr("Kontrola dotyczy tylko openSUSE"))
    has_run = os.path.exists("/usr/bin/nvidia-uninstall")
    code, out, _ = run(["rpm", "-qa", "--qf", "%{NAME}\n"])
    pkgs = [ln for ln in out.splitlines()
            if re.match(r"^nvidia-(video|gl|compute|open-driver|driver)", ln)] \
        if code == 0 else []
    if not (has_run and pkgs):
        return CheckResult(
            name, "ok",
            tr("Sterownik z jednego źródła") if (has_run or pkgs)
            else tr("Brak sterownika NVIDIA z repozytorium i z pliku .run"),
        )
    # both present — check whether the packages are at least held back
    locked, _o, _e = run(["zypper", "--non-interactive", "ll"])
    protected = locked == 0 and "nvidia" in _o
    return CheckResult(
        name, "blad",
        tr("Sterownik z pliku .run ORAZ pakiety z repozytorium ({n}) —"
           " moduł jądra i biblioteki mogą pochodzić z różnych wersji."
           " Zostaw jedno źródło: nvidia-uninstall (usuwa .run) albo"
           " zypper rm pakietów.").format(n=len(pkgs))
        + ("" if protected else " "
           + tr("Pakiety nie są zablokowane — kolejna aktualizacja systemu"
                " znów je zainstaluje.")),
    )


def _arch_driver_packages() -> list[str]:
    """Arch: installed packages that belong to the NVIDIA driver.

    The set the installer's removal step takes (installer._removal_commands):
    names from the driver release, plus kernel-module packages found by what
    they provide (NVIDIA-MODULE — e.g. CachyOS's linux-cachyos-nvidia-open,
    which no name pattern of ours catches). Unlike the removal step, this
    check leaves nvidia-prime and nvidia-container-* out: they are not the
    driver and sit next to a .run install without conflicting with it, so
    flagging them would be a false alarm.
    """
    code, out, _ = run(["pacman", "-Qq"])
    names = [
        n for n in out.splitlines()
        if re.match(r"^(nvidia|lib32-nvidia|opencl-nvidia|lib32-opencl-nvidia)", n)
        and not re.match(r"^nvidia-(prime|container)", n)
    ] if code == 0 else []
    # LC_ALL, not LANG: LC_ALL overrides LANG, and localized field labels
    # ("Nazwa", "Zapewnia") would match nothing
    code, out, _ = run(["env", "LC_ALL=C", "pacman", "-Qi"], timeout=60)
    name = ""
    for line in out.splitlines() if code == 0 else []:
        if line.startswith("Name "):
            name = line.partition(":")[2].strip()
        elif (line.startswith("Provides ") and "NVIDIA-MODULE" in line
              and name and name not in names):
            names.append(name)
    return names


def _check_arch_mixed_install() -> CheckResult:
    """Arch / CachyOS: a .run installation next to driver packages from pacman.

    Unlike openSUSE, pacman does not install the driver by itself — it pulls it
    in as a DEPENDENCY. CachyOS's precompiled modules (linux-cachyos-nvidia-open)
    depend on nvidia-utils=<exact version>; left beside a .run driver they wait
    for the next kernel update, when pacman upgrades them, pulls nvidia-utils
    back in, hits the files the .run installer put on disk and aborts the whole
    system update ("exists in filesystem"). Until 2026-09-29 the installer's
    removal step did not know these packages, so .run installations made
    before that may still carry them — this check finds them.

    The second, softer trap: packages that need a GPU driver from pacman
    (Steam: vulkan-driver, lib32-vulkan-driver) keep that dependency missing
    while the driver comes from .run; when such a package is upgraded, pacman
    asks for a provider and nvidia-utils is the first one offered. `pacman -Dk`
    reports the missing dependencies; its message is not translated.
    """
    name = tr("Źródła sterownika")
    has_run = os.path.exists("/usr/bin/nvidia-uninstall")
    pkgs = _arch_driver_packages()
    if has_run and pkgs:
        return CheckResult(
            name, "blad",
            tr("Sterownik z pliku .run ORAZ pakiety sterownika z pacmana ({p}) —"
               " najbliższa aktualizacja systemu może wciągnąć nvidia-utils"
               " i przerwać się konfliktem plików. Zainstaluj sterownik ponownie"
               " metodą .run w tym programie — przed instalacją usunie te"
               " pakiety.").format(p=", ".join(pkgs)),
        )
    if has_run:
        _, _, err = run(["pacman", "-Dk"], timeout=60)
        missing = sorted({
            (m.group(1), m.group(2)) for m in re.finditer(
                r"missing '((?:lib32-)?(?:vulkan|opengl|opencl)-driver"
                r"|(?:lib32-)?nvidia[^']*)' dependency for '([^']+)'", err)
        })
        if missing:
            return CheckResult(
                name, "uwaga",
                tr("Pakiety wymagają sterownika z pacmana ({z}) — gdy przy ich"
                   " aktualizacji pacman zapyta o dostawcę, nie wybieraj"
                   " nvidia-utils ani lib32-nvidia-utils: kolidują z plikami"
                   " sterownika .run.").format(
                    z=", ".join(f"{pkg}: {dep}" for dep, pkg in missing)),
            )
    if has_run or pkgs:
        return CheckResult(name, "ok", tr("Sterownik z jednego źródła"))
    return CheckResult(
        name, "ok", tr("Brak sterownika NVIDIA z repozytorium i z pliku .run")
    )


def _check_mixed_install(distro: DistroInfo) -> CheckResult:
    """Two driver sources at once — the check exists where it bites."""
    if distro.family == "suse":
        return _check_suse_mixed_install(distro)
    if distro.family == "arch":
        return _check_arch_mixed_install()
    return CheckResult(
        tr("Źródła sterownika"), "info",
        tr("Kontrola dotyczy tylko openSUSE i rodziny Arch"),
    )


def _check_secure_boot(distro: DistroInfo | None = None) -> CheckResult:
    sb = secure_boot_state()
    if sb:
        # DKMS key (Debian: /var/lib/dkms/mok.pub) — enrolled means the
        # modules DKMS signs will load (wiki.debian.org/SecureBoot). Fedora
        # with the repository driver: the akmods key, same messages.
        key = mok_enroll_key(distro)
        own_key = bool(key)
        state = akmods_mok_state() if key == "akmods" else dkms_mok_state()

        def nazwa(tekst: str) -> str:
            return tekst.replace("DKMS", "akmods") if key == "akmods" else tekst

        if sb == "enabled":
            # Ubuntu: modules prebuilt and signed by Canonical need no MOK
            code, signer, _ = run(["modinfo", "-F", "signer", "nvidia"])
            # No nvidia module for this kernel at all (NVK, or no driver yet):
            # nothing DKMS-built to be rejected — nouveau ships in the kernel,
            # signed with it. Reporting "unsigned DKMS modules" here was a
            # false alarm on NVK (Pop!_OS, Fedora 44, 2026-11-03/05).
            if code != 0:
                if os.path.isdir("/sys/module/nouveau"):
                    return CheckResult(
                        "Secure Boot", "ok",
                        tr("Secure Boot włączony, sterownik nouveau (NVK) — moduł"
                           " z jądra, podpisany razem z nim"))
                return CheckResult(
                    "Secure Boot", "info",
                    tr("Secure Boot włączony, sterownik NVIDIA nie jest zainstalowany"))
            if "canonical" in signer.lower():
                return CheckResult(
                    "Secure Boot", "ok",
                    tr("Secure Boot włączony, moduł nvidia podpisany przez Canonical"))
            # A loaded module under Secure Boot has passed the kernel's
            # signature check — whoever signed it (openSUSE kmp: "openSUSE
            # Secure Boot CA", key in shim). openSUSE's own signature counts
            # before the reboot too: no MOK enrollment is needed for it.
            signer = signer.strip()
            if signer and (os.path.isdir("/sys/module/nvidia")
                           or "suse" in signer.lower()):
                return CheckResult(
                    "Secure Boot", "ok",
                    tr("Secure Boot włączony, moduł nvidia podpisany ({s})")
                    .format(s=signer))
            if state == "enrolled":
                return CheckResult(
                    "Secure Boot", "ok",
                    nazwa(tr("Secure Boot włączony, klucz DKMS zgłoszony (MOK)")))
            if state == "pending":
                return CheckResult(
                    "Secure Boot", "uwaga",
                    nazwa(tr("Klucz DKMS czeka na potwierdzenie — uruchom komputer"
                             " ponownie i zatwierdź go na ekranie MokManager.")))
            # CachyOS / Arch: Secure Boot guards only the boot chain, the
            # kernel loads unsigned modules (lockdown none, sig_enforce=N)
            if not module_signatures_enforced():
                return CheckResult(
                    "Secure Boot", "ok",
                    tr("Secure Boot włączony, ale jądro nie wymaga podpisanych"
                       " modułów — sterownik nvidia ładuje się bez klucza"))
            return CheckResult(
                "Secure Boot", "uwaga",
                nazwa(tr("Secure Boot WŁĄCZONY — niepodpisane moduły DKMS nie załadują"
                         " się. Wyłącz Secure Boot w UEFI albo podpisz moduł (MOK).")),
            )
        # Secure Boot off: the moment the Debian wiki enrolls the key —
        # switching it on first leaves the driver rejected (black screen)
        if own_key and state == "not_enrolled":
            return CheckResult(
                "Secure Boot", "info",
                nazwa(tr("Secure Boot wyłączony. Klucz DKMS nie jest zgłoszony —"
                         " zanim włączysz Secure Boot, zgłoś go przyciskiem"
                         " „Zgłoś klucz DKMS…”, inaczej sterownik się nie załaduje.")))
        if own_key and state == "pending":
            return CheckResult(
                "Secure Boot", "info",
                nazwa(tr("Secure Boot wyłączony. Klucz DKMS czeka na potwierdzenie"
                         " na ekranie MokManager przy najbliższym restarcie.")))
        if own_key and state == "enrolled":
            # An enrolled key covers nothing when the module itself carries
            # no signature — a .run driver installed with Secure Boot off and
            # no key at hand (audit 11.11.2026). Saying "you can turn Secure
            # Boot on" there led straight to a black screen.
            code, signer, _ = run(["modinfo", "-F", "signer", "nvidia"])
            if code == 0 and not signer.strip():
                return CheckResult(
                    "Secure Boot", "uwaga",
                    nazwa(tr("Secure Boot wyłączony, klucz DKMS zgłoszony, ale moduł"
                             " nvidia nie jest podpisany — zanim włączysz Secure"
                             " Boot, zainstaluj sterownik ponownie.")))
            return CheckResult(
                "Secure Boot", "ok",
                nazwa(tr("Secure Boot wyłączony, klucz DKMS zgłoszony — można"
                         " włączyć Secure Boot w UEFI")))
        return CheckResult("Secure Boot", "ok", tr("Secure Boot wyłączony"))
    if not os.path.isdir("/sys/firmware/efi"):
        return CheckResult(
            "Secure Boot", "ok", tr("System uruchomiony w trybie BIOS/CSM")
        )
    return CheckResult(
        "Secure Boot", "info", tr("Nie można ustalić stanu (brak narzędzia mokutil)")
    )


def _check_kernel_headers() -> CheckResult:
    """DKMS requires headers exactly for the running kernel."""
    _, uname, _ = run(["uname", "-r"])
    build_dir = f"/lib/modules/{uname}/build"
    if uname and os.path.isdir(build_dir):
        return CheckResult(
            tr("Nagłówki jądra"), "ok", tr("Zainstalowane dla jądra") + f" {uname}"
        )
    # Module prebuilt and signed by the distribution (openSUSE "-signed"
    # kmp, Canonical linux-modules-nvidia) — nothing is compiled, so missing
    # headers are not a problem. Not the closed kmp from NVIDIA's openSUSE
    # repo: it builds the module at install time (openSUSE wiki
    # SDB:NVIDIA_drivers) and needs kernel-devel, like DKMS/akmods.
    _, path, _ = run(["modinfo", "-n", "nvidia"])
    _, signer, _ = run(["modinfo", "-F", "signer", "nvidia"])
    path, signer = path.strip(), signer.strip().lower()
    if (path.startswith("/") and "/dkms/" not in path
            and ("suse" in signer or "canonical" in signer)
            and not which("dkms") and not which("akmods")):
        return CheckResult(
            tr("Nagłówki jądra"), "info",
            tr("Niepotrzebne — moduł nvidia z gotowego pakietu, bez DKMS"),
        )
    return CheckResult(
        tr("Nagłówki jądra"), "uwaga",
        tr("Brak nagłówków dla jądra {k} — program doinstaluje je podczas"
           " instalacji sterownika").format(k=uname or "?"),
    )


def _check_nouveau_blacklist() -> CheckResult:
    # Any modprobe.d file counts, not only ours: openSUSE's nvidia package
    # ships /usr/lib/modprobe.d/50-nvidia.conf with "blacklist nouveau".
    # /run last: dracut generates it from rd.driver.blacklist, so the real
    # source (a package file or our own) is the more useful thing to show
    for d in ("/etc/modprobe.d", "/usr/lib/modprobe.d", "/lib/modprobe.d",
              "/run/modprobe.d"):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for name in names:
            if not name.endswith(".conf"):
                continue
            path = f"{d}/{name}"
            if re.search(r"^\s*blacklist\s+nouveau\b", read_file(path), re.M):
                return CheckResult(
                    tr("Blokada nouveau"), "ok",
                    tr("Aktywna (plik {p})").format(p=path),
                )
    # ...and the kernel command line (openSUSE adds rd.driver.blacklist
    # to /etc/kernel/cmdline with systemd-boot)
    m = re.search(r"\b((?:rd\.driver|modprobe)\.blacklist=\S*nouveau\S*)",
                  read_file("/proc/cmdline"))
    if m:
        return CheckResult(
            tr("Blokada nouveau"), "ok",
            tr("Aktywna (linia poleceń jądra: {p})").format(p=m.group(1)),
        )
    return CheckResult(
        tr("Blokada nouveau"), "info",
        tr("Brak blokady nouveau (wymagana tylko dla sterownika proprietary)"),
    )


def _check_gsp_firmware() -> CheckResult:
    """Nouveau/NVK on RTX cards (Turing+) requires GSP firmware from NVIDIA.

    The firmware is provided by a distribution package (linux-firmware /
    firmware-nvidia-graphics / nvidia-gpu-firmware / kernel-firmware-nvidia). Without it the nouveau probe
    fails and the card is left without a driver.
    """
    gpus = detect_gpus()
    if not gpus or not any(is_turing_or_newer(g.name, g.pci_id) for g in gpus):
        return CheckResult(
            "Firmware GSP", "info", tr("Karta nie wymaga firmware GSP — pominięto")
        )
    if re.search(r"^nvidia\s", read_file("/proc/modules"), re.M):
        return CheckResult(
            "Firmware GSP", "info",
            tr("Aktywny sterownik NVIDIA — firmware z linux-firmware nieużywany"),
        )
    import glob
    # nouveau's layout only: a chip directory with a gsp SUBDIRECTORY
    # (nvidia/gb202/gsp/). The closed driver's firmware (nvidia/<version>/
    # gsp_*.bin) matched the old "*/gsp*" pattern and gave a false OK.
    if any(os.path.isdir(p) for p in glob.glob("/lib/firmware/nvidia/*/gsp")
           + glob.glob("/usr/lib/firmware/nvidia/*/gsp")):
        return CheckResult(
            "Firmware GSP", "ok",
            tr("Pliki firmware GSP obecne w /lib/firmware/nvidia"),
        )
    return CheckResult(
        "Firmware GSP", "blad",
        tr("Brak firmware GSP w /lib/firmware/nvidia — nouveau/NVK nie wystartuje"
           " na tej karcie. Zainstaluj pakiet linux-firmware (program zrobi to"
           " przy instalacji NVK)."),
    )


# Variables forcing the NVIDIA driver in graphics libraries (GL/EGL/VA)
_GL_ENV_KEYS = (
    "GBM_BACKEND",
    "__GLX_VENDOR_LIBRARY_NAME",
    "__EGL_VENDOR_LIBRARY_FILENAMES",
    "__EGL_VENDOR_LIBRARY_FILELIST",
    "LIBVA_DRIVER_NAME",
    "VDPAU_DRIVER",
)


def _check_gl_env() -> CheckResult:
    """Detects the NVIDIA driver being forced through environment variables.

    Such entries (e.g. in /etc/environment) are left behind by other tools.
    When the NVIDIA driver is not present on the system, the forcing breaks
    EGL initialization and the desktop falls back to software rendering (CPU)
    — symptom: a stuttering cursor and animations despite working nouveau/NVK.
    """
    import glob
    paths = ["/etc/environment"] + sorted(glob.glob("/etc/environment.d/*.conf"))
    found: list[str] = []
    for path in paths:
        for line in read_file(path).splitlines():
            s = line.strip()
            if s.startswith(tuple(k + "=" for k in _GL_ENV_KEYS)) and "nvidia" in s.lower():
                found.append(f"{path}: {s}")
    if not found:
        return CheckResult(
            tr("Zmienne środowiskowe GL"), "ok",
            tr("Brak wymuszeń sterownika NVIDIA w /etc/environment*"),
        )
    if os.path.exists("/usr/share/glvnd/egl_vendor.d/10_nvidia.json"):
        return CheckResult(
            tr("Zmienne środowiskowe GL"), "uwaga",
            tr("Wpisy wymuszające sterownik NVIDIA ({n}) — teraz działają, ale po"
               " przejściu na NVK zepsują pulpit. Przykład:").format(n=len(found))
            + " " + found[0],
        )
    return CheckResult(
        tr("Zmienne środowiskowe GL"), "blad",
        tr("Zmienne wymuszają sterownik NVIDIA, którego nie ma w systemie —"
           " pulpit działa na renderowaniu programowym (CPU). Usuń wpisy:")
        + " " + "; ".join(found[:3]),
    )


def _check_glvnd() -> CheckResult:
    """Checks the NVIDIA driver's glvnd EGL file (10_nvidia.json).

    Without it the EGL library cannot find the NVIDIA driver and the desktop
    falls back to software rendering (CPU), even though nvidia-smi works.
    The file can disappear when nvidia-uninstall from a .run installation
    runs while packages are being installed from the repository.
    """
    if not re.search(r"^nvidia\s", read_file("/proc/modules"), re.M):
        return CheckResult(
            tr("Plik glvnd (EGL)"), "info",
            tr("Sterownik NVIDIA nieaktywny — pominięto"),
        )
    if os.path.exists("/usr/share/glvnd/egl_vendor.d/10_nvidia.json"):
        return CheckResult(
            tr("Plik glvnd (EGL)"), "ok",
            tr("10_nvidia.json obecny — EGL znajdzie sterownik"),
        )
    return CheckResult(
        tr("Plik glvnd (EGL)"), "blad",
        tr("Brak /usr/share/glvnd/egl_vendor.d/10_nvidia.json — pulpit działa na"
           " renderowaniu CPU. Napraw przeinstalowując pakiety sterownika"
           " (np. apt install --reinstall wszystkich pakietów nvidia)."),
    )


# Where each family keeps 32-bit libraries. /usr/lib is 64-bit on Debian and
# Arch, 32-bit on Fedora and openSUSE (their 64-bit half is in /usr/lib64), so
# the directory has to follow the family — a blind search would find the
# 64-bit library on Arch and call the 32-bit half present.
_LIB32_DIRS = {
    "debian": ["/usr/lib/i386-linux-gnu"],
    "arch": ["/usr/lib32"],
    "fedora": ["/usr/lib"],
    "suse": ["/usr/lib"],
}
_LIB32_DIRS_UNKNOWN = ["/usr/lib/i386-linux-gnu", "/usr/lib32"]
_NVIDIA_MODULE_VERSION = "/sys/module/nvidia/version"


def _lib32_hint(distro: DistroInfo | None) -> str:
    # short: the Details column of Diagnostics does not wrap
    fam = distro.family if distro else ""
    return {
        "debian": tr("Napraw: ponowna instalacja .run albo pakiet :i386 sterownika."),
        "arch": tr("Napraw: lib32-nvidia-utils (multilib)."),
        "fedora": tr("Napraw: xorg-x11-drv-nvidia-libs.i686."),
        "suse": tr("Napraw: nvidia-gl-G0X-32bit."),
    }.get(fam, "")


def _check_lib32(distro: DistroInfo | None = None) -> CheckResult:
    """The 32-bit half of the NVIDIA driver (32-bit games, Steam, Wine).

    Informational: without it the desktop works, only 32-bit programs fall
    back to software rendering. Missing on every Debian .run install before
    11.11.2026 (nvidia-installer skips its compat32 libraries when the
    directory does not exist) — nothing showed it outside the install log.
    A version different from the running module means 32-bit leftovers of an
    older driver.
    """
    nazwa = tr("Biblioteki 32-bit")
    if not re.search(r"^nvidia\s", read_file("/proc/modules"), re.M):
        return CheckResult(nazwa, "info", tr("Sterownik NVIDIA nieaktywny — pominięto"))
    dirs = _LIB32_DIRS.get(distro.family if distro else "", _LIB32_DIRS_UNKNOWN)
    lib = next((os.path.join(d, "libGLX_nvidia.so.0") for d in dirs
                if os.path.exists(os.path.join(d, "libGLX_nvidia.so.0"))), "")
    if not lib:
        hint = _lib32_hint(distro)
        return CheckResult(
            nazwa, "info",
            tr("Brak — gry 32-bit (Steam, Wine) nie użyją karty NVIDIA.")
            + (" " + hint if hint else ""))
    m = re.search(r"\.so\.(\d+(?:\.\d+)+)$", os.path.realpath(lib))
    ver32 = m.group(1) if m else ""
    ver = read_file(_NVIDIA_MODULE_VERSION).strip()
    if ver32 and ver and ver32 != ver:
        return CheckResult(
            nazwa, "uwaga",
            tr("Wersja {v32}, a działa sterownik {v} — pozostałość po poprzednim."
               " Zainstaluj ponownie sterownik.").format(v32=ver32, v=ver))
    return CheckResult(
        nazwa, "ok",
        tr("Zainstalowane (gry 32-bit, Steam)")
        + (f" — {ver32}" if ver32 else ""))


def _check_modeset() -> CheckResult:
    val = read_file("/sys/module/nvidia_drm/parameters/modeset").strip()
    if val == "Y":
        return CheckResult(
            "KMS (modeset)", "ok", tr("nvidia_drm modeset=1 — Wayland OK")
        )
    if val == "N":
        return CheckResult(
            "KMS (modeset)", "uwaga",
            tr("nvidia_drm modeset wyłączony — Wayland może nie działać poprawnie"),
        )
    # Parameter not read: module inactive or the /sys file readable only by
    # root (as on newer drivers) — distinguish these cases
    if not re.search(r"^nvidia_drm\s", read_file("/proc/modules"), re.M):
        return CheckResult(
            "KMS (modeset)", "info", tr("Moduł nvidia_drm nieaktywny — pominięto")
        )
    import glob
    conf_files = glob.glob("/etc/modprobe.d/*.conf") + glob.glob(
        "/usr/lib/modprobe.d/*.conf"
    )
    conf_has_modeset = any(
        re.search(r"^\s*options\s+nvidia[-_]drm\s+.*modeset=1", read_file(p), re.M)
        for p in conf_files
    )
    if conf_has_modeset or re.search(
        r"nvidia[-_]drm\.modeset=1", read_file("/proc/cmdline")
    ):
        return CheckResult(
            "KMS (modeset)", "ok",
            tr("Moduł nvidia_drm działa, modeset=1 ustawiony w konfiguracji"
               " (parametr w /sys wymaga roota)"),
        )
    return CheckResult(
        "KMS (modeset)", "info",
        tr("Moduł nvidia_drm działa; stan modeset nieznany — odczyt parametru"
           " wymaga uprawnień administratora"),
    )


def _check_session() -> CheckResult:
    session = os.environ.get("XDG_SESSION_TYPE", "")
    if session:
        return CheckResult(
            tr("Typ sesji"), "info", tr("Sesja graficzna:") + f" {session}"
        )
    return CheckResult(tr("Typ sesji"), "info", tr("Nie wykryto typu sesji graficznej"))


def _check_dkms() -> CheckResult:
    if not which("dkms"):
        return CheckResult("DKMS", "info", tr("DKMS niezainstalowany"))
    code, out, _ = run(["dkms", "status"], timeout=20)
    if code != 0:
        return CheckResult("DKMS", "uwaga", tr("dkms status zwraca błąd"))
    nvidia_lines = [l for l in out.splitlines() if "nvidia" in l.lower()]
    if not nvidia_lines:
        return CheckResult("DKMS", "info", tr("Brak modułów NVIDIA w DKMS"))
    bad = [l for l in nvidia_lines if "installed" not in l]
    if bad:
        return CheckResult(
            "DKMS", "blad",
            tr("Moduł NVIDIA nie jest zbudowany:") + " " + "; ".join(bad),
        )
    return CheckResult("DKMS", "ok", "; ".join(nvidia_lines))


# The open kernel modules print their start-up banner ("NVRM: loading NVIDIA
# UNIX Open Kernel Module ...") at err level, so it lands in every
# `journalctl -p err` — a greeting, not an error. testy/weryfikacja.sh drops
# the same line (CachyOS, Pop!_OS, 2026-07/11).
_KERNEL_LOG_NOISE = re.compile(r"NVRM: loading NVIDIA UNIX")


def _driver_log_errors(lines: list[str]) -> list[str]:
    """Kernel log lines about the GPU driver, minus the known start-up banner."""
    return [
        l for l in lines
        if re.search(r"nvrm|nvidia|nouveau", l, re.I)
        and not _KERNEL_LOG_NOISE.search(l)
    ]


def _check_kernel_log() -> CheckResult:
    """Searches for NVRM/nouveau errors in the current boot's kernel log."""
    # The "-o cat" format returns just the message, without date and hostname —
    # otherwise a hostname containing "nvidia" would match every log line
    code, out, _ = run(
        ["journalctl", "-k", "-b", "--no-pager", "-p", "err", "-n", "200",
         "-o", "cat"],
        timeout=20,
    )
    if code != 0:
        return CheckResult(
            tr("Log jądra"), "info", tr("Brak dostępu do journalctl — pominięto")
        )
    errors = _driver_log_errors(out.splitlines())
    if errors:
        return CheckResult(
            tr("Log jądra"), "uwaga",
            tr("Błędy sterownika w logu ({n}), ostatni:").format(n=len(errors))
            + f" {errors[-1][:200]}",
        )
    return CheckResult(
        tr("Log jądra"), "ok", tr("Brak błędów sterownika w bieżącym rozruchu")
    )


def run_diagnostics() -> list[CheckResult]:
    """Runs all checks and returns the list of results."""
    if not is_linux():
        return [
            CheckResult(
                "System", "blad",
                tr("Program uruchomiony poza Linuksem — diagnostyka niedostępna"
                   " (tryb podglądu GUI)"),
            )
        ]
    distro = detect_distro()
    results = [
        CheckResult(
            tr("Dystrybucja"),
            "ok" if distro.supported else "uwaga",
            f"{distro.name}"
            + ("" if distro.supported
               else tr(" — dystrybucja nieobsługiwana przez program")),
        ),
        _check_gpu(),
        _check_driver(),
        _check_module_loaded(),
        _check_nvidia_smi(),
        _check_version_match(),
        _check_mixed_install(distro),
        _check_secure_boot(distro),
        _check_kernel_headers(),
        _check_nouveau_blacklist(),
        _check_gsp_firmware(),
        _check_gl_env(),
        _check_glvnd(),
        _check_lib32(distro),
        _check_modeset(),
        _check_dkms(),
        _check_kernel_log(),
        _check_session(),
    ]
    return results


def build_report(results: list[CheckResult], distro: DistroInfo | None = None) -> str:
    """Builds a text diagnostic report to be saved to a file."""
    _, uname, _ = run(["uname", "-a"])
    lines = [
        "=" * 70,
        tr("RAPORT DIAGNOSTYCZNY — NVIDIA Driver Installer"),
        f"{tr('Data:')} {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"{tr('System:')} {uname or tr('nieznany')}",
        "=" * 70,
        "",
    ]
    ikony = {"ok": "[ OK  ]", "uwaga": tr("[UWAGA]"), "blad": tr("[BŁĄD ]"),
             "info": "[INFO ]"}
    for r in results:
        lines.append(f"{ikony.get(r.status, '[ ?  ]')} {r.kategoria}: {r.opis}")
    lines.append("")
    problemy = [r for r in results if r.status == "blad"]
    uwagi = [r for r in results if r.status == "uwaga"]
    lines.append(f"{tr('Podsumowanie:')} {len(problemy)} {tr('błędów')},"
                 f" {len(uwagi)} {tr('ostrzeżeń')}")
    return "\n".join(lines) + "\n"


def mok_enroll_key(distro: DistroInfo | None) -> str:
    """Key the program can enroll on this system: "dkms", "akmods" or ""."""
    if not distro:
        return ""
    if distro.family == "debian" and not distro.ubuntu_based:
        return "dkms"
    if distro.family == "debian" and distro.ubuntu_based:
        # Ubuntu family: only the .run driver is signed with a key of the
        # machine (Ubuntu's MOK from shim-signed, the certificate
        # dkms_mok_state already looks at); the repository driver uses
        # Canonical's modules and needs no key. Without the tools (Pop!_OS
        # has no mokutil) there is nothing to offer.
        if os.path.isfile("/usr/bin/nvidia-uninstall") and ubuntu_mok_tools():
            return "dkms"
        return ""
    if distro.family == "fedora" and distro.id == "fedora":
        return fedora_driver_mok_key()
    return ""


def mok_enroll_offered(distro: DistroInfo) -> bool:
    """Diagnostics offers "Zgłoś klucz…": plain Debian, Fedora or a .run driver
    on the Ubuntu family — when the key is not enrolled."""
    key = mok_enroll_key(distro)
    if not key:
        return False
    state = akmods_mok_state() if key == "akmods" else dkms_mok_state()
    return state == "not_enrolled"
