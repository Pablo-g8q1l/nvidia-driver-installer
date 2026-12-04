# -*- coding: utf-8 -*-
"""Shared utilities: safe command execution and program data paths.

All system command calls go through run() — the function never raises an
exception, so the program also works where the commands do not exist
(e.g. GUI preview on Windows).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# Program directories (configuration, data, logs, downloaded .run files)
CONFIG_DIR = Path.home() / ".config" / "nvidia-installer-gui"
DATA_DIR = Path.home() / ".local" / "share" / "nvidia-installer-gui"
LOG_DIR = DATA_DIR / "logs"
CACHE_DIR = Path.home() / ".cache" / "nvidia-installer-gui"


def ensure_dirs() -> None:
    """Creates the program directories if they do not exist."""
    for d in (CONFIG_DIR, DATA_DIR, LOG_DIR, CACHE_DIR):
        d.mkdir(parents=True, exist_ok=True)


def is_linux() -> bool:
    """Whether the program runs on Linux (system functions available)."""
    return sys.platform.startswith("linux")


_SBIN_DIRS = ("/usr/local/sbin", "/usr/sbin", "/sbin")


def _tool_path() -> str:
    """PATH for system tools — the user's PATH plus the sbin directories.

    Debian does not put /sbin and /usr/sbin in a regular user's PATH, so
    modinfo and dkms "did not exist" there: the open module was described
    as "proprietary" and Diagnostics skipped DKMS (Debian 13, 2026-10-29).
    Missing directories are appended at the end, so the user's own order
    wins; where sbin is already in PATH (Arch, Fedora, Ubuntu) nothing changes.
    """
    path = os.environ.get("PATH", os.defpath)
    if not is_linux():
        return path
    parts = path.split(os.pathsep)
    extra = [d for d in _SBIN_DIRS if d not in parts and os.path.isdir(d)]
    return os.pathsep.join(parts + extra)


def which(cmd: str) -> str | None:
    """Returns the command path or None if it is not installed."""
    return shutil.which(cmd, path=_tool_path())


def system_env() -> dict[str, str]:
    """Environment for launching system tools from the program.

    The release binary (PyInstaller via pyforge) points LD_LIBRARY_PATH at its
    bundled libraries so the APP loads them — but child system tools must load
    the SYSTEM libraries, or they fail to start (the 2026-07-10 case: "restart
    now" after installation from the binary silently did nothing, because
    systemctl crashed on the bundled libs; setuid pkexec/sudo ignore the
    variable, which is why the installation itself worked). PyInstaller keeps
    the original value in LD_LIBRARY_PATH_ORIG — restore it; in a frozen build
    without the original the variable is dropped. Running from source returns
    the environment unchanged.
    """
    env = dict(os.environ)
    env["PATH"] = _tool_path()
    orig = env.get("LD_LIBRARY_PATH_ORIG")
    if orig is not None:
        env["LD_LIBRARY_PATH"] = orig
    elif getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    return env


def restart_command() -> tuple[str, list[str], dict[str, str]]:
    """(executable, argv, env) that start this program again in place.

    Used by os.execve after the language change, so the AppImage runtime
    keeps its mount (same PID). A frozen build (PyInstaller via pyforge) is
    its own executable; from source the interpreter gets the script again.
    PYINSTALLER_RESET_ENVIRONMENT makes the bootloader start as a fresh
    instance instead of treating the inherited _PYI_* variables as its own,
    and LD_LIBRARY_PATH goes back to the original so the bundled path is not
    stacked twice.
    """
    env = dict(os.environ)
    orig = env.get("LD_LIBRARY_PATH_ORIG")
    if orig is not None:
        env["LD_LIBRARY_PATH"] = orig
    elif getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        return sys.executable, [sys.executable, *sys.argv[1:]], env
    return sys.executable, [sys.executable, *sys.argv], env


def run(cmd: list[str], timeout: int = 30) -> tuple[int, str, str]:
    """Runs a command and returns (code, stdout, stderr).

    Never raises an exception — errors are converted into a non-zero exit
    code, so the caller can always safely check the result.
    """
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env=system_env())
        return p.returncode, p.stdout.strip(), p.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"Nie znaleziono polecenia: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"Przekroczono limit czasu: {' '.join(cmd)}"
    except Exception as e:  # pragma: no cover — last line of defense
        return 1, "", str(e)


def read_file(path: str) -> str:
    """Reads a text file; returns an empty string if the file does not exist."""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


# UEFI global variable SecureBoot: 4 attribute bytes, then 1 = on, 0 = off.
# World-readable, no root needed.
_SECURE_BOOT_VAR = "/sys/firmware/efi/efivars/SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"


def secure_boot_state() -> str:
    """"enabled" / "disabled", or "" when it cannot be told (BIOS/CSM boot).

    `mokutil --sb-state` first; without mokutil the UEFI variable itself.
    Pop!_OS 24.04 does not install mokutil, yet its kernel rejects unsigned
    modules under Secure Boot (sig_enforce=Y) — reading "unknown" as "off"
    let the installer put in an unsigned driver there (2026-11-03).
    """
    if not is_linux():
        return ""
    if which("mokutil"):
        code, out, _ = run(["mokutil", "--sb-state"])
        if code == 0:
            return "enabled" if "secureboot enabled" in out.lower() else "disabled"
    try:
        data = Path(_SECURE_BOOT_VAR).read_bytes()
    except OSError:
        return ""
    if len(data) < 5:
        return ""
    return "enabled" if data[4] == 1 else "disabled"


def secure_boot_enabled() -> bool:
    """Whether the firmware runs with Secure Boot on (see secure_boot_state).

    False also when it cannot be told (BIOS/CSM boot).
    """
    return secure_boot_state() == "enabled"


# Whether the running kernel rejects unsigned modules. Both files are
# world-readable. sig_enforce exists when the kernel has module signing
# (Y when CONFIG_MODULE_SIG_FORCE or module.sig_enforce=1); the lockdown LSM
# in "integrity"/"confidentiality" rejects unsigned modules as well.
_SIG_ENFORCE = "/sys/module/module/parameters/sig_enforce"
_LOCKDOWN = "/sys/kernel/security/lockdown"


def module_signatures_enforced() -> bool:
    """False only when the running kernel provably loads unsigned modules.

    Fedora, Debian, Ubuntu and openSUSE kernels lock down under Secure Boot
    and reject unsigned modules. CachyOS (and Arch, per ArchWiki) do not:
    lockdown "[none]", sig_enforce=N — the driver loaded with Secure Boot on
    from the repository and from .run (CachyOS + sbctl, 11.11.2026). Anything
    that cannot be read counts as enforced, so the honest warning stays.
    """
    if not is_linux():
        return True
    try:
        sig = Path(_SIG_ENFORCE).read_text().strip()
        lockdown = Path(_LOCKDOWN).read_text()
    except OSError:
        return True
    if sig != "N":
        return True
    # e.g. "[none] integrity confidentiality" — the bracketed mode is active
    return "[none]" not in lockdown


def dkms_mok_certificate() -> str:
    """Certificate DKMS signs modules with — the same lookup as the root step.

    `mok_certificate=` from /etc/dkms/framework.conf or framework.conf.d
    (the last one wins), otherwise the default dkms itself picks: Ubuntu's MOK
    from shim-signed on the Ubuntu family (ID=ubuntu or ID_LIKE starting with
    ubuntu — Kubuntu, Mint, Pop!_OS), the Debian /var/lib/dkms/mok.pub
    elsewhere.
    """
    cert = ""
    files = ["/etc/dkms/framework.conf"]
    conf_d = Path("/etc/dkms/framework.conf.d")
    if conf_d.is_dir():
        files += sorted(str(f) for f in conf_d.glob("*.conf"))
    for f in files:
        for line in read_file(f).splitlines():
            line = line.strip()
            if line.startswith("mok_certificate="):
                cert = line.split("=", 1)[1].strip().strip('"')
    if cert:
        return cert
    osr = {}
    for line in read_file("/etc/os-release").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            osr[k.strip()] = v.strip().strip('"')
    like = osr.get("ID_LIKE", "").split()
    if osr.get("ID") == "ubuntu" or (like and like[0] == "ubuntu"):
        return "/var/lib/shim-signed/mok/MOK.der"
    return "/var/lib/dkms/mok.pub"


def dpkg_has_i386() -> bool:
    """Whether dpkg has the i386 foreign architecture (Debian family)."""
    if not which("dpkg"):
        return False
    code, out, _ = run(["dpkg", "--print-foreign-architectures"])
    return code == 0 and "i386" in out.split()


def ubuntu_mok_tools() -> bool:
    """mokutil and update-secureboot-policy (shim-signed) — Ubuntu's MOK path."""
    return bool(which("mokutil")) and (
        bool(which("update-secureboot-policy"))
        or os.path.isfile("/usr/sbin/update-secureboot-policy"))


