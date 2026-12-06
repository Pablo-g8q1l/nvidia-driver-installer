# -*- coding: utf-8 -*-
"""Detecting available NVIDIA driver versions.

Two sources:
  1. .run files — the official archive download.nvidia.com/XFree86/
     Linux-x86_64/ (every published version, grouped by series), labelled
     with NVIDIA's driver lookup service (Production / New Feature / Beta /
     Legacy); the last fetched list from the cache when offline.
  2. Distribution repository — pacman / dnf / apt queries run locally,
     without administrator privileges.
"""
from __future__ import annotations

import json
import re
from datetime import date

from . import utils
from .distro import DistroInfo
from .utils import run, which

# Official archive: one directory per published .run version. It is the
# source of the .run list (2026-11-20) — the lookup service names only ONE
# version per branch and NVIDIA moves or hides branches (595 vanished from the
# list the day 620 became Production), while the archive keeps everything the
# program can actually download.
ARCHIVE_URL = "https://download.nvidia.com/XFree86/Linux-x86_64/"
# Official NVIDIA APT repository — on plain Debian the only source of packages
# newer than series 550 (required among others for RTX 50xx cards)
NVIDIA_REPO_BASE = "https://developer.download.nvidia.com/compute/cuda/repos"

# Fallback list used only on the very first start without internet (no cache
# yet). Installation requires the network anyway, so it mainly fills the GUI.
FALLBACK_VERSIONS = ["620.73.04", "615.78.08", "610.57.04", "595.112.07",
                     "580.196.07", "470.256.02", "390.157", "340.108"]
# Legacy series: the last ones for their architectures. 580 is the last for
# Maxwell/Pascal/Volta (official NVIDIA announcement, 2025-07) and still gets
# updates; 470/390/340 are frozen.
LEGACY_SERIES = ("580", "470", "390", "340")
# A Production/New Feature/Beta answer at or below the 580 legacy series is
# stale (580 moved to the legacy list with the 590/595 release)
_LEGACY_CEILING = 580
# Series shown in the list: everything from 470 up, plus the frozen legacy
# 390 and 340. The short-lived series in between (343…465) and older ones do
# not build on current kernels and nobody needs them over 470/390/340.
_MIN_SERIES = 470
_VER_RE = r"(\d{3}\.\d{1,3}(?:\.\d{1,3})?)"
# Last successfully fetched list — shown when offline instead of the fallbacks
CACHE_FILE = utils.CACHE_DIR / "wersje-run.json"

# NVIDIA's driver lookup service — the unix page itself asks it for the
# versions with JavaScript (2026-09: the HTML carries no version numbers
# at all, so the regex over the page found nothing, and a stale copy of the
# page once offered 580.126.09 as "Production" — a January 2026 driver that
# no longer builds on kernel 7.2, CachyOS 2026-09-24). The query parameters
# are copied verbatim from the page's own drvrLkupInputs (Linux x86_64).
_LOOKUP_URL = (
    "https://gfwsl.geforce.com/services_toolkit/services/com/nvidia/services/"
    "AjaxDriverService.php?func=DriverManualLookup&languageCode=1033&"
)
_LOOKUP_COMMON = "osID=12&isWHQL=0&dltype=-1&dch=0&upCRD=null&ctk=null&numberOfResults=1"
_LOOKUP_QUERIES = {
    "production": "psid=133&pfid=1075&beta=0&qnf=0&sort1=&" + _LOOKUP_COMMON,
    "new_feature": "psid=133&pfid=1075&beta=null&qnf=1&sort1=1&" + _LOOKUP_COMMON,
    "beta": "psid=133&pfid=1075&beta=1&qnf=0&sort1=1&" + _LOOKUP_COMMON,
    "legacy": "psid=122&pfid=944&beta=0&qnf=0&sort1=1&release=470&" + _LOOKUP_COMMON,
}


def _http_get(url: str, timeout: int) -> str:
    """Fetches text from a URL using the built-in urllib.

    Deliberately without requests — the CLI version runs on the system Python
    without extra packages, and the GUI behaves identically.
    """
    import urllib.request

    req = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (nvidia-installer-gui)"}
    )
    with urllib.request.urlopen(req, timeout=timeout,
                                context=_ssl_context()) as r:
        return r.read().decode("utf-8", errors="replace")


