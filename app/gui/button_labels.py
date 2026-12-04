# -*- coding: utf-8 -*-
"""Standard dialog buttons (Yes / No / Cancel ...) in the program's language.

Qt labels them itself, and not in the program's language: with the Plasma
platform theme the text comes from KDE and follows the *system* language
(an English system showed "Cancel" in a Polish dialog — CachyOS 2026-11-11);
elsewhere it is plain English unless Qt's own .qm files are loaded, which a
PyForge build does not ship. A QTranslator would not help under Plasma, so
an application-wide event filter relabels the buttons of every dialog right
before it is shown, with tr() — the same dictionary as the rest of the UI.
Static helpers (QMessageBox.question, QInputDialog.getText) are covered too.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from app.i18n import tr

_SB = QDialogButtonBox.StandardButton

# Polish keys go through tr(): Polish UI → as is, English UI → _EN entry.
_LABELS = {
    _SB.Ok: "OK",
    _SB.Cancel: "Anuluj",
    _SB.Yes: "&Tak",
    _SB.No: "&Nie",
    _SB.Close: "Zamknij",
    _SB.Save: "Zapisz",
    _SB.Retry: "Ponów",
    _SB.Abort: "Przerwij",
    _SB.Ignore: "Ignoruj",
}


def relabel(dialog: QDialog) -> None:
    """Sets the program's labels on the standard buttons of one dialog."""
    for box in dialog.findChildren(QDialogButtonBox):
        for button in box.buttons():
            label = _LABELS.get(box.standardButton(button))
            if label is not None:
                button.setText(tr(label))


class _Relabeler(QObject):
    def eventFilter(self, obj, event):  # noqa: N802 (Qt API name)
        if event.type() == QEvent.Show and isinstance(obj, QDialog):
            relabel(obj)
        return False


def install(app: QApplication) -> None:
    """Installs the filter once; the app keeps a reference so it stays alive."""
    if getattr(app, "_button_relabeler", None) is None:
        app._button_relabeler = _Relabeler(app)
        app.installEventFilter(app._button_relabeler)
