from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLineEdit, QVBoxLayout

from .chrome import WindowControl
from .widgets import button, horizontal, label


class DialogHeader(QFrame):
    def __init__(self, dialog, title):
        super().__init__(dialog)
        row = QHBoxLayout(self)
        row.setContentsMargins(22, 5, 7, 0)
        row.addWidget(label(title, "sectionTitle"), 1)
        row.addWidget(WindowControl("close", "关闭", dialog.reject, self))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


class StudioDialog(QDialog):
    def __init__(self, parent, title, *, width=480):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setObjectName("studioDialog")
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setMinimumWidth(min(width, parent.screen().availableGeometry().width() - 24))
        shell = QVBoxLayout(self)
        shell.setContentsMargins(1, 1, 1, 1)
        shell.setSpacing(0)
        shell.addWidget(DialogHeader(self, title))
        self.body = QVBoxLayout()
        self.body.setContentsMargins(22, 14, 22, 22)
        self.body.setSpacing(13)
        shell.addLayout(self.body, 1)


def ask_name(parent, title, caption, limit, text=""):
    dialog = StudioDialog(parent, title)
    dialog.setMinimumHeight(210)
    dialog.body.addWidget(label(f"{caption}（1–{limit} 字）", "section"))
    entry = QLineEdit(text)
    entry.setMaxLength(limit)
    entry.setAccessibleName(caption)
    entry.setMinimumHeight(28)
    dialog.body.addWidget(entry)
    confirm = button("保存" if text else "创建", dialog.accept, "primary")
    confirm.setDefault(True)
    confirm.setEnabled(bool(text.strip()))
    entry.textChanged.connect(lambda value: confirm.setEnabled(bool(value.strip())))
    dialog.body.addLayout(horizontal(None, button("取消", dialog.reject), confirm))
    entry.selectAll()
    entry.setFocus()
    accepted = dialog.exec() == QDialog.Accepted
    name = entry.text().strip()
    dialog.deleteLater()
    return name, accepted