def _ssl_context():
    """TLS context with certifi's CA bundle when it is available.

    The binary built on Mint carries Ubuntu's libcrypto, whose OPENSSLDIR is
    /usr/lib/ssl — a path Fedora, Arch and openSUSE do not have. urllib with
    the default context then failed every HTTPS request there, and the
    version list silently fell back to the hardcoded versions (no New Feature
    615 on Fedora from the AppImage, 2026-09-30), while the .run download
    worked — requests already uses certifi. The CLI runs on the system Python
    without certifi: the default context, as before.
    """
    import ssl
    try:
        import certifi
    except ImportError:
        return None
    return ssl.create_default_context(cafile=certifi.where())


def download_url(version: str) -> str:
    """Download URL of the .run file for the given version."""
    return (
        "https://us.download.nvidia.com/XFree86/Linux-x86_64/"
        f"{version}/NVIDIA-Linux-x86_64-{version}.run"
    )


def _lookup_version(query: str, timeout: int) -> str:
    """Version returned by NVIDIA's driver lookup service ("" on any failure).

    Taken from the download URL — exactly the file download_url() builds —
    because the "Version" field is mangled ("595.1040" for 595.104.02);
    DisplayVersion is the fallback.
    """
    import json

    try:
        info = json.loads(_http_get(_LOOKUP_URL + query, timeout))
        info = info["IDS"][0]["downloadInfo"]
    except Exception:
        return ""
    m = re.search(r"/Linux-x86_64/" + _VER_RE + r"/", info.get("DownloadURL", ""))
    if not m:
        m = re.fullmatch(_VER_RE, str(info.get("DisplayVersion", "")))
    return m.group(1) if m else ""


def _series(ver: str) -> int:
    try:
        return int(ver.split(".")[0])
    except (ValueError, AttributeError):
        return 0


def _key(ver: str) -> list[int]:
    return [int(x) for x in ver.split(".")]


def parse_archive(html: str) -> list[str]:
    """Versions from the archive's directory listing, newest first.

    Only the series the list shows (_MIN_SERIES and up, plus the old legacy
    ones); "1.0-7184/" style directories and stray links are ignored.
    """
    found = set(re.findall(r"href=['\"]" + _VER_RE + r"/['\"]", html))
    keep = [v for v in found
            if _series(v) >= _MIN_SERIES or v.split(".")[0] in LEGACY_SERIES]
    return sorted(keep, key=_key, reverse=True)


def fetch_labels(timeout: int = 15) -> dict:
    """NVIDIA's branch names from the lookup service — only for labelling.

    Returns {"production": str|None, "new_feature": ..., "beta": ...,
    "legacy": str|None}; empty values when the service is down or changed.
    One failed query means the service is unreachable — the others are
    skipped instead of waiting out the timeout four times.
    """
    labels = {"production": None, "new_feature": None, "beta": None, "legacy": None}
    prod = _lookup_version(_LOOKUP_QUERIES["production"], timeout)
    if not prod:
        return labels
    labels["production"] = prod
    for key in ("new_feature", "beta", "legacy"):
        labels[key] = _lookup_version(_LOOKUP_QUERIES[key], timeout) or None
    # A main branch at or below the 580 legacy series is a stale answer
    for key in ("production", "new_feature", "beta"):
        if labels[key] and _series(labels[key]) <= _LEGACY_CEILING:
            labels[key] = None
    # The service keeps answering "Beta" with a months-old 595.45.04 (and on
    # 2026-11-20 "New Feature" with 615 under Production 620) — a release not
    # newer than Production is no longer that branch.
    for key in ("new_feature", "beta"):
        if labels[key] and labels["production"] and not is_newer(
                labels[key], labels["production"]):
            labels[key] = None
    return labels


