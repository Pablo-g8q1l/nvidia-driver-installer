# -*- coding: utf-8 -*-
"""Driver installation page — method and option selection and the install flow."""
from __future__ import annotations

import os
import re
import subprocess

from PySide6.QtCore import QEvent, QObject, Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFrame, QStyledItemDelegate, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMessageBox, QProgressBar,
    QPushButton, QRadioButton, QTextEdit, QVBoxLayout, QWidget,
)

from app import config
from app.core import nvidia_versions
from app.core.gpu import (
    driver_description, is_blackwell_or_newer, is_turing_or_newer,
    recommended_driver_info,
)
from app.core.installer import (
    InstallOptions, InstallThread, akmods_key_applies, mok_enrollment_applies,
    mok_state_for, suse_signed_kmp_applies, ubuntu_run_signing_applies,
    ubuntu_signed_applies,
)
from app.core.utils import (
    dpkg_has_i386, is_linux, module_signatures_enforced, secure_boot_enabled,
    system_env, ubuntu_mok_tools, which,
)
from app.gui.dialogs import ask_mok_password, ask_sudo_password, mokmanager_steps
from app.i18n import tr, tr_prefix


class _WrapHeight(QObject):
    """Keeps a word-wrapped label tall enough for all of its lines.

    Qt does not pass a wrapped label's height-for-width up through nested
    layouts, so when the window is not tall enough the label got less height
    than its text needs — the NVK description was drawn with its first and
    last line cut in half (Debian 13, 2026-10-29). On every resize and text
    change the minimum height follows the height the current width needs.
    """

    def eventFilter(self, obj, event):  # noqa: N802 — Qt API
        if event.type() in (QEvent.Type.Resize, QEvent.Type.FontChange,
                            QEvent.Type.StyleChange):
            self.fit(obj)
        return False

    @staticmethod
    def fit(label: QLabel) -> None:
        """Applies the height the label's text needs at its current width."""
        need = label.heightForWidth(label.width())
        if need > 0 and need != label.minimumHeight():
            label.setMinimumHeight(need)


def _tr_step(label: str) -> str:
    """Translates an installation step label (delegates to i18n.tr_prefix)."""
    return tr_prefix(label)


class VersionThread(QThread):
    """Fetches available driver versions in the background (internet + repository)."""

    # .run versions, repository versions, Mesa version (for the NVK method)
    sig_versions = Signal(dict, list, str)

    def __init__(self, distro, parent=None):
        super().__init__(parent)
        self._distro = distro

    def run(self):  # noqa: D102
        run_versions = nvidia_versions.fetch_run_versions()
        repo_versions = (
            nvidia_versions.get_repo_versions(self._distro) if self._distro else []
        )
        mesa_version = nvidia_versions.get_mesa_version(self._distro)
        self.sig_versions.emit(run_versions, repo_versions, mesa_version)