_MOK_NEW_VAR = "/sys/firmware/efi/efivars/MokNew-605dab50-e046-4300-abb6-3dd810dd8b23"


def dkms_mok_state() -> str:
    """Whether the firmware knows the DKMS key (`mokutil --test-key`).

    "enrolled" | "pending" (waiting for MokManager at the next boot) |
    "not_enrolled" | "" (no certificate or no mokutil). Works with Secure
    Boot off as well — that is when the Debian wiki has the key enrolled.
    """
    cert = dkms_mok_certificate()
    if not is_linux() or not which("mokutil") or not os.path.isfile(cert):
        return ""
    _, out, err = run(["mokutil", "--test-key", cert])
    state = (out + err).lower()
    if "already enrolled" in state:
        return "enrolled"
    if "enrollment request" in state:
        return "pending"
    if "not enrolled" in state:
        # mokutil run as a regular user cannot read the pending request:
        # the MokNew EFI variable is root-only (0600), so --test-key says
        # "not enrolled" until the restart (Debian 13, 2026-10-31). The
        # variable's existence is visible to everyone — a request waiting
        # for MokManager. Only shim's own GUID counts.
        if os.path.exists(_MOK_NEW_VAR):
            return "pending"
        return "not_enrolled"
    return ""


def akmods_mok_state() -> str:
    """dkms_mok_state for the akmods key on Fedora, readable without root.

    /etc/pki/akmods/certs is root:akmods 0750, so `--test-key` cannot see the
    certificate from here. The signer of the module against the subjects on
    the (world-readable) MOK list answers the same question. "" = no akmod
    driver. With no module to compare the state is "not_enrolled": at worst
    the password is asked for once more, and the root step, which can read
    the certificate, then finds it enrolled and imports nothing.
    """
    if not is_linux() or not which("mokutil") or not which("akmods"):
        return ""
    if run(["rpm", "-q", "akmod-nvidia"])[0] != 0:
        return ""
    signer = run(["modinfo", "-F", "signer", "nvidia"])[1].strip()
    if signer and f"CN={signer}" in run(["mokutil", "--list-enrolled"])[1]:
        return "enrolled"
    return "pending" if os.path.exists(_MOK_NEW_VAR) else "not_enrolled"


def fedora_driver_mok_key() -> str:
    """Key behind the driver installed on Fedora: "dkms" (.run), "akmods", ""."""
    if not is_linux():
        return ""
    if os.path.isfile("/usr/bin/nvidia-uninstall"):
        return "dkms"
    return "akmods" if run(["rpm", "-q", "akmod-nvidia"])[0] == 0 else ""


def mok_password_hash(password: str) -> str:
    """Hash of a one-time MOK password, made by mokutil itself.

    `mokutil --generate-hash` asks for the password twice, exactly like
    `mokutil --import`, and reads the answers from standard input; the hash
    goes to `mokutil --import --hash-file` in the root script, so the plain
    password never leaves this process (no argv, no script, no log).
    Returns "" on failure.
    """
    try:
        p = subprocess.run(
            ["mokutil", "--generate-hash"], input=f"{password}\n{password}\n",
            capture_output=True, text=True, timeout=30, env=system_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in reversed(p.stdout.splitlines()):
        line = line.strip()
        if line.startswith("$"):
            return line if p.returncode == 0 else ""
    return ""

