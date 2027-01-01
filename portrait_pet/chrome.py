from PySide6.QtCore import QPointF, Qt, QSize
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from . import APP_NAME
from .catalog import ASSETS
from .theme import surface_color
from .symbols import decorate
from .widgets import button, horizontal, label


class WindowControl(QPushButton):
    def __init__(self, mark, name, action, parent=None):
        super().__init__(parent)
        self.mark = mark
        self.setObjectName("windowClose" if mark == "close" else "windowControl")
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setFixedSize(46, 44)
        self.clicked.connect(action)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            color = "#ffffff" if self.mark == "close" and self.underMouse() else surface_color("#57453c", "#ddcdbc")
            painter.setPen(QPen(QColor(color), 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if self.mark == "minimize":
                painter.drawLine(QPointF(-5, 1), QPointF(5, 1))
            elif self.mark == "maximize":
                painter.drawRect(-5, -5, 10, 10)
            elif self.mark == "restore":
                painter.drawLine(0, -6, 6, -6)
                painter.drawLine(6, -6, 6, 1)
                painter.drawRect(-5, -2, 8, 8)
            else:
                painter.drawLine(QPointF(-4.5, -4.5), QPointF(4.5, 4.5))
                painter.drawLine(QPointF(4.5, -4.5), QPointF(-4.5, 4.5))


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.move_offset = None
        self.setObjectName("chrome")
        self.setFixedHeight(53)
        mark = QLabel()
        logo = QPixmap(str(ASSETS / "logo.png"))
        ratio = self.devicePixelRatioF()
        logo = logo.scaled(QSize(30, 30) * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        logo.setDevicePixelRatio(ratio)
        mark.setPixmap(logo)
        mark.setAttribute(Qt.WA_TransparentForMouseEvents)
        name = label(APP_NAME, "windowBrand")
        name.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.location = label("", "windowLocation")
        self.location.setMaximumWidth(316)
        self.location.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.minimize = WindowControl("minimize", "最小化", window.showMinimized, self)
        self.maximize = WindowControl("maximize", "最大化", self.toggle_maximize, self)
        self.close_button = WindowControl("close", "关闭", window.close, self)
        left = horizontal(mark, name, self.location, None, spacing=9)
        left.setContentsMargins(17, 0, 0, 0)
        self.theme = button("", window.toggle_theme, "quiet")
        self.update_theme()
        controls = horizontal(self.theme, self.minimize, self.maximize, self.close_button, spacing=0)
        layout = horizontal(spacing=0)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.addLayout(left, 1)
        layout.addLayout(controls)
        self.setLayout(layout)

    def update_theme(self):
        mode = "浅色模式" if self.window.dark else "深色模式"
        decorate(self.theme, "sun" if self.window.dark else "moon", 17)
        self.theme.setText(mode)
        self.theme.setAccessibleName("切换到" + mode)
        self.theme.setToolTip("切换到" + mode)

    def set_location(self, text):
        full = f"/  {text}" if text else ""
        self.location.setText(self.location.fontMetrics().elidedText(full, Qt.ElideRight, 310))

    def sync_state(self):
        maximized = self.window.isMaximized()
        self.maximize.mark = "restore" if maximized else "maximize"
        name = "还原窗口" if maximized else "最大化"
        self.maximize.setToolTip(name)
        self.maximize.setAccessibleName(name)
        self.maximize.update()

    def toggle_maximize(self):
        if self.window.isMaximized():
            self.window.showNormal()
        else:
            self.window.showMaximized()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.toggle_maximize()
            event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            handle = self.window.windowHandle()
            if handle is None or not handle.startSystemMove():
                if not self.window.isMaximized():
                    self.move_offset = event.globalPosition().toPoint() - self.window.pos()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.move_offset is not None and event.buttons() & Qt.LeftButton:
            self.window.move(event.globalPosition().toPoint() - self.move_offset)

    def mouseReleaseEvent(self, event):
        self.move_offset = None