class InstallPage(QWidget):
    """The program's main page: detected system + fully automatic installation."""

    sig_system_changed = Signal()  # after install — the main window refreshes detection
    # True when an installation starts, False when it ends — Diagnostics must
    # not run a second root script (key enrollment) meanwhile (audit 1.2.0, D6)
    sig_install_running = Signal(bool)

    def __init__(self, cfg: dict | None = None, parent=None):
        super().__init__(parent)
        self._cfg = cfg if cfg is not None else {}  # program settings (incl. boot_report)
        self._state: dict = {}          # detection result from main_window
        self._install_thread = None
        self._version_thread = None
        # Repository packages detected by VersionThread; None = not fetched
        # yet. Needed when the package list stays hidden (one entry or none)
        # — the plan's fallback is a hardcoded nvidia-driver-580 (audit
        # 1.2.0, W7), a closed driver that does not drive an RTX 50xx.
        self._repo_pakiety: list[str] | None = None
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # --- Detected system ------------------------------------------------
        # Two columns: a dimmed caption and the actual value, so the eye lands
        # on the values instead of a flat wall of same-colored text.
        box_sys = QGroupBox(tr("Wykryty system"))
        sys_lay = QVBoxLayout(box_sys)
        self.lbl_distro = QLabel(tr("wykrywanie..."))
        self.lbl_gpu = QLabel(tr("wykrywanie..."))
        self.lbl_driver = QLabel(tr("wykrywanie..."))
        # The current driver is the reference for the update notice below, so
        # its value is the only one shown in bold.
        f = self.lbl_driver.font()
        f.setBold(True)
        self.lbl_driver.setFont(f)
        # The kernel is known immediately (os.uname), without background detection
        kernel = os.uname().release if is_linux() else "—"
        self.lbl_kernel = QLabel(kernel)
        info_grid = QGridLayout()
        info_grid.setHorizontalSpacing(16)
        info_grid.setVerticalSpacing(6)
        info_grid.setColumnStretch(1, 1)
        rows = (
            (tr("Dystrybucja"), self.lbl_distro),
            (tr("Karta graficzna"), self.lbl_gpu),
            (tr("Obecny sterownik"), self.lbl_driver),
            (tr("Uruchomione jądro"), self.lbl_kernel),
        )
        for row, (caption, value) in enumerate(rows):
            lbl_caption = QLabel(caption)
            lbl_caption.setObjectName("dim")
            info_grid.addWidget(lbl_caption, row, 0, Qt.AlignmentFlag.AlignTop)
            value.setWordWrap(True)
            info_grid.addWidget(value, row, 1)
        sys_lay.addLayout(info_grid)
        # Driver update notice — accent callout (QSS #updateNotice), filled in
        # _update_notice, hidden until a newer version for the card is available
        self.lbl_update = QLabel("")
        self.lbl_update.setObjectName("updateNotice")
        self.lbl_update.setWordWrap(True)
        self.lbl_update.setVisible(False)
        sys_lay.addWidget(self.lbl_update)
        layout.addWidget(box_sys)

        # --- Installation method --------------------------------------------
        box_method = QGroupBox(tr("Metoda instalacji"))
        m_lay = QVBoxLayout(box_method)
        self.rb_repo = QRadioButton(tr("Repozytorium dystrybucji (zalecane)"))
        self.rb_run = QRadioButton(tr("Plik .run z serwerów NVIDIA"))
        self.rb_nvk = QRadioButton(tr("NVK — sterownik open source (Mesa)"))
        self.rb_repo.setChecked(True)

        self._btn_group = QButtonGroup(self)
        for rb in (self.rb_repo, self.rb_run, self.rb_nvk):
            self._btn_group.addButton(rb)
            rb.toggled.connect(self._update_method_widgets)

        def _method_frame(radio: QRadioButton, sub_row: QHBoxLayout) -> QFrame:
            """Frame for a single method — highlighted when the method is selected."""
            frame = QFrame()
            frame.setObjectName("methodRow")
            frame.setProperty("selected", False)
            f_lay = QVBoxLayout(frame)
            f_lay.setContentsMargins(10, 8, 10, 8)
            f_lay.setSpacing(4)
            f_lay.addWidget(radio)
            f_lay.addLayout(sub_row)
            return frame

        # Repository: detected version / package selection (Kubuntu/Mint)
        repo_row = QHBoxLayout()
        repo_row.addSpacing(24)
        self.lbl_repo_info = QLabel(tr("Sprawdzanie dostępnej wersji..."))
        self.lbl_repo_info.setObjectName("dim")
        self.combo_repo = QComboBox()
        self.combo_repo.setVisible(False)
        self.combo_repo.setMinimumWidth(280)
        # The default popup delegate draws entries as menu items, and the
        # theme's one text colour then wins over a locked entry's grey —
        # this one honours the per-entry ForegroundRole set below
        self.combo_repo.setItemDelegate(QStyledItemDelegate(self.combo_repo))
        # On plain Debian the list selects the source (Debian / NVIDIA repo),
        # which determines the availability of open kernel modules
        self.combo_repo.currentIndexChanged.connect(self._update_open_checkbox)
        repo_row.addWidget(self.lbl_repo_info)
        repo_row.addWidget(self.combo_repo)
        repo_row.addStretch()
        self._frame_repo = _method_frame(self.rb_repo, repo_row)
        m_lay.addWidget(self._frame_repo)

        # .run file: series (620, 615, …, 580 Legacy, …) and its versions —
        # every version from NVIDIA's archive, not only the newest per branch
        run_row = QHBoxLayout()
        run_row.addSpacing(24)
        self.combo_run = QComboBox()       # series; data = "620"
        self.combo_run.setMinimumWidth(280)
        self.combo_run.addItem(tr("Pobieranie listy wersji..."), "")
        self.combo_run.currentIndexChanged.connect(self._fill_run_versions)
        run_row.addWidget(self.combo_run)
        self.combo_run_ver = QComboBox()   # versions of the series; data = "620.73.04"
        self.combo_run_ver.currentIndexChanged.connect(self._update_open_checkbox)
        # room for the version list reserved before it arrives — otherwise the
        # window grew wider a second after it appeared (CachyOS, 2026-12-04)
        self.combo_run_ver.setMinimumWidth(self._run_ver_width([]))
        run_row.addWidget(self.combo_run_ver)
        # card architecture / offline notice — wraps into the free room of
        # the row instead of widening the window when it appears
        self.lbl_run_warn = QLabel("")
        self.lbl_run_warn.setObjectName("dim")
        self.lbl_run_warn.setWordWrap(True)
        self._wrap_height = _WrapHeight(self)
        self.lbl_run_warn.installEventFilter(self._wrap_height)
        run_row.addWidget(self.lbl_run_warn, 1)
        self._frame_run = _method_frame(self.rb_run, run_row)
        m_lay.addWidget(self._frame_run)

        # NVK
        nvk_row = QHBoxLayout()
        nvk_row.addSpacing(24)
        self.lbl_nvk = QLabel(
            tr("Bez komponentów NVIDIA, pełne wsparcie Wayland. Najlepiej działa"
               " na kartach RTX 20xx i nowszych.")
        )
        self.lbl_nvk.setObjectName("dim")
        self.lbl_nvk.setWordWrap(True)
        self.lbl_nvk.installEventFilter(self._wrap_height)
        nvk_row.addWidget(self.lbl_nvk)
        self._frame_nvk = _method_frame(self.rb_nvk, nvk_row)
        m_lay.addWidget(self._frame_nvk)

        # Open kernel modules
        self.chk_open = QCheckBox(
            tr("Otwarte moduły jądra (open kernel modules) — RTX 20xx i nowsze")
        )
        m_lay.addWidget(self.chk_open)
        layout.addWidget(box_method)

        # --- Timeshift snapshot (checkbox only when the tool is installed) ---
        self.chk_snapshot = QCheckBox(
            tr("Utwórz migawkę systemu Timeshift przed instalacją")
        )
        has_timeshift = bool(is_linux() and which("timeshift"))
        self.chk_snapshot.setVisible(has_timeshift)
        self.chk_snapshot.setChecked(
            has_timeshift and bool(self._cfg.get("snapshot", False))
        )
        self.chk_snapshot.toggled.connect(self._on_snapshot_toggled)
        layout.addWidget(self.chk_snapshot)

        # --- Install button --------------------------------------------------
        self.btn_install = QPushButton(tr("ZAINSTALUJ STEROWNIK"))
        self.btn_install.setObjectName("primary")
        self.btn_install.setMinimumHeight(48)
        self.btn_install.clicked.connect(self._start_install)
        layout.addWidget(self.btn_install)

        # --- Progress and log --------------------------------------------------
        self.lbl_step = QLabel("")
        self.lbl_step.setObjectName("dim")
        layout.addWidget(self.lbl_step)
        self.progress = QProgressBar()
        self.progress.setValue(0)
        layout.addWidget(self.progress)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(140)
        self.log.setPlaceholderText(
            tr("Tutaj pojawi się szczegółowy przebieg instalacji...")
        )
        layout.addWidget(self.log, stretch=1)

        self._update_method_widgets()

    # ------------------------------------------------------ system state
    def set_system_state(self, state: dict) -> None:
        """Updates the page after system detection (called by main_window)."""
        self._state = state
        distro = state.get("distro")
        gpus = state.get("gpus", [])
        driver = state.get("driver", {})

        if distro:
            txt = distro.name
            if not distro.supported:
                txt += "  ⚠ " + tr("(nieobsługiwana — instalacja zablokowana)")
            self.lbl_distro.setText(txt)
        if gpus:
            self.lbl_gpu.setText(", ".join(g.name for g in gpus))
        else:
            self.lbl_gpu.setText(tr("nie wykryto karty NVIDIA"))
        self.lbl_driver.setText(driver_description(driver))

        # Installation is possible only on a supported Linux with an NVIDIA card
        can_install = bool(distro and distro.supported and is_linux())
        self.btn_install.setEnabled(can_install)
        if not is_linux():
            self.lbl_step.setText(
                tr("Tryb podglądu — instalacja dostępna tylko na Linuksie.")
            )

        # The method selected by default matches the driver currently on the
        # system; when there is no driver — the recommended repository stays
        typ = driver.get("typ", "")
        if typ == "nouveau":
            self.rb_nvk.setChecked(True)
        elif typ in ("proprietary", "open-kernel"):
            if driver.get("zrodlo") == "plik .run":
                self.rb_run.setChecked(True)
            else:
                self.rb_repo.setChecked(True)

        # Default state of the open-modules checkbox depending on the GPU
        turing = any(is_turing_or_newer(g.name, g.pci_id) for g in gpus)
        self.chk_open.setChecked(turing)

        # NVK on plain Debian with RTX 50xx requires backports — a note by the
        # method so that the new kernel isn't a surprise
        opis_nvk = tr(
            "Bez komponentów NVIDIA, pełne wsparcie Wayland. Najlepiej działa"
            " na kartach RTX 20xx i nowszych."
        )
        if self._nvk_needs_backports():
            opis_nvk += " " + tr(
                "Na RTX 50xx program zainstaluje nowsze jądro, Mesę i firmware"
                " z oficjalnych backportów Debiana."
            )
        self._opis_nvk = opis_nvk  # base — the Mesa version is added after fetching
        self.lbl_nvk.setText(opis_nvk)
        _WrapHeight.fit(self.lbl_nvk)
        self._update_method_widgets()

        # Fetch the available versions in the background
        self._repo_pakiety = None
        self._version_thread = VersionThread(distro, self)
        self._version_thread.sig_versions.connect(self._on_versions)
        self._version_thread.start()

    # ------------------------------------------------------ driver versions
    def _on_versions(self, run_versions: dict, repo_versions: list,
                     mesa_version: str = "") -> None:
        """Fills the version lists after the data has been fetched in the background.

        It also matches the recommended branch to the detected card's
        architecture: marks it with a star, sets it as the default and warns
        about branches the card doesn't support (e.g. the latest driver vs a
        Kepler card).
        """
        # Mesa version next to the NVK method description (like the version for repo/run)
        if mesa_version:
            self.lbl_nvk.setText(
                getattr(self, "_opis_nvk", self.lbl_nvk.text())
                + f"\n{tr('Wykryta wersja:')} Mesa {mesa_version}"
            )
            _WrapHeight.fit(self.lbl_nvk)
        gpus = self._state.get("gpus", [])
        # The recommendation is computed for the first card (the most common case)
        rec = (
            recommended_driver_info(gpus[0].name, gpus[0].pci_id) if gpus
            else {"arch": "", "legacy": None, "max_major": None,
                  "min_major": None}
        )

        # .run series — the whole archive, labelled with NVIDIA's branch names
        self._run_versions = run_versions
        names = {
            "production": tr("Production (stabilna)"),
            "new_feature": tr("New Feature"),
            "beta": tr("Beta"),
            "legacy": tr("Legacy"),
        }
        rec_series = self._recommended_series(run_versions, rec, bool(gpus))
        self.combo_run.blockSignals(True)
        self.combo_run.clear()
        rec_index = -1
        for entry in run_versions.get("serie", []):
            seria = entry["seria"]
            text = f"{seria}.xx"
            if entry["etykieta"]:
                text += f" — {names[entry['etykieta']]}"
            if seria == rec_series:
                text += "  ★ " + tr("(zalecana dla Twojej karty)")
                rec_index = self.combo_run.count()
            elif gpus and not self._series_supported(int(seria), rec):
                text += "  ⚠ " + tr("(nie obsługuje Twojej karty)")
            self.combo_run.addItem(text, seria)
        if rec_index < 0:
            # No card or no recommendation: the Production series, else the newest
            rec_index = next(
                (i for i, e in enumerate(run_versions.get("serie", []))
                 if e["etykieta"] == "production"), 0)
        self.combo_run.setCurrentIndex(rec_index)
        self.combo_run.blockSignals(False)
        self._fill_run_versions()

        # Info about the detected architecture next to the branch list
        # (proper names like Kepler/Fermi are passed through by tr() unchanged)
        info = []
        if rec["arch"]:
            info.append(tr("Architektura karty:") + f" {tr(rec['arch'])}")
        if not run_versions.get("online"):
            # Archive unreachable: the last fetched list, or the built-in one
            info.append(
                tr("lista z") + " " + self._date_pl(run_versions["z_pamieci"])
                + " — " + tr("brak połączenia")
                if run_versions.get("z_pamieci")
                else tr("(brak internetu — wersje zapasowe)"))
        self.lbl_run_warn.setText(" · ".join(info))
        _WrapHeight.fit(self.lbl_run_warn)

        # Driver update notice — reuses the data fetched above, no extra traffic
        self._update_notice(run_versions, rec)

        # Repository
        distro = self._state.get("distro")
        self._repo_pakiety = [str(rv.get("pakiet", "")) for rv in repo_versions
                              if rv.get("pakiet")]
        if repo_versions:
            # Series ceiling of the detected card (Legacy 470/390/340 or
            # Maxwell/Pascal/Volta ≤ 580) — repository entries above it get
            # the same warning the .run list already shows
            cap = int(rec["legacy"]) if rec["legacy"] else (rec["max_major"] or 0)
            if distro and distro.ubuntu_based and len(repo_versions) > 1:
                # Kubuntu / Mint: the user selects the driver series from the list
                self.lbl_repo_info.setText(tr("Dostępne wersje:"))
                self.combo_repo.setVisible(True)
                self.combo_repo.clear()
                # RTX 50xx runs ONLY on open modules, and the list carries
                # both variants (nvidia-driver-595 and -595-open). The open
                # checkbox above is forced on for such a card but does not
                # touch the package name, so the closed variant could still be
                # picked here — a driver that does not support the card. Mark
                # those and never preselect one; on older cards the condition
                # is false and the list looks exactly as before.
                blackwell = any(is_blackwell_or_newer(g.name, g.pci_id)
                                for g in gpus)
                # Secure Boot: only packages with Canonical-signed modules for
                # this kernel install (_ubuntu_signed_install stops the rest),
                # so the others are locked here instead of failing later
                # (615-open, Kubuntu 26.10, 2026-12-06). Off: every package
                # installs, the unsigned ones with DKMS — said beside them.
                # "podpisane" None (could not be told) changes nothing.
                sb = secure_boot_enabled()
                wybrano = False
                for rv in repo_versions:
                    pakiet = rv["pakiet"]
                    wersja = str(rv.get("wersja", ""))
                    # Full driver version next to the package name, the same
                    # way the .run branches and NVK show theirs — the series
                    # in the package name can differ from what is installed
                    # (transitional metapackages point at a newer driver)
                    pelna = re.match(r"\d+\.\d", wersja) is not None
                    label = (re.sub(r"\d+", lambda _: wersja, pakiet, count=1)
                             if pelna else pakiet)
                    # Card-support checks follow the version actually
                    # installed, falling back to the series in the name
                    m = re.search(r"\d+", wersja if pelna else pakiet)
                    zamkniety = blackwell and not pakiet.endswith("-open")
                    # Series older than the card's architecture: the repository
                    # still carries them (Ubuntu keeps nvidia-driver-550), but
                    # such a driver has never heard of the card
                    zastary = bool(rec["min_major"] and m
                                   and int(m.group(0)) < rec["min_major"])
                    # Version first: when the series predates the card, the
                    # module type is beside the point and both variants of the
                    # pair should give the same reason
                    bez_podpisu = rv.get("podpisane") is False
                    zablokowany = sb and bez_podpisu
                    if zastary:
                        label += "  ⚠ " + tr("(nie obsługuje Twojej karty)")
                    elif zamkniety:
                        label += "  ⚠ " + tr("(nie obsługuje RTX 50xx)")
                    elif zablokowany:
                        label += "  ⚠ " + tr("(bez podpisu Canonical)")
                    elif rv["zalecany"]:
                        label += " ★ " + tr("(zalecany)")
                    elif cap and m and int(m.group(0)) > cap:
                        label += "  ⚠ " + tr("(nie obsługuje Twojej karty)")
                    if bez_podpisu and not sb:
                        label += "  · DKMS"
                    self.combo_repo.addItem(label, pakiet)
                    if zablokowany:
                        idx = self.combo_repo.count() - 1
                        self.combo_repo.model().item(idx).setEnabled(False)
                        # the theme gives every widget one text colour, so a
                        # disabled entry looked like the rest — grey it here
                        # (mid grey reads on both the dark and light theme)
                        self.combo_repo.setItemData(
                            idx, QColor("#8a8a8a"), Qt.ItemDataRole.ForegroundRole)
                        self.combo_repo.setItemData(
                            idx,
                            tr("Secure Boot jest włączony, a dla tej serii nie ma"
                               " modułów jądra podpisanych przez Canonical — wybierz"
                               " inną albo wyłącz Secure Boot."),
                            Qt.ItemDataRole.ToolTipRole,
                        )
                    if rv["zalecany"] and not zamkniety and not zablokowany:
                        self.combo_repo.setCurrentIndex(self.combo_repo.count() - 1)
                        wybrano = True
                # ubuntu-drivers recommended a package that cannot go in here
                # (closed on a card that needs open, unsigned under Secure
                # Boot) or nothing — the first package on the list (newest)
                # that can, instead of leaving the locked one selected
                if not wybrano and (blackwell or sb):
                    for i in range(self.combo_repo.count()):
                        if not self.combo_repo.model().item(i).isEnabled():
                            continue
                        if blackwell and not str(
                                self.combo_repo.itemData(i)).endswith("-open"):
                            continue
                        self.combo_repo.setCurrentIndex(i)
                        break
            elif (
                distro and distro.family == "debian" and len(repo_versions) > 1
            ):
                # Plain Debian: package source selection. The Debian repo ends
                # at series 550, so for RTX 50xx the official NVIDIA repository
                # is recommended (and required). Series 550 is also no longer
                # maintained and carries known security issues (Debian wiki
                # NvidiaGraphicsDrivers, 2026-10), so every card the NVIDIA
                # repo supports (Turing+) gets it as the recommendation too.
                # Pre-Turing cards stay on the Debian repo: the NVIDIA repo
                # carries only 590+ branches, which dropped them.
                blackwell = any(is_blackwell_or_newer(g.name, g.pci_id) for g in gpus)
                turing = any(is_turing_or_newer(g.name, g.pci_id) for g in gpus)
                self.lbl_repo_info.setText(tr("Źródło pakietów:"))
                self.combo_repo.setVisible(True)
                self.combo_repo.clear()
                for rv in repo_versions:
                    src = rv.get("zrodlo", "debian")
                    if src == "nvidia":
                        label = (tr("Repozytorium NVIDIA")
                                 + f" — {rv['pakiet']} ({rv['wersja']})")
                        m = re.search(r"\b(\d{3})\b", str(rv.get("wersja", "")))
                        # Pre-Turing card (GTX 9xx/10xx, Titan V, older): the
                        # NVIDIA repo for Debian carries only 590+ branches
                        # (debian13, 2026-10-29: oldest 590.44.01, no 580 and
                        # no nvidia-driver-pinning-580), none of which drive
                        # such a card — the item is locked, not just marked.
                        # Also when the version is unknown (offline).
                        unsupported = bool(gpus) and not turing
                        if blackwell:
                            label += "  ★ " + tr("(wymagane dla RTX 50xx)")
                        elif unsupported or (cap and m and int(m.group(1)) > cap):
                            # NVIDIA repo carries only the newest series —
                            # too new for a series-capped card (e.g. Pascal)
                            label += "  ⚠ " + tr("(nie obsługuje Twojej karty)")
                        elif turing:
                            label += "  ★ " + tr("(zalecane)")
                    else:
                        label = (tr("Repozytorium Debiana")
                                 + f" — {rv['pakiet']} ({rv['wersja']})")
                        if blackwell:
                            label += "  ⚠ " + tr("(nie obsługuje RTX 50xx)")
                        elif turing:
                            label += "  ⚠ " + tr("(seria 550 bez poprawek bezpieczeństwa)")
                        else:
                            label += "  ★ " + tr("(zalecane)")
                    self.combo_repo.addItem(label, src)
                    if src == "nvidia" and bool(gpus) and not turing:
                        idx = self.combo_repo.count() - 1
                        self.combo_repo.model().item(idx).setEnabled(False)
                        self.combo_repo.setItemData(
                            idx,
                            tr("Repozytorium NVIDIA dla Debiana ma tylko sterowniki"
                               " 590 i nowsze, które nie obsługują już Twojej karty"
                               " — użyj Repozytorium Debiana albo metody .run"
                               " z zalecaną wersją."),
                            Qt.ItemDataRole.ToolTipRole,
                        )
                    # an unrecognized card counts as new (Turing+), like
                    # everywhere else in the program
                    if (src == "nvidia") == (turing or not gpus):
                        self.combo_repo.setCurrentIndex(self.combo_repo.count() - 1)
            else:
                rv = repo_versions[0]
                text = tr("Wykryta wersja:") + f" {rv['pakiet']} ({rv['wersja']})"
                # Series-capped card (Maxwell/Pascal/Volta ≤ 580): the arch /
                # fedora repository installs the newest driver, which dropped
                # such cards — steer to .run with the recommended version.
                # openSUSE excluded: the installer picks the right G0X
                # generation from the card itself, regardless of the newest
                # version shown here (_suse_generations).
                if rec["max_major"] and distro and distro.family != "suse":
                    m = re.search(r"\b(\d{3})\b", str(rv.get("wersja", "")))
                    if m and int(m.group(1)) > rec["max_major"]:
                        text += "\n⚠ " + tr(
                            "Sterownik z repozytorium nie obsługuje już Twojej"
                            " karty — użyj metody .run z zalecaną wersją."
                        )
                self.lbl_repo_info.setText(text)
        else:
            self.lbl_repo_info.setText(
                tr("Nie udało się wykryć wersji w repozytorium.")
            )

        # Old card: the latest driver from the repository won't support it
        if rec["legacy"]:
            self.lbl_repo_info.setText(
                self.lbl_repo_info.text()
                + "\n⚠ " + tr("Twoja karta wymaga gałęzi Legacy")
                + f" {rec['legacy']}.xx — "
                + tr("najnowszy sterownik z repozytorium może jej nie"
                     " obsługiwać. Najbezpieczniejsza jest metoda .run"
                     " z zalecaną wersją.")
            )

    @staticmethod
    def _date_pl(iso: str) -> str:
        """2026-11-20 → 20.11.2026 (anything else unchanged)."""
        parts = iso.split("-")
        return ".".join(reversed(parts)) if len(parts) == 3 else iso

    @staticmethod
    def _series_supported(major: int, rec: dict) -> bool:
        """Whether the card works with a driver series (architecture limits)."""
        if rec["legacy"]:
            # Old card: only its legacy series (newer ones dropped it)
            return major <= int(rec["legacy"])
        if rec["min_major"] and major < rec["min_major"]:
            return False   # series older than the card's architecture
        if rec["max_major"] and major > rec["max_major"]:
            return False   # Maxwell/Pascal/Volta: branches after 580 dropped them
        return True

    def _recommended_series(self, run_versions: dict, rec: dict,
                            have_card: bool) -> str:
        """Series to star: the card's legacy branch, its capped branch,
        or Production — the newest supported series when NVIDIA's labels
        are missing. "" without a detected card."""
        if not have_card:
            return ""
        serie = run_versions.get("serie", [])
        present = {e["seria"] for e in serie}
        if rec["legacy"]:
            return rec["legacy"] if rec["legacy"] in present else ""
        if rec["max_major"] and str(rec["max_major"]) in present:
            return str(rec["max_major"])
        prod = next((e["seria"] for e in serie if e["etykieta"] == "production"), "")
        if prod and self._series_supported(int(prod), rec):
            return prod
        return next((e["seria"] for e in serie
                     if e["etykieta"] != "beta"
                     and self._series_supported(int(e["seria"]), rec)), "")

    def _run_ver_width(self, texts: list[str]) -> int:
        """Minimum width of the version list: its longest entry, but never
        less than a typical one ("620.85.02  (najnowsza)"), so filling the
        list does not widen the window. Measured rather than left to
        AdjustToContents — the theme's padding and arrow cut "(najnowsza)"
        short."""
        fm = self.combo_run_ver.fontMetrics()
        samples = [f"000.000.00  ({tr('najnowsza')})", f"000.000.00  ({tr('Beta')})"]
        return max(fm.horizontalAdvance(t) for t in samples + texts) + 60

    def _fill_run_versions(self) -> None:
        """Fills the version list of the selected series (newest first)."""
        seria = self.combo_run.currentData() or ""
        entry = next((e for e in getattr(self, "_run_versions", {}).get("serie", [])
                      if e["seria"] == seria), None)
        beta = getattr(self, "_run_versions", {}).get("beta")
        self.combo_run_ver.blockSignals(True)
        self.combo_run_ver.clear()
        for i, ver in enumerate(entry["wersje"] if entry else []):
            text = ver
            if ver == beta:
                text += f"  ({tr('Beta')})"
            elif i == 0:
                text += f"  ({tr('najnowsza')})"
            self.combo_run_ver.addItem(text, ver)
        self.combo_run_ver.blockSignals(False)
        self.combo_run_ver.setMinimumWidth(self._run_ver_width(
            [self.combo_run_ver.itemText(i) for i in range(self.combo_run_ver.count())]))
        self.combo_run_ver.setEnabled(self.rb_run.isChecked() and bool(entry))
        self._update_open_checkbox()

    def _update_notice(self, run_versions: dict, rec: dict) -> None:
        """Shows a notice when a newer driver suitable for the card is available.

        Applies only to the installed proprietary / open-kernel driver — with
        nouveau/NVK updates arrive with the system (Mesa/kernel), and without
        a fresh archive list the versions are not facts. The comparison
        target respects the card's architecture: the newest release of the
        recommended series (Production, the card's Legacy branch, or 580.xx
        for Maxwell/Pascal/Volta) — never a branch that dropped the card.
        """
        driver = self._state.get("driver", {})
        installed = driver.get("wersja", "")
        self.lbl_update.setVisible(False)
        if (driver.get("typ") not in ("proprietary", "open-kernel")
                or not installed or not run_versions.get("online")):
            return
        seria = self._recommended_series(run_versions, rec, True)
        target = next((e["wersje"][0] for e in run_versions.get("serie", [])
                       if e["seria"] == seria), "")
        if target and nvidia_versions.is_newer(target, installed):
            self.lbl_update.setText(
                f"⬆ <b>{tr('Dostępna nowsza wersja sterownika:')} {target}</b>"
                f" ({tr('zainstalowana:')} {installed})"
            )
            self.lbl_update.setVisible(True)

    # ------------------------------------------------------ option logic
    def _update_method_widgets(self) -> None:
        """Enables/disables widgets depending on the selected installation method."""
        self.combo_run.setEnabled(self.rb_run.isChecked())
        self.combo_run_ver.setEnabled(self.rb_run.isChecked()
                                      and self.combo_run_ver.count() > 0)
        self.combo_repo.setEnabled(self.rb_repo.isChecked())

        # Highlight the frame of the selected method (the QSS reads the property)
        for frame, rb in (
            (self._frame_repo, self.rb_repo),
            (self._frame_run, self.rb_run),
            (self._frame_nvk, self.rb_nvk),
        ):
            frame.setProperty("selected", rb.isChecked())
            # Force the style to be re-applied after the property changes
            frame.style().unpolish(frame)
            frame.style().polish(frame)

        self._update_open_checkbox()

    def _update_open_checkbox(self) -> None:
        """Availability rules for open kernel modules for the current method."""
        gpus = self._state.get("gpus", [])
        distro = self._state.get("distro")
        turing = any(is_turing_or_newer(g.name, g.pci_id) for g in gpus)

        if self.rb_nvk.isChecked():
            # NVK is open by itself — the checkbox doesn't apply
            self.chk_open.setEnabled(False)
            self.chk_open.setToolTip(tr("NVK jest w całości open source."))
            return
        if any(is_blackwell_or_newer(g.name, g.pci_id) for g in gpus):
            # Blackwell (RTX 50xx+) works only with open modules —
            # proprietary modules don't support these cards, so we force the choice
            self.chk_open.setEnabled(False)
            self.chk_open.setChecked(True)
            self.chk_open.setToolTip(
                tr("Karty RTX 50xx i nowsze działają wyłącznie z otwartymi"
                   " modułami jądra — wybór jest wymuszony.")
            )
            return
        if not turing and gpus:
            self.chk_open.setEnabled(False)
            self.chk_open.setChecked(False)
            self.chk_open.setToolTip(
                tr("Otwarte moduły wymagają karty RTX 20xx lub nowszej.")
            )
            return
        plain_debian_repo = (
            self.rb_repo.isChecked()
            and distro is not None
            and distro.family == "debian"
            and not distro.ubuntu_based
        )
        if plain_debian_repo and self.combo_repo.currentData() != "nvidia":
            # The Debian repository has no simple open variant —
            # only the official NVIDIA repository has it (nvidia-open)
            self.chk_open.setEnabled(False)
            self.chk_open.setChecked(False)
            self.chk_open.setToolTip(
                tr("Repozytorium Debiana nie oferuje wariantu open — wybierz"
                   " źródło Repozytorium NVIDIA albo metodę .run.")
            )
            return
        if plain_debian_repo:
            # ...and the NVIDIA repository has only the open one: its
            # cuda-drivers and nvidia-driver both pull nvidia-open /
            # nvidia-kernel-open-dkms (debian13, 2026-10-29), so an unticked
            # box still installed open modules. Locked on, honestly.
            self.chk_open.setEnabled(False)
            self.chk_open.setChecked(True)
            self.chk_open.setToolTip(
                tr("Repozytorium NVIDIA dla Debiana instaluje wyłącznie otwarte"
                   " moduły — zamknięte daje Repozytorium Debiana albo metoda .run.")
            )
            return
        if self.rb_run.isChecked():
            # Old branches (Legacy < 515) have no open modules
            ver = self.combo_run_ver.currentData() or ""
            if ver and not nvidia_versions.open_module_flag(ver):
                self.chk_open.setEnabled(False)
                self.chk_open.setChecked(False)
                self.chk_open.setToolTip(
                    tr("Ta wersja sterownika nie obsługuje modułów otwartych.")
                )
                return
        # Coming back from a branch that forced the box off (Debian repo
        # source, a Legacy .run, NVK): restore the card's default instead of
        # leaving the forced "off"
        if not self.chk_open.isEnabled():
            self.chk_open.setChecked(turing or not gpus)
        self.chk_open.setEnabled(True)
        self.chk_open.setToolTip("")

    def _nvk_needs_backports(self) -> bool:
        """Whether NVK requires backports: plain Debian + an RTX 50xx card.

        Stable Debian has too old a kernel (nouveau without GB20x), Mesa < 25.2
        (NVK without Blackwell) and firmware without GSP r570.
        """
        distro = self._state.get("distro")
        gpus = self._state.get("gpus", [])
        return bool(
            distro
            and distro.family == "debian"
            and not distro.ubuntu_based
            and any(is_blackwell_or_newer(g.name, g.pci_id) for g in gpus)
        )

    def _on_snapshot_toggled(self, checked: bool) -> None:
        """Persists the snapshot choice so it survives program restarts."""
        self._cfg["snapshot"] = bool(checked)
        config.save_config(self._cfg)

    def _selected_method(self) -> str:
        if self.rb_nvk.isChecked():
            return "nvk"
        if self.rb_run.isChecked():
            return "run"
        return "repo"

    # ------------------------------------------------------ installation
    def _start_install(self) -> None:
        """Confirmation and launch of the fully automatic installation."""
        distro = self._state.get("distro")
        if not distro or not distro.supported:
            return
        method = self._selected_method()

        gpus = self._state.get("gpus", [])
        opts = InstallOptions(method=method, distro=distro,
                              open_modules=self.chk_open.isChecked(),
                              boot_report=bool(self._cfg.get("boot_report", False)),
                              snapshot=(self.chk_snapshot.isVisible()
                                        and self.chk_snapshot.isChecked()),
                              gpu_name=(gpus[0].name if gpus else ""),
                              gpu_pci_id=(gpus[0].pci_id if gpus else ""))
        opis = {
            "nvk": tr("NVK — sterownik open source (Mesa)"),
            "repo": tr("Repozytorium dystrybucji (zalecane)"),
            "run": tr("Plik .run z serwerów NVIDIA"),
        }[method]

        if method == "nvk" and self._nvk_needs_backports():
            opts.use_backports = True
            opis += "\n\n" + tr(
                "Karta RTX 50xx: jądro, Mesa i firmware zostaną"
                " zainstalowane z oficjalnych backportów Debiana."
            )
        elif method == "run":
            opts.run_version = self.combo_run_ver.currentData() or ""
            if not opts.run_version:
                QMessageBox.warning(
                    self, tr("Brak wersji"),
                    tr("Nie wybrano wersji sterownika do pobrania."),
                )
                return
            opis += f" ({opts.run_version})"
            # Warning for old Legacy branches — 470 included: NVIDIA stopped
            # supporting it in 2024, so current kernels are beyond its reach
            try:
                if int(opts.run_version.split(".")[0]) <= 470:
                    opis += "\n\n⚠ " + tr(
                        "Gałęzie Legacy (470 i starsze) nie są już wspierane przez"
                        " NVIDIĘ i mogą nie zbudować się na nowych jądrach."
                    )
            except ValueError:
                pass
            # Debian family without i386: the driver's 32-bit libraries need
            # the architecture (see _DEBIAN_RUN_LIB32) — the user decides
            if distro.family == "debian" and is_linux() and not dpkg_has_i386():
                odp32 = QMessageBox.question(
                    self, tr("Biblioteki 32-bit"),
                    tr("W systemie nie jest włączona architektura i386, więc"
                       " sterownik nie zainstaluje swoich bibliotek 32-bit."
                       " Bez nich gry 32-bit (część gier w Steamie, Wine,"
                       " Proton) nie skorzystają z karty NVIDIA.\n\nWłączyć"
                       " architekturę i386 i zainstalować biblioteki 32-bit?"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
                )
                opts.enable_i386 = odp32 == QMessageBox.Yes
                if opts.enable_i386:
                    opis += "\n" + tr("Z bibliotekami 32-bit (architektura i386).")
        elif method == "repo" and distro.ubuntu_based and not self.combo_repo.isVisible():
            # No list to choose from: one detected package goes in as it is;
            # none (yet) stops here instead of the plan's nvidia-driver-580
            if self._repo_pakiety is None:
                QMessageBox.information(
                    self, tr("Wykrywanie pakietów"),
                    tr("Lista sterowników z repozytorium jeszcze się wczytuje"
                       " — spróbuj ponownie za chwilę."))
                return
            if not self._repo_pakiety:
                QMessageBox.warning(
                    self, tr("Brak pakietu sterownika"),
                    tr("Nie udało się wykryć pakietu sterownika w repozytorium."
                       " Odśwież listę pakietów (sudo apt update) i sprawdź"
                       " połączenie z internetem, a potem uruchom program"
                       " ponownie."))
                return
            opts.repo_package = self._repo_pakiety[0]
            opis += f" ({opts.repo_package})"
        elif method == "repo" and self.combo_repo.isVisible():
            data = self.combo_repo.currentData() or ""
            if distro.ubuntu_based:
                opts.repo_package = data
                if data:
                    opis += f" ({data})"
            else:
                # Plain Debian — the list selects the package source
                opts.repo_source = data or "debian"
                if opts.repo_source == "nvidia":
                    opis += " — " + tr("oficjalne repozytorium NVIDIA")
                else:
                    opis += " — " + tr("repozytorium Debiana")
                    gpus = self._state.get("gpus", [])
                    if any(is_blackwell_or_newer(g.name, g.pci_id) for g in gpus):
                        opis += "\n\n⚠ " + tr(
                            "Sterownik z repozytorium Debiana (seria 550) nie"
                            " obsługuje kart RTX 50xx — wybierz Repozytorium"
                            " NVIDIA."
                        )

        # One simple question — everything after that happens automatically
        pytanie = (
            tr("Wybrana metoda:") + f"\n{opis}\n\n"
            + (tr("Przed instalacją zostanie utworzona migawka systemu"
                  " (Timeshift).") + "\n\n" if opts.snapshot else "")
            + tr("Instalacja jest w pełni automatyczna. System poprosi raz"
                 " o hasło administratora, a po zakończeniu zalecany jest"
                 " restart komputera.")
            + "\n\n" + tr("Rozpocząć instalację?")
        )
        odp = QMessageBox.question(
            self, tr("Potwierdzenie instalacji"), pytanie,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
        )
        if odp != QMessageBox.Yes:
            return

        # Secure Boot: the driver module must be signed by a key the firmware
        # trusts. On plain Debian the program enrolls the DKMS key the way the
        # Debian wiki describes (mokutil --import, confirmed at the next boot),
        # on plain Fedora the way RPM Fusion does (akmods key for the
        # repository); elsewhere it only says so honestly before anything is
        # changed.
        def nazwa_klucza(tekst: str) -> str:
            return tekst.replace("DKMS", "akmods") if akmods_key_applies(opts) else tekst

        # Ubuntu family, .run: Ubuntu's MOK, only with its tools in place
        # (Pop!_OS 24.04 has no mokutil — the warning stays there)
        own_key = mok_enrollment_applies(opts) and (
            not ubuntu_run_signing_applies(opts) or ubuntu_mok_tools())
        if method != "nvk" and secure_boot_enabled():
            mok_state = mok_state_for(opts) if own_key else ""
            if mok_state == "enrolled":
                # the firmware already trusts the DKMS key (enrolled earlier,
                # e.g. from Diagnostics before Secure Boot was turned on):
                # modules DKMS signs will load — nothing to ask or enroll
                pass
            elif mok_state == "pending":
                QMessageBox.information(
                    self, tr("Secure Boot jest włączony"),
                    nazwa_klucza(tr("Klucz DKMS czeka już na potwierdzenie. Po instalacji"
                                    " i restarcie zatwierdź go na niebieskim ekranie"
                                    " MokManager hasłem ustalonym przy zgłoszeniu.")),
                )
            elif own_key:
                opts.mok_password_hash = ask_mok_password(self, nazwa_klucza(tr(
                    "Secure Boot jest włączony. Sterownik zostanie podpisany kluczem"
                    " DKMS, a program zgłosi ten klucz do zaufanych (MOK).\n\n"
                    "Ustal teraz hasło jednorazowe (min. 8 znaków, tylko litery"
                    " i cyfry). Po restarcie pojawi się niebieski ekran MokManager"
                    " — tam wpiszesz to hasło jeden raz, żeby potwierdzić klucz."
                    " Zapisz je sobie: MokManager ma układ klawiatury US.")))
                if not opts.mok_password_hash:
                    return
            elif ubuntu_signed_applies(opts):
                odp = QMessageBox.information(
                    self, tr("Secure Boot jest włączony"),
                    tr("Sterownik zostanie zainstalowany z gotowymi modułami jądra"
                       " podpisanymi przez Canonical — tak, jak zaleca Ubuntu przy"
                       " Secure Boot. Nie trzeba zgłaszać żadnego klucza ani"
                       " wpisywać hasła po restarcie. Moduł zbudowany przez DKMS"
                       " (jeśli jest) zostanie usunięty."),
                    QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Ok,
                )
                if odp != QMessageBox.Ok:
                    return
                opts.ubuntu_signed_modules = True
            elif not module_signatures_enforced():
                # CachyOS + sbctl, 11.11.2026: Secure Boot guards only the
                # boot chain, the kernel loads unsigned modules — repository
                # and .run drivers both worked. Decided by the kernel's own
                # state, not the distribution name.
                odp = QMessageBox.information(
                    self, tr("Secure Boot jest włączony"),
                    tr("Jądro tego systemu nie wymaga podpisanych modułów"
                       " (Secure Boot pilnuje tu tylko startu systemu), więc"
                       " sterownik załaduje się normalnie. Nie trzeba zgłaszać"
                       " żadnego klucza."),
                    QMessageBox.Ok | QMessageBox.Cancel, QMessageBox.Ok,
                )
                if odp != QMessageBox.Ok:
                    return
            elif not suse_signed_kmp_applies(opts):
                odp = QMessageBox.warning(
                    self, tr("Secure Boot jest włączony"),
                    tr("Na tej dystrybucji program nie zgłasza jeszcze klucza"
                       " modułu do Secure Boot. Moduł nvidia może nie zostać"
                       " załadowany po restarcie (obraz na procesorze albo"
                       " czarny ekran). Wyłączenie Secure Boot w UEFI cofa"
                       " ten problem.") + "\n\n" + tr("Kontynuować mimo to?"),
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
                )
                if odp != QMessageBox.Yes:
                    return

        # Secure Boot OFF on plain Debian: a driver built and signed by DKMS
        # works now, but turning Secure Boot on later (by hand, or a BIOS
        # update / reset) leaves the module rejected and nouveau blocked — a
        # black screen, with this program not even running to say why
        # (Debian 13, 2026-10-31). The Debian wiki enrolls the DKMS key BEFORE
        # Secure Boot is switched on, so the user is offered exactly that,
        # in the same installation; declining only leaves a reminder.
        self._mok_reminder = False
        self._mok_reminder_akmods = akmods_key_applies(opts)
        if (method != "nvk" and not opts.mok_password_hash
                and not secure_boot_enabled() and mok_enrollment_applies(opts)
                and not ubuntu_run_signing_applies(opts)
                and is_linux() and os.path.isdir("/sys/firmware/efi")
                and which("mokutil")
                and mok_state_for(opts) in ("", "not_enrolled")):
            if distro.family == "fedora":
                zapas = tr("Secure Boot jest teraz wyłączony, więc sterownik zadziała"
                           " od razu. Jeśli jednak kiedyś zostanie włączony (ręcznie"
                           " albo przez aktualizację lub reset BIOS-u), system uruchomi"
                           " się z czarnym ekranem — chyba że klucz sterownika będzie"
                           " wcześniej zgłoszony do zaufanych (MOK).\n\nZgłosić klucz"
                           " teraz? To jedno hasło jednorazowe i jeden niebieski ekran"
                           " po restarcie.")
            else:
                zapas = tr("Secure Boot jest teraz wyłączony, więc sterownik zadziała"
                           " od razu. Jeśli jednak kiedyś zostanie włączony (ręcznie"
                           " albo przez aktualizację lub reset BIOS-u), system uruchomi"
                           " się z czarnym ekranem — chyba że klucz sterownika będzie"
                           " wcześniej zgłoszony do zaufanych (MOK), jak zaleca wiki"
                           " Debiana.\n\nZgłosić klucz teraz? To jedno hasło"
                           " jednorazowe i jeden niebieski ekran po restarcie.")
            odp = QMessageBox.question(
                self, tr("Secure Boot — zgłosić klucz na zapas?"), zapas,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes,
            )
            if odp == QMessageBox.Yes:
                opts.mok_password_hash = ask_mok_password(self, tr(
                    "Ustal hasło jednorazowe (min. 8 znaków, tylko litery"
                    " i cyfry). Po restarcie pojawi się niebieski ekran"
                    " MokManager — tam wpiszesz to hasło jeden raz, żeby"
                    " potwierdzić klucz. Zapisz je sobie: MokManager ma"
                    " układ klawiatury US."))
            self._mok_reminder = not opts.mok_password_hash

        # Without pkexec (e.g. Debian without the pkexec package) the GUI
        # collects the password, and the installation falls back to sudo -S
        sudo_pw = ""
        if is_linux() and not which("pkexec"):
            if not which("sudo"):
                QMessageBox.critical(
                    self, tr("Brak uprawnień"),
                    tr("W systemie nie ma ani pkexec, ani sudo. Zainstaluj"
                       " pakiet pkexec (polkit) i spróbuj ponownie."),
                )
                return
            sudo_pw = ask_sudo_password(self, tr(
                "W systemie nie ma pkexec — podaj hasło administratora"
                " (sudo), aby przeprowadzić instalację:"))
            if not sudo_pw:
                return

        # Lock the UI for the duration of the installation
        self.btn_install.setEnabled(False)
        self.log.clear()
        self.progress.setValue(0)
        self.lbl_step.setText(tr("Przygotowywanie instalacji..."))

        self._install_thread = InstallThread(opts, sudo_pw, self)
        self._install_thread.sig_log.connect(self._on_log)
        self._install_thread.sig_step.connect(self._on_step)
        self._install_thread.sig_download.connect(self._on_download)
        self._install_thread.sig_finished.connect(self._on_finished)
        self._install_thread.start()
        self.sig_install_running.emit(True)

    def is_installing(self) -> bool:
        """Whether an installation is running right now (the window must not close)."""
        return self._install_thread is not None and self._install_thread.isRunning()

    def _on_log(self, line: str) -> None:
        self.log.append(line)
        # Auto-scroll to the newest line
        sb = self.log.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_step(self, idx: int, total: int, label: str) -> None:
        self.lbl_step.setText(f"{tr('Krok')} {idx}/{total}: {_tr_step(label)}")
        self.progress.setValue(int(idx * 100 / max(total, 1)))

    def _on_download(self, percent: int) -> None:
        self.lbl_step.setText(tr("Pobieranie sterownika...") + f" {percent}%")
        # The download is shown in the first half of the bar, before the script
        self.progress.setValue(percent // 2)

    def _on_finished(self, ok: bool, message: str) -> None:
        self.btn_install.setEnabled(True)
        self.sig_install_running.emit(False)
        self.sig_system_changed.emit()
        if ok:
            self.progress.setValue(100)
            self.lbl_step.setText(tr("Instalacja zakończona pomyślnie."))
            if getattr(self._install_thread, "mok_pending", False):
                # Skipping MokManager with Secure Boot on leaves the module
                # rejected and nouveau blacklisted — a black screen, not a
                # desktop "without the driver" (Debian 13, 2026-10-31). With
                # Secure Boot off (the "spare" key) nothing breaks yet.
                if secure_boot_enabled():
                    tekst = mokmanager_steps() + "\n\n" + tr(
                        "Jeśli ten ekran minie, klucz nie zostanie zaufany i moduł"
                        " nvidia się nie załaduje — zobaczysz czarny ekran albo"
                        " pulpit bez przyspieszenia grafiki. Wtedy wyłącz Secure"
                        " Boot w UEFI, uruchom system, zgłoś klucz ponownie"
                        " w Diagnostyce i po potwierdzeniu włącz Secure Boot.")
                else:
                    tekst = mokmanager_steps() + "\n\n" + tr(
                        "Jeśli ten ekran minie, nic się nie zepsuje — Secure Boot"
                        " jest wyłączony, więc sterownik działa. Klucz trzeba"
                        " wtedy zgłosić ponownie w Diagnostyce.") + "\n\n" + tr(
                        "Secure Boot możesz włączyć w UEFI dopiero po"
                        " potwierdzeniu klucza.")
                QMessageBox.information(
                    self, tr("Secure Boot — co zrobić po restarcie"), tekst)
            elif getattr(self, "_mok_reminder", False):
                QMessageBox.information(
                    self, tr("Secure Boot — zanim go włączysz"),
                    tr("Klucz sterownika nie jest zgłoszony. Zanim kiedykolwiek"
                       " włączysz Secure Boot w UEFI, otwórz w programie"
                       " Diagnostykę i kliknij „Zgłoś klucz DKMS (Secure"
                       " Boot)...” — inaczej system uruchomi się z czarnym"
                       " ekranem.").replace(
                           "DKMS", "akmods" if self._mok_reminder_akmods else "DKMS"),
                )
            odp = QMessageBox.question(
                self, tr("Sukces"),
                tr("Sterownik został zainstalowany. Aby zmiany zadziałały,"
                   " uruchom komputer ponownie.")
                + "\n\n" + tr("Uruchomić ponownie teraz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if odp == QMessageBox.Yes:
                # system_env(): from the release binary systemctl must load the
                # SYSTEM libraries, not the ones bundled by PyInstaller
                subprocess.Popen(["systemctl", "reboot"], env=system_env())
        else:
            self.lbl_step.setText(tr("Instalacja nie powiodła się."))
            ratunek = ""
            if getattr(self._install_thread, "nouveau_restored", False):
                # nv_rescue in the script: the old driver was already gone
                ratunek = "\n\n" + tr(
                    "Sterownik NVIDIA nie jest zainstalowany — blokada"
                    " nouveau została zdjęta, system uruchomi się na"
                    " sterowniku nouveau.") + " " + tr(
                    "Możesz spróbować ponownie albo wybrać inną metodę.")
            QMessageBox.critical(
                self, tr("Błąd instalacji"),
                (message or tr("Nieznany błąd.")) + ratunek
                + "\n\n" + tr("Pełny log znajdziesz w zakładce Historia."),
            )
            if getattr(self._install_thread, "mok_pending", False):
                # The key went in BEFORE the step that failed (enrolled first
                # since 2026-11-05/08), so the blue screen comes at the next
                # boot all the same — unannounced it looks like a fault, and
                # skipped it means asking for the key again (audit 1.2.0, D2)
                QMessageBox.information(
                    self, tr("Secure Boot — co zrobić po restarcie"),
                    tr("Klucz sterownika został zgłoszony, zanim instalacja się"
                       " przerwała, więc niebieski ekran MokManager i tak pojawi"
                       " się przy najbliższym restarcie. Zatwierdź klucz — przyda"
                       " się przy ponownej instalacji.") + "\n\n"
                    + mokmanager_steps())
