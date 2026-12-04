# -*- coding: utf-8 -*-
"""Dialogs shared by the Installation and Diagnostics pages."""
from __future__ import annotations

import subprocess

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QVBoxLayout, QWidget,
)

from app.core.utils import mok_password_hash
from app.i18n import tr


def ask_mok_password(parent: QWidget, intro: str) -> str:
    """One-time Secure Boot (MOK) password — returns its mokutil hash.

    The same password `mokutil --import` asks for in a terminal (Debian
    wiki, SecureBoot → DKMS); it is typed once more on the MokManager
    screen at the next boot. MokManager uses the US (QWERTY) layout,
    so only letters and digits are accepted. "" = cancelled.
    """
    dlg = QDialog(parent)
    dlg.setWindowTitle(tr("Secure Boot — hasło jednorazowe"))
    lay = QVBoxLayout(dlg)
    info = QLabel(intro)
    info.setWordWrap(True)
    lay.addWidget(info)
    pw1, pw2 = QLineEdit(), QLineEdit()
    for pole, opis in ((pw1, tr("Hasło:")), (pw2, tr("Powtórz hasło:"))):
        pole.setEchoMode(QLineEdit.Password)
        lay.addWidget(QLabel(opis))
        lay.addWidget(pole)
    btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    btns.accepted.connect(dlg.accept)
    btns.rejected.connect(dlg.reject)
    lay.addWidget(btns)
    # a fixed label width first, so the height follows the wrapped text
    # (sizeHint before wrapping cut the last lines off)
    info.setFixedWidth(440)
    dlg.adjustSize()
    while dlg.exec() == QDialog.Accepted:
        haslo = pw1.text()
        if haslo != pw2.text():
            QMessageBox.warning(parent, tr("Hasła się różnią"),
                                tr("Oba pola muszą zawierać to samo hasło."))
            continue
        if len(haslo) < 8 or not (haslo.isascii() and haslo.isalnum()):
            QMessageBox.warning(
                parent, tr("Nieprawidłowe hasło"),
                tr("Hasło musi mieć co najmniej 8 znaków i składać się"
                   " tylko z liter (bez polskich znaków) i cyfr."))
            continue
        skrot = mok_password_hash(haslo)
        if skrot:
            return skrot
        QMessageBox.critical(parent, tr("Błąd"),
                             tr("Nie udało się przygotować hasła (mokutil)."))
        return ""
    return ""


def ask_sudo_password(parent: QWidget, prompt: str) -> str:
    """Asks for the administrator password and verifies it via sudo.

    Returns the verified password or an empty string after cancellation.
    """
    while True:
        pw, ok = QInputDialog.getText(
            parent, tr("Hasło administratora"), prompt, QLineEdit.Password,
        )
        if not ok:
            return ""
        # -k forces fresh authorization, -p "" disables the text prompt
        wynik = subprocess.run(
            ["sudo", "-S", "-k", "-p", "", "true"],
            input=pw + "\n", text=True, capture_output=True,
        )
        if pw and wynik.returncode == 0:
            return pw
        QMessageBox.warning(
            parent, tr("Błędne hasło"),
            tr("Hasło nie zostało przyjęte przez sudo — spróbuj ponownie."),
        )


def mokmanager_steps() -> str:
    """What to do on the blue MokManager screen after the restart."""
    return tr("Klucz sterownika czeka na potwierdzenie. Po restarcie,"
              " zanim uruchomi się system, pojawi się niebieski ekran"
              " MokManager (ma limit czasu — nie odchodź od komputera):"
              "\n\n1. Naciśnij dowolny klawisz.\n2. Wybierz „Enroll MOK”."
              "\n3. Wybierz „Continue”.\n4. Wybierz „Yes”.\n5. Wpisz"
              " hasło ustalone wcześniej w programie (znaki się nie"
              " wyświetlają).\n6. Wybierz „Reboot”.")