def build_series(versions: list[str], labels: dict) -> list[dict]:
    """Groups versions into series (newest first) and labels them.

    Each entry: {"seria": "620", "wersje": [newest, …], "etykieta":
    "production" | "new_feature" | "beta" | "legacy" | ""}. A labelled
    version missing from the archive (fresh release, archive not updated
    yet) is added to its series, so the label never points at nothing.
    """
    vers = set(versions)
    for key in ("production", "new_feature", "beta", "legacy"):
        if labels.get(key):
            vers.add(labels[key])
    groups: dict[str, list[str]] = {}
    for v in sorted(vers, key=_key, reverse=True):
        groups.setdefault(v.split(".")[0], []).append(v)

    def series_of(key: str) -> str:
        return labels[key].split(".")[0] if labels.get(key) else ""

    names = {series_of("legacy"): "legacy"}
    names.update({s: "legacy" for s in LEGACY_SERIES})
    # Order matters: a series named twice keeps the most stable name
    for key in ("beta", "new_feature", "production"):
        if series_of(key):
            names[series_of(key)] = key
    names.pop("", None)
    return [{"seria": s, "wersje": w, "etykieta": names.get(s, "")}
            for s, w in sorted(groups.items(), key=lambda x: int(x[0]), reverse=True)]


def _load_cache() -> dict | None:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data.get("wersje"), list) and data["wersje"]:
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return None


def _save_cache(versions: list[str], labels: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(
            {"data": date.today().isoformat(), "wersje": versions,
             "etykiety": labels}, indent=1), encoding="utf-8")
    except OSError:
        pass  # no cache is no reason to fail the version list


def fetch_run_versions(timeout: int = 15) -> dict:
    """The .run version list: archive → cache → fallbacks, labelled by the service.

    Returns {"serie": [build_series entries], "production": newest version of
    the Production series or None, "beta": the beta version or None,
    "online": bool (archive fetched now), "z_pamieci": ISO date of the cached
    list in use or ""}.
    """
    labels = fetch_labels(timeout)
    versions: list[str] = []
    online = False
    cached = ""
    try:
        versions = parse_archive(_http_get(ARCHIVE_URL, timeout))
        online = bool(versions)
    except Exception:
        pass  # no internet / archive unreachable — the cache below

    if online:
        if not labels["production"]:
            # Service down — keep the labels from the last good fetch, but
            # only those still present in today's archive
            old = (_load_cache() or {}).get("etykiety") or {}
            labels = {k: (old.get(k) if old.get(k) in versions else None)
                      for k in labels}
        _save_cache(versions, labels)
    else:
        data = _load_cache()
        if data:
            versions = parse_archive("".join(
                f"href='{v}/'" for v in data["wersje"] if isinstance(v, str)))
            cached = str(data.get("data", ""))
            if not labels["production"]:
                old = data.get("etykiety") or {}
                labels = {k: old.get(k) for k in labels}
        if not versions:
            versions = list(FALLBACK_VERSIONS)

    series = build_series(versions, labels)
    prod = next((s["wersje"][0] for s in series if s["etykieta"] == "production"), None)
    return {"serie": series, "production": prod, "beta": labels.get("beta"),
            "online": online, "z_pamieci": cached}


def nvidia_repo_url(distro: DistroInfo) -> str:
    """URL of the official NVIDIA APT repository for a given Debian release."""
    ver = re.search(r"\d+", distro.version or "")
    return f"{NVIDIA_REPO_BASE}/debian{ver.group(0) if ver else '13'}/x86_64"


def keyring_url(distro: DistroInfo) -> str:
    """URL of the cuda-keyring package that adds the signed NVIDIA repository."""
    return nvidia_repo_url(distro) + "/cuda-keyring_1.1-1_all.deb"


def suse_repo_url(distro: DistroInfo) -> str:
    """URL of the official NVIDIA zypper repository for openSUSE.

    Tumbleweed (and Slowroll) have a rolling repo without a version in the
    path; Leap uses leap/$releasever — the literal variable is resolved by
    zypper itself, so one URL works across Leap upgrades. Tumbleweed is
    recognized by the id or by VERSION_ID being a snapshot date (no dot)
    rather than a Leap release number like 15.6 / 16.0.
    """
    ident = (distro.id or "").lower()
    if ("tumbleweed" in ident or "slowroll" in ident
            or not re.match(r"\d+\.\d+", distro.version or "")):
        return "https://download.nvidia.com/opensuse/tumbleweed"
    return "https://download.nvidia.com/opensuse/leap/$releasever"


