from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from .catalog import ASSETS


def surface_color(light, dark):
    return QColor(dark if QApplication.instance().property("darkTheme") else light)


def apply_theme(dark):
    app = QApplication.instance()
    app.setProperty("darkTheme", dark)
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    palette = app.style().standardPalette()
    palette.setColor(QPalette.Accent, QColor("#d79674" if dark else "#9e482b"))
    palette.setColor(QPalette.Highlight, QColor("#644032" if dark else "#f5e4d7"))
    palette.setColor(QPalette.HighlightedText, QColor("#fff0e3" if dark else "#6b3422"))
    if dark:
        roles = {
            QPalette.Window: "#24201d", QPalette.WindowText: "#efe7dd", QPalette.Base: "#302a25",
            QPalette.AlternateBase: "#39312b", QPalette.Text: "#efe7dd", QPalette.Button: "#3c332e",
            QPalette.ButtonText: "#efe7dd",
            QPalette.PlaceholderText: "#b7a99b", QPalette.ToolTipBase: "#392f29", QPalette.ToolTipText: "#f4e8da",
            QPalette.Link: "#e5a382", QPalette.Light: "#66564c", QPalette.Mid: "#594b41",
            QPalette.Dark: "#211b18", QPalette.Shadow: "#161310",
        }
        for role, color in roles.items():
            palette.setColor(role, QColor(color))
        for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
            palette.setColor(QPalette.Disabled, role, QColor("#ab9e91"))
    app.setPalette(palette)
    folder = ASSETS.parent / "portrait_pet"
    sheet = (folder / "style.qss").read_text(encoding="utf-8")
    if dark:
        sheet += "\n" + (folder / "dark.qss").read_text(encoding="utf-8")
    app.setStyleSheet(sheet.replace("@ASSETS@", ASSETS.as_posix()))
    from .symbols import decorate
    for control in app.allWidgets():
        if name := control.property("symbol"):
            decorate(control, name, control.iconSize().width())
