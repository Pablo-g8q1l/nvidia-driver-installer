# -*- coding: utf-8 -*-
"""Linux distribution detection based on /etc/os-release.

The program groups distributions into three families, because within a family
the driver installation works the same way:
  - arch   → Arch Linux, CachyOS, EndeavourOS          (pacman, mkinitcpio/dracut)
  - fedora → Fedora 44, Nobara 43                      (dnf, dracut)
             (RHEL and its rebuilds are deliberately NOT in this family)
  - debian → Debian, Kubuntu 26.04 LTS, Mint 22.3      (apt, update-initramfs)
  - suse   → openSUSE Tumbleweed, Leap                 (zypper, dracut)
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from .utils import is_linux, read_file, run

# initramfs rebuild command specific to each family.
# The arch family has no single generator: plain Arch and CachyOS use
# mkinitcpio, EndeavourOS — dracut (without mkinitcpio on disk; the
# EndeavourOS 2026-07-05 case: "mkinitcpio: command not found").
# The choice is conditioned on the tool's presence, not the distribution name;
# dracut-rebuild (eos-dracut) takes precedence over bare dracut, because it
# knows the EOS image layout (/boot/initramfs-linux.img).
INITRAMFS_CMD = {
    "arch": (
        "if command -v mkinitcpio >/dev/null 2>&1; then mkinitcpio -P; "
        "elif command -v dracut-rebuild >/dev/null 2>&1; then dracut-rebuild; "
        "else dracut -f --regenerate-all; fi"
    ),
    "fedora": "dracut -f --regenerate-all",
    "debian": "update-initramfs -u -k all",
    # openSUSE with systemd-boot keeps /boot and the ESP apart: dracut writes
    # the image to /boot, and only sdbootutil copies it into the ESP the
    # firmware actually boots from. Without that copy the rebuilt initramfs
    # never reaches the boot at all — the machine keeps starting from a stale
    # image. That is not cosmetic: an image with a forced nouveau meeting the
    # freshly installed NVIDIA driver ends in "NVRM: GPU is already bound to
    # nouveau" and a black screen with a cursor (openSUSE Tumbleweed + RTX
    # 5070 Ti, 2026-09-18). "mkinitrd" regenerates the initrds and creates the
    # boot entries in one go. Conditioned on the tool being present AND
    # systemd-boot actually being installed, so openSUSE with GRUB (no ESP
    # entries) still takes the plain dracut path; dracut also stays as the
    # fallback if sdbootutil fails.
    "suse": (
        "if command -v sdbootutil >/dev/null 2>&1 && [ -d /boot/efi/loader/entries ]; "
        "then sdbootutil mkinitrd || dracut -f --regenerate-all; "
        "else dracut -f --regenerate-all; fi"
    ),
}


@dataclass
class DistroInfo:
    """Information about the detected distribution."""

    id: str = ""              # e.g. "arch", "fedora", "linuxmint"
    name: str = "?"           # full name, e.g. "Linux Mint 22.3"
    version: str = ""         # version number from VERSION_ID
    family: str = ""          # family: "arch" | "fedora" | "debian" | ""
    ubuntu_based: bool = False  # Kubuntu/Mint — different packages than plain Debian
    supported: bool = False   # whether the family is supported by the program

    @property
    def initramfs_cmd(self) -> str:
        """initramfs update command for this distribution."""
        return INITRAMFS_CMD.get(self.family, "")


def _parse_os_release(text: str) -> dict:
    """Parses the key=value format of the os-release file (quotes stripped)."""
    data: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            key, _, val = line.partition("=")
            data[key.strip()] = val.strip().strip('"').strip("'")
    return data


def _has_fedora_macro() -> bool:
    """Whether rpm expands %fedora to a release number (Fedora and derivatives)."""
    code, out, _ = run(["rpm", "-E", "%fedora"])
    return code == 0 and out.strip().isdigit()


def detect_distro() -> DistroInfo:
    """Detects the distribution. On other systems returns preview mode."""
    if not is_linux():
        # Preview mode — the GUI works, but system functions are disabled
        return DistroInfo(name=f"{os.name} (tryb podglądu — to nie Linux)")

    osr = _parse_os_release(read_file("/etc/os-release"))
    distro_id = osr.get("ID", "").lower()
    # ID + ID_LIKE together allow recognizing derivatives (CachyOS → arch etc.)
    ids = {distro_id} | set(osr.get("ID_LIKE", "").lower().split())

    if "arch" in ids:
        family = "arch"
    elif ids & {"fedora", "rhel", "centos"}:
        # RHEL, Rocky, Alma, CentOS Stream share the rpm world (Rocky/Alma
        # even declare ID_LIKE="rhel centos fedora"), but the Fedora path does
        # not fit them: `rpm -E %fedora` stays unexpanded there, so the
        # RPMFusion URL is broken and the installation fails later. Decided by
        # the actual system state, not by name (CLAUDE.md rule 1): a Fedora
        # derivative (Nobara) has the %fedora macro, an enterprise rebuild does
        # not — it becomes unsupported (installation blocked) instead of
        # running a half-working path. Plain Fedora skips the check.
        family = "fedora" if distro_id == "fedora" or _has_fedora_macro() else ""
    elif ids & {"debian", "ubuntu"}:
        family = "debian"
    elif ids & {"suse", "opensuse", "opensuse-tumbleweed", "opensuse-leap"}:
        # Tumbleweed: ID=opensuse-tumbleweed, ID_LIKE="opensuse suse";
        # Leap: ID=opensuse-leap, ID_LIKE="suse opensuse" — the bare ids cover
        # derivatives that only set ID_LIKE to the parent's full ID
        family = "suse"
    else:
        family = ""

    return DistroInfo(
        id=distro_id,
        name=osr.get("PRETTY_NAME") or osr.get("NAME", "Nieznana dystrybucja"),
        version=osr.get("VERSION_ID", ""),
        family=family,
        # LMDE (Linux Mint Debian Edition) also has ID=linuxmint, but
        # ID_LIKE=debian — keying on the name alone sent it down the Ubuntu
        # path and to nvidia-driver-XXX packages that Debian does not have.
        # Mint's Ubuntu editions declare ID_LIKE="ubuntu debian" AND carry
        # UBUNTU_CODENAME, so they are still recognized (Mint 22 checked);
        # LMDE ships DEBIAN_CODENAME instead and now takes the Debian path.
        ubuntu_based="ubuntu" in ids or bool(osr.get("UBUNTU_CODENAME")),
        supported=family in INITRAMFS_CMD,
    )