def open_module_flag(version: str) -> str:
    """The .run installer flag that enables open kernel modules.

    The syntax changed between versions; ones older than 515 have no open
    modules at all (an empty string is returned).
    """
    try:
        major = int(version.split(".")[0])
    except (ValueError, IndexError):
        return ""
    if major >= 560:
        return " --kernel-module-type=open"
    if major >= 515:
        return " -m=kernel-open"
    return ""


def closed_module_flag(version: str) -> str:
    """The .run installer flag that forces the proprietary kernel modules.

    Since 560 the installer picks the OPEN flavor by default (README
    "kernel_open": "will default to the open flavor"), so leaving the flag
    out when the user cleared the open-modules box still installed open
    modules. Older installers default to proprietary — no flag needed there.
    """
    try:
        major = int(version.split(".")[0])
    except (ValueError, IndexError):
        return ""
    return " --kernel-module-type=proprietary" if major >= 560 else ""


def is_newer(available: str, installed: str) -> bool:
    """Whether the available version is strictly newer than the installed one.

    Compares numeric segments ("580.105.08" > "580.95.05"). Unparseable input
    returns False — a missing notice is better than a false one.
    """
    def _parts(ver: str) -> tuple[int, ...]:
        return tuple(int(x) for x in re.findall(r"\d+", ver))

    a, i = _parts(available), _parts(installed)
    return bool(a and i) and a > i


def _czysta_wersja(wersja: str) -> str:
    """Just the version number, without epoch and package revision (1:26.1.4-1 → 26.1.4)."""
    return re.sub(r"^\d+:", "", wersja).split("-")[0]


def get_mesa_version(distro: DistroInfo | None) -> str:
    """Mesa version available in the distribution repository (for the NVK method).

    Queries the local package manager — without administrator privileges.
    Empty string when it cannot be determined (the GUI/CLI simply won't show it).
    """
    if not distro:
        return ""
    if distro.family == "arch":
        code, out, _ = run(["pacman", "-Si", "mesa"], timeout=20)
        m = re.search(r"^(?:Version|Wersja)\s*:\s*(\S+)", out, re.M) if code == 0 else None
        return _czysta_wersja(m.group(1)) if m else ""
    if distro.family == "fedora":
        code, out, _ = run(["dnf", "-q", "info", "mesa-dri-drivers"], timeout=40)
        m = re.search(r"^(?:Version|Wersja)\s*:\s*(\S+)", out, re.M) if code == 0 else None
        return _czysta_wersja(m.group(1)) if m else ""
    if distro.family == "debian":
        code, out, _ = run(["apt-cache", "policy", "mesa-vulkan-drivers"], timeout=20)
        m = (re.search(r"(?:Candidate|Kandydująca)\s*:\s*(\S+)", out)
             if code == 0 else None)
        if m and not m.group(1).startswith("("):
            return _czysta_wersja(m.group(1))
    if distro.family == "suse":
        code, out, _ = run(["zypper", "-n", "info", "Mesa"], timeout=40)
        m = re.search(r"^(?:Version|Wersja)\s*:\s*(\S+)", out, re.M) if code == 0 else None
        return _czysta_wersja(m.group(1)) if m else ""
    return ""


# ---------------------------------------------------------------------------
# Versions available in the distribution repository
# ---------------------------------------------------------------------------

def get_repo_versions(distro: DistroInfo) -> list[dict]:
    """Returns the driver packages available in the distribution repository.

    Each item: {"pakiet": str, "wersja": str, "zalecany": bool}.
    An empty list means nothing could be detected.
    """
    if distro.family == "arch":
        return _arch_repo_versions()
    if distro.family == "fedora":
        return _fedora_repo_versions()
    if distro.family == "debian":
        if distro.ubuntu_based:
            return _ubuntu_repo_versions()
        return _debian_repo_versions(distro)
    if distro.family == "suse":
        return _suse_repo_versions()
    return []


