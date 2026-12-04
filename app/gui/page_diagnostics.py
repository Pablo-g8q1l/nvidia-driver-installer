# -*- coding: utf-8 -*-
"""Diagnostics page — system checks and saving the report to a file."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

import subprocess

from app.core.diagnostics import (
    CheckResult, build_report, mok_enroll_key, mok_enroll_offered, run_diagnostics,
)
from app.core.distro import detect_distro
from app.core.installer import MokEnrollThread
from app.core.utils import secure_boot_enabled, system_env, which
from app.gui.dialogs import ask_mok_password, ask_sudo_password, mokmanager_steps
from app.i18n import tr

# Colors and labels for the check statuses
_STATUS_STYLE = {
    "ok": ("OK", QColor("#76b900")),
    "uwaga": ("UWAGA", QColor("#ff9800")),
    "blad": ("BŁĄD", QColor("#f44336")),
    "info": ("INFO", QColor("#2196f3")),
}


class DiagThread(QThread):
    """Runs the diagnostic checks in the background so as not to block the GUI."""

    sig_done = Signal(list, bool)  # results, offer DKMS key enrollment?

    def run(self):  # noqa: D102
        results = run_diagnostics()
        self.sig_done.emit(results, mok_enroll_offered(detect_distro()))


class DiagnosticsPage(QWidget):
    """A list of checks with statuses and a detailed error report."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._results: list[CheckResult] = []
        self._thread: DiagThread | None = None
        self._mok_thread: MokEnrollThread | None = None
        # set by the main window from InstallPage.sig_install_running
        self._install_running = False
        # from the click to sig_finished — a flag, not _mok_thread.isRunning():
        # the thread object is kept alive (dropping it while run() returns
        # would destroy a running QThread)
        self._enrolling = False
        self._build_ui()

    def set_install_running(self, running: bool) -> None:
        """An installation runs: no key enrollment meanwhile.

        Both run a root script; enrolling during an installation raced its
        own enrollment step and the package manager (audit 1.2.0, D6).
        """
        self._install_running = running
        self._refresh_mok_button()

    def is_enrolling(self) -> bool:
        """Whether the key-enrollment root script runs right now."""
        return self._enrolling

    def _refresh_mok_button(self) -> None:
        self.btn_mok.setEnabled(not self._install_running and not self.is_enrolling())
        self.btn_mok.setToolTip(
            tr("Trwa instalacja sterownika — zgłoszenie klucza będzie możliwe"
               " po jej zakończeniu.") if self._install_running else "")

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        info = QLabel(
            tr("Diagnostyka sprawdza stan sterownika, Secure Boot, nagłówki"
               " jądra, DKMS i logi. Uruchom ją, gdy coś nie działa.")
        )
        info.setObjectName("dim")
        info.setWordWrap(True)
        layout.addWidget(info)

        btn_row = QHBoxLayout()
        self.btn_run = QPushButton(tr("Uruchom diagnostykę"))
        self.btn_run.setObjectName("primary")
        self.btn_run.clicked.connect(self._start)
        btn_row.addWidget(self.btn_run)
        self.btn_save = QPushButton(tr("Zapisz raport..."))
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self._save_report)
        btn_row.addWidget(self.btn_save)
        # Debian: the DKMS key is enrolled BEFORE Secure Boot is switched on
        # (wiki.debian.org/SecureBoot) — shown only when it is not enrolled
        self.btn_mok = QPushButton(tr("Zgłoś klucz DKMS (Secure Boot)..."))
        self.btn_mok.setVisible(False)
        self.btn_mok.clicked.connect(self._enroll_mok)
        btn_row.addWidget(self.btn_mok)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Kontrola"), tr("Status"), tr("Szczegóły")])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 200)
        self.tree.setColumnWidth(1, 80)
        self.tree.setWordWrap(True)
        layout.addWidget(self.tree, stretch=1)

        self.lbl_summary = QLabel("")
        layout.addWidget(self.lbl_summary)

    def _start(self) -> None:
        self.btn_run.setEnabled(False)
        self.lbl_summary.setText(tr("Trwa sprawdzanie systemu..."))
        self._thread = DiagThread(self)
        self._thread.sig_done.connect(self._on_done)
        self._thread.start()

    def _on_done(self, results: list, mok_offer: bool = False) -> None:
        self._results = results
        self.btn_mok.setVisible(mok_offer)
        self._refresh_mok_button()
        if mok_offer:
            tekst = tr("Zgłoś klucz DKMS (Secure Boot)...")
            if mok_enroll_key(detect_distro()) == "akmods":
                tekst = tekst.replace("DKMS", "akmods")
            self.btn_mok.setText(tekst)
        self.btn_run.setEnabled(True)
        self.btn_save.setEnabled(True)
        self.tree.clear()
        for r in results:
            label, color = _STATUS_STYLE.get(r.status, ("?", QColor("gray")))
            item = QTreeWidgetItem([r.kategoria, tr(label), r.opis])
            item.setForeground(1, color)
            item.setToolTip(2, r.opis)
            self.tree.addTopLevelItem(item)

        bledy = sum(1 for r in results if r.status == "blad")
        uwagi = sum(1 for r in results if r.status == "uwaga")
        if bledy:
            self.lbl_summary.setText(
                f"❌ {tr('Wykryto problemy:')} {bledy} {tr('błędów')},"
                f" {uwagi} {tr('ostrzeżeń')}"
            )
        elif uwagi:
            self.lbl_summary.setText(
                f"⚠ {tr('System działa, ale jest')} {uwagi} {tr('ostrzeżeń')}"
            )
        else:
            self.lbl_summary.setText("✅ " + tr("Wszystkie kontrole zakończone pomyślnie"))

    def _save_report(self) -> None:
        """Saves the full text report to a location chosen by the user."""
        if not self._results:
            return
        domyslna = str(Path.home() / "raport-nvidia.txt")
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Zapisz raport diagnostyczny"), domyslna,
            tr("Pliki tekstowe (*.txt)"),
        )
        if not path:
            return
        try:
            Path(path).write_text(build_report(self._results), encoding="utf-8")
            QMessageBox.information(
                self, tr("Zapisano"), tr("Raport zapisany w:") + f"\n{path}"
            )
        except OSError as e:
            QMessageBox.critical(
                self, tr("Błąd zapisu"), tr("Nie udało się zapisać raportu:") + f"\n{e}"
            )

    def _enroll_mok(self) -> None:
        """Enrolls the DKMS key as the Debian wiki does — before Secure Boot is on."""
        if self._install_running or self.is_enrolling():
            return  # the button is disabled; a queued click must not slip through
        distro = detect_distro()
        key = mok_enroll_key(distro)
        if distro.family == "fedora":
            intro = tr(
                "Program zgłosi klucz sterownika do zaufanych (MOK) — tak, jak"
                " opisuje RPM Fusion. Moduł bez podpisu zostanie przebudowany."
                " Bez tego przy włączonym Secure Boot sterownik się nie"
                " załaduje.\n\n"
                "Ustal teraz hasło jednorazowe (min. 8 znaków, tylko litery i cyfry)."
                " Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz"
                " to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie:"
                " MokManager ma układ klawiatury US.")
        else:
            intro = tr(
                "Sterownik jest podpisany kluczem DKMS, ale firmware jeszcze go nie"
                " zna. Program zgłosi ten klucz do zaufanych (MOK) — tak, jak opisuje"
                " wiki Debiana. Zrób to, ZANIM włączysz Secure Boot w UEFI; inaczej"
                " sterownik się nie załaduje.\n\n"
                "Ustal teraz hasło jednorazowe (min. 8 znaków, tylko litery i cyfry)."
                " Po restarcie pojawi się niebieski ekran MokManager — tam wpiszesz"
                " to hasło jeden raz, żeby potwierdzić klucz. Zapisz je sobie:"
                " MokManager ma układ klawiatury US.")
        haslo = ask_mok_password(self, intro)
        if not haslo:
            return
        sudo_pw = ""
        if not which("pkexec"):
            if not which("sudo"):
                QMessageBox.critical(
                    self, tr("Brak uprawnień"),
                    tr("W systemie nie ma ani pkexec, ani sudo. Zainstaluj"
                       " pakiet pkexec (polkit) i spróbuj ponownie."))
                return
            sudo_pw = ask_sudo_password(self, tr(
                "W systemie nie ma pkexec — podaj hasło administratora"
                " (sudo), aby zgłosić klucz:"))
            if not sudo_pw:
                return
        self._enrolling = True
        self._refresh_mok_button()
        self.lbl_summary.setText(tr("Zgłaszanie klucza DKMS..."))
        self._mok_thread = MokEnrollThread(
            haslo, sudo_pw, self, akmods=key == "akmods",
            # any installed kernel: a pulled newer kernel may be the only one
            # with a module (Debian 13 from an old image, 2026-11-08)
            any_kernel=distro.family in ("fedora", "debian"),
            # Ubuntu family: the MOK from shim-signed, not Debian's DKMS key
            ubuntu=distro.ubuntu_based)
        self._mok_thread.sig_finished.connect(self._on_mok_done)
        self._mok_thread.start()

    def _on_mok_done(self, ok: bool, err: str, pending: bool) -> None:
        self._enrolling = False
        self._refresh_mok_button()
        if not ok:
            self.lbl_summary.setText(tr("Zgłoszenie klucza nie powiodło się."))
            QMessageBox.critical(self, tr("Błąd"), err or tr("Nieznany błąd."))
            return
        self.btn_mok.setVisible(False)
        tekst = mokmanager_steps() if pending else tr(
            "Klucz DKMS jest już zgłoszony albo czeka na potwierdzenie.")
        if not secure_boot_enabled():
            tekst += "\n\n" + tr(
                "Dopiero po potwierdzeniu klucza włącz Secure Boot w UEFI."
                " Jeśli ekran MokManager minie, zgłoś klucz ponownie.")
        QMessageBox.information(self, tr("Secure Boot — co zrobić po restarcie"), tekst)
        self._start()
        if pending:
            odp = QMessageBox.question(
                self, tr("Restart"), tr("Uruchomić ponownie teraz?"),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if odp == QMessageBox.Yes:
                subprocess.Popen(["systemctl", "reboot"], env=system_env())