def _arch_repo_versions() -> list[dict]:
    """Arch: version of the nvidia-utils package from the official repo."""
    code, out, _ = run(["pacman", "-Si", "nvidia-utils"], timeout=20)
    if code != 0:
        return []
    m = re.search(r"^(?:Version|Wersja)\s*:\s*(\S+)", out, re.M)
    ver = m.group(1) if m else "?"
    # The label names the packages the installation actually uses: Arch retired
    # the closed-module ones on 2025-12-20, so the repository variant is
    # nvidia-open-dkms (the closed one is picked at run time only if it is back
    # in the repositories — see _arch_closed_package in installer.py)
    return [{"pakiet": "nvidia-open-dkms + nvidia-utils", "wersja": ver,
             "zalecany": True}]


def _fedora_repo_versions() -> list[dict]:
    """Fedora/Nobara: akmod-nvidia from RPMFusion (if the repo is already enabled)."""
    code, out, _ = run(["dnf", "-q", "info", "akmod-nvidia"], timeout=40)
    if code == 0:
        m = re.search(r"^(?:Version|Wersja)\s*:\s*(\S+)", out, re.M)
        if m:
            return [{"pakiet": "akmod-nvidia", "wersja": m.group(1), "zalecany": True}]
    # RPMFusion not enabled yet — the program will enable it during installation
    return [
        {
            "pakiet": "akmod-nvidia",
            "wersja": "najnowsza z RPMFusion (repo zostanie włączone automatycznie)",
            "zalecany": True,
        }
    ]


def _suse_repo_versions() -> list[dict]:
    """openSUSE: the newest driver generation visible to zypper.

    The signed open kernel modules (nvidia-open-driver-G0X-signed-kmp-default)
    live in the main openSUSE OSS repository, so a version is usually known
    even before the NVIDIA repository (userspace packages) is added during
    installation. An empty list when nothing is found — the GUI then shows
    a generic message and the installation adds the repository itself.
    """
    code, out, _ = run(
        ["zypper", "-n", "se", "-s", "-t", "package",
         "nvidia-open-driver-G0*-signed-kmp-default"],
        timeout=60,
    )
    if code != 0:
        return []
    found: list[tuple[str, tuple[int, ...], str]] = []
    for line in out.splitlines():
        cols = [c.strip() for c in line.split("|")]
        # zypper -s table: S | Name | Type | Version | Arch | Repository
        if len(cols) >= 4 and cols[1].startswith("nvidia-open-driver"):
            ver = cols[3].split("_")[0]  # "580.95.05_k6.12..." → "580.95.05"
            key = tuple(int(x) for x in re.findall(r"\d+", ver))
            found.append((cols[1], key, ver))
    if not found:
        return []
    # Newest generation NUMERICALLY (G10 > G09), then by version — a plain
    # string comparison of package names would sort "G10" below "G09"
    def _gen_num(pkg_name: str) -> int:
        m = re.search(r"-G(\d+)-", pkg_name)
        return int(m.group(1)) if m else 0

    name, _, ver = max(found, key=lambda f: (_gen_num(f[0]), f[1]))
    return [{"pakiet": name, "wersja": ver, "zalecany": True}]


def _nvidia_repo_latest(distro: DistroInfo, timeout: int = 15) -> str:
    """The latest nvidia-open version in the official NVIDIA repository."""
    try:
        tekst = _http_get(nvidia_repo_url(distro) + "/", timeout)
        vers = re.findall(r"nvidia-open_(\d+\.\d+(?:\.\d+)?)-\d+_amd64\.deb", tekst)
        if vers:
            return max(vers, key=lambda v: tuple(int(x) for x in v.split(".")))
    except Exception:
        pass  # no internet / page layout changed — version stays unknown
    return ""


def debian_policy_version(policy: str) -> str:
    """The newest nvidia-driver version offered by Debian's own repositories.

    Read from the version table of `apt-cache policy`, not from the
    candidate: once the NVIDIA repository is added it ships its own
    "nvidia-driver" (615.x), which becomes the candidate — and the Debian
    source was then labelled with the NVIDIA version (Debian 13, 2026-10-29).
    A version counts only if some source line is neither the NVIDIA repo nor
    /var/lib/dpkg/status (an installed package). The table is sorted from the
    newest, so the first match wins. Empty = Debian offers no version (the
    non-free section is not enabled yet).
    """
    version = ""
    for line in policy.splitlines():
        m = re.match(r"^\s*(?:\*\*\*)?\s+(\d\S*)\s+-?\d+\s*$", line)
        if m:
            version = m.group(1)
            continue
        src = re.match(r"^\s+-?\d+\s+(\S+)", line)
        if version and src:
            origin = src.group(1)
            if "developer.download.nvidia.com" not in origin and \
                    origin != "/var/lib/dpkg/status":
                return version
    return ""


def _debian_repo_versions(distro: DistroInfo) -> list[dict]:
    """Plain Debian: two sources — the non-free section and the official NVIDIA repo.

    The Debian repository ends at series 550, which does not support RTX 50xx
    cards — for those the official NVIDIA repository is needed.
    Which source is recommended is decided by the GUI based on the card.
    """
    code, out, _ = run(["apt-cache", "policy", "nvidia-driver"], timeout=20)
    debian_ver = debian_policy_version(out) if code == 0 else ""
    if not debian_ver:
        # The non-free section is not enabled yet — it will be during installation
        debian_ver = "non-free — sekcja zostanie włączona"

    nvidia_ver = _nvidia_repo_latest(distro)
    return [
        {
            "pakiet": "nvidia-driver",
            "wersja": debian_ver,
            "zalecany": False,
            "zrodlo": "debian",
        },
        {
            "pakiet": "nvidia-open",
            "wersja": nvidia_ver
            or "repozytorium zostanie dodane",
            "zalecany": False,
            "zrodlo": "nvidia",
        },
    ]


def _apt_candidates(pakiety: list[str]) -> dict[str, str]:
    """Candidate versions of the given packages — one apt-cache policy call.

    Returns {package: "580.178.04"} — the full driver version, the same kind
    of number the .run and NVK methods show. Packages without a candidate
    (none available) are simply missing from the result.
    """
    if not pakiety:
        return {}
    code, out, _ = run(["apt-cache", "policy", *pakiety], timeout=60)
    if code != 0:
        return {}
    wersje: dict[str, str] = {}
    biezacy = ""
    for linia in out.splitlines():
        # Package header: at column 0, ends with a colon ("nvidia-driver-580:")
        if linia[:1] not in (" ", "\t", "") and linia.rstrip().endswith(":"):
            biezacy = linia.rstrip()[:-1]
            continue
        m = re.match(r"\s+(?:Candidate|Kandydująca)\s*:\s*(\S+)", linia)
        # No candidate is "(none)" / "(brak)" — depending on the system language
        if biezacy and m and not m.group(1).startswith("("):
            wersje[biezacy] = _czysta_wersja(m.group(1))
    return wersje


def _ubuntu_repo_versions() -> list[dict]:
    """Kubuntu/Mint: list of nvidia-driver-XXX packages + the one recommended by ubuntu-drivers."""
    # Package recommended by the ubuntu-drivers tool (if available)
    recommended = ""
    if which("ubuntu-drivers"):
        _, out, _ = run(["ubuntu-drivers", "devices"], timeout=40)
        m = re.search(r"driver\s*:\s*(nvidia-driver-\d+(?:-open)?)\s.*recommended", out)
        if m:
            recommended = m.group(1)

    # All available driver metapackages (also in the -open variant)
    code, out, _ = run(
        ["apt-cache", "search", "--names-only", r"^nvidia-driver-[0-9]+(-open)?$"],
        timeout=30,
    )
    if code != 0:
        return []
    pkgs = sorted(
        {m.group(0) for m in re.finditer(r"nvidia-driver-\d+(?:-open)?", out)},
        # Sort: newest series first, regular variant before -open
        key=lambda p: (-int(re.search(r"\d+", p).group(0)), p.endswith("-open")),
    )
    # Full driver version of every metapackage — the series in the name says
    # nothing about what actually gets installed (transitional packages point
    # at a newer driver: nvidia-driver-535 → 580.178.04), and the other
    # families already show a real version here.
    kandydaci = _apt_candidates(pkgs)
    podpisane = ubuntu_signed_modules(pkgs)
    wyniki = []
    for p in pkgs:
        seria = re.search(r"\d+", p).group(0)
        # Fallback only when apt has no candidate — the label stays usable
        wersja = kandydaci.get(p) or (
            f"seria {seria}" + (" (open)" if p.endswith("-open") else "")
        )
        wyniki.append(
            {
                "pakiet": p,
                "wersja": wersja,
                "zalecany": p == recommended,
                # True / False: Canonical-signed modules for the running
                # kernel's flavour or not; None: could not be told
                "podpisane": podpisane.get(p),
            }
        )
    return _bez_powtorek(wyniki)


# Which driver packages have kernel modules prebuilt and signed by Canonical
# (linux-modules-nvidia-*) — the same function the installation uses
# (installer._ubuntu_signed_install), asked once for the whole list. Under
# Secure Boot only those can be installed: on Kubuntu 26.10 with kernel
# 7.3.0-11 only 580, 580-open, 620-open (and -server) had them, and picking
# 615-open stopped the installation with an error (2026-12-06). System
# python3 with -I: apt_pkg and UbuntuDrivers live there, not in the program.
_SIGNED_PROBE = (
    "import sys, apt_pkg\n"
    "from UbuntuDrivers import detect\n"
    "apt_pkg.init()\n"
    "c = apt_pkg.Cache(None)\n"
    "for p in sys.argv[1:]:\n"
    "    print(p, detect.get_linux_modules_metapackage(c, p) or '-')\n"
)


def parse_signed_probe(out: str, pkgs: list[str]) -> dict[str, bool]:
    """{package: has signed modules} from _SIGNED_PROBE's output.

    A dkms fallback (nvidia-dkms-*) or nothing means no; packages missing
    from the output stay unknown (absent from the result).
    """
    wynik: dict[str, bool] = {}
    for linia in out.splitlines():
        czesci = linia.split()
        if len(czesci) == 2 and czesci[0] in pkgs:
            wynik[czesci[0]] = czesci[1].startswith("linux-modules-nvidia-")
    return wynik


def ubuntu_signed_modules(pkgs: list[str]) -> dict[str, bool]:
    """Ubuntu family: which of `pkgs` have Canonical-signed modules.

    Empty when it cannot be told (no ubuntu-drivers-common, a broken apt
    cache) — the list then looks exactly as before.
    """
    if not pkgs:
        return {}
    code, out, _ = run(["/usr/bin/python3", "-I", "-c", _SIGNED_PROBE, *pkgs],
                       timeout=60)
    return parse_signed_probe(out, pkgs) if code == 0 else {}


def _bez_powtorek(wpisy: list[dict]) -> list[dict]:
    """Drops metapackages that describe exactly the same installation.

    Transitional metapackages resolve to a driver from a different series
    (nvidia-driver-535 → 580.178.04), so several entries can differ only by
    a name that apt itself treats as an alias. One per version and module
    variant is enough. Kept, in order: the package ubuntu-drivers recommends,
    then one with Canonical-signed modules, then the one whose series
    matches the version, then the first on the list
    (newest name). The input order is preserved.
    """
    def _ranga(w: dict) -> tuple[int, int, int]:
        seria = re.search(r"\d+", w["pakiet"]).group(0)
        return (
            0 if w["zalecany"] else 1,
            # an alias with signed modules beats one without (Secure Boot)
            0 if w.get("podpisane") else 1,
            0 if w["wersja"].startswith(seria + ".") else 1,
        )

    najlepsze: dict[tuple[str, bool], dict] = {}
    for w in wpisy:
        klucz = (w["wersja"], w["pakiet"].endswith("-open"))
        obecny = najlepsze.get(klucz)
        if obecny is None or _ranga(w) < _ranga(obecny):
            najlepsze[klucz] = w
    return [w for w in wpisy
            if najlepsze[(w["wersja"], w["pakiet"].endswith("-open"))] is w]
