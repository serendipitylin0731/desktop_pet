from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QListView, QPlainTextEdit,
                               QPushButton, QSizePolicy, QSlider, QStyle, QVBoxLayout, QWidget)

from .symbols import symbol
from .theme import surface_color


def label(text, style="", *, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    widget.setWordWrap(wrap)
    return widget


def set_badge(widget, text, *, ready=False):
    widget.setText(text)
    name = "ready" if ready else "badge"
    if widget.objectName() != name:
        widget.setObjectName(name)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class ElidedLabel(QLabel):
    """Never let a user-supplied name push adjacent controls off screen."""
    def __init__(self, style=""):
        super().__init__()
        self.setObjectName(style)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.full_text = ""

    def setText(self, text):
        self.full_text = text
        self.setAccessibleName(text)
        self.fit()

    def fit(self):
        short = self.fontMetrics().elidedText(self.full_text, Qt.ElideRight, self.contentsRect().width())
        self.setToolTip(self.full_text if short != self.full_text else "")
        super().setText(short)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def button(text, action=None, style=""):
    widget = QPushButton(text)
    widget.setObjectName(style)
    if action:
        widget.clicked.connect(action)
    return widget


class GenerationButton(QPushButton):
    def __init__(self, studio, text, action, style="primary", hint="", note=None):
        super().__init__(text)
        self.studio = studio
        self.caption = text
        self.hint = hint
        self.action = action
        self.note = note
        self.state = (False, None, None)
        if note is not None:
            note.textChanged.connect(self.check_note)
        self.setObjectName(style)
        self.setToolTip(hint)
        self.clicked.connect(self.toggle_job)

    def toggle_job(self):
        if self.studio.is_stop_button(self):
            self.studio.cancel_job()
        elif not self.studio.busy:
            self.action()

    def check_note(self):
        self.update_state(*self.state)

    def update_state(self, ready, caption=None, hint=None):
        self.state = ready, caption, hint
        if self.studio.is_stop_button(self):
            stopping = self.studio.worker.cancelled.is_set()
            self.setEnabled(not stopping)
            self.setText("正在停止…" if stopping else "停止生成")
            self.setToolTip("等待当前请求结束" if stopping else "停止本次生成")
        else:
            if self.note and len(self.note.toPlainText().strip()) > 300:
                ready, hint = False, "提示词最多 300 字"
            self.setEnabled(ready and not self.studio.busy)
            self.setText(caption or self.caption)
            self.setToolTip(self.hint if hint is None else hint)


class ChoiceBox(QComboBox):
    """A wheel gesture over a closed menu should scroll the page, not change the edit target."""
    def wheelEvent(self, event):
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

    def initStyleOption(self, option):
        super().initStyleOption(option)
        if not self.isEditable() and option.currentText:
            field = self.style().subControlRect(QStyle.CC_ComboBox, option, QStyle.SC_ComboBoxEditField, self)
            inset = 6 if option.currentIcon.isNull() else option.iconSize.width() + 10
            option.currentText = option.fontMetrics.elidedText(option.currentText, Qt.ElideRight, field.width() - inset)

    def showPopup(self):
        view = self.view()
        width = max(self.width(), view.sizeHintForColumn(0) + 42)
        view.setMinimumWidth(min(self.screen().availableGeometry().width() - 40, width))
        super().showPopup()


def combo(name):
    widget = ChoiceBox()
    view = QListView()
    view.setSpacing(2)
    widget.setView(view)
    widget.setAccessibleName(name)
    return widget


def horizontal(*widgets, spacing=8):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch()
        else:
            layout.addWidget(widget)
    return layout


class PercentSlider(QWidget):
    valueChanged = Signal(int)

    def __init__(self, name, limits, value=100):
        super().__init__()
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setAccessibleName(name)
        self.slider.setRange(*limits)
        self.slider.setValue(value)
        self.slider.setMinimumWidth(105)
        self.readout = label(f"{self.slider.value()}%", "small")
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.readout.setMinimumWidth(self.readout.fontMetrics().horizontalAdvance("200%") + 4)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.readout)
        self.slider.valueChanged.connect(self.changed)

    def changed(self, value):
        self.readout.setText(f"{value}%")
        self.valueChanged.emit(value)

    def setValue(self, value):
        self.slider.setValue(value)

    def value(self):
        return self.slider.value()


def card(title=None, badge=None, *, style="card"):
    frame = QFrame()
    frame.setObjectName(style)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(15, 13, 15, 13)
    layout.setSpacing(9)
    if title:
        layout.addLayout(horizontal(label(title, "cardTitle"), None, *([badge] if badge is not None else [])))
    return frame, layout


def textarea(placeholder):
    edit = QPlainTextEdit()
    edit.setPlaceholderText(placeholder)
    edit.setTabChangesFocus(True)
    edit.setFixedHeight(72)
    return edit


class GenerationSpinner(QWidget):
    def __init__(self, *, size=20, description="正在生成"):
        super().__init__()
        self.setFixedSize(size, size)
        self.setAccessibleName(description)
        self.angle = 0
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self.advance)
        self.hide()

    def showEvent(self, event):
        super().showEvent(event)
        self.angle = 0
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def advance(self):
        self.angle = (self.angle - 15) % 360
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            draw_spinner(painter, self.rect(), self.angle)


def draw_spinner(painter, rect, angle):
    ring = QRectF(rect).adjusted(3, 3, -3, -3)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(surface_color("#dfd4c7", "#665449"), 2))
    painter.drawEllipse(ring)
    painter.setPen(QPen(surface_color("#9e482b", "#df9673"), 2.5, Qt.SolidLine, Qt.RoundCap))
    painter.drawArc(ring, angle * 16, 112 * 16)


def selection_overlay(selection, size):
    if not selection or size.isEmpty() or not Path(selection).is_file():
        return QImage()
    with Image.open(selection) as source:
        mask = source.convert("L")
    if mask.size != (size.width(), size.height()):
        return QImage()
    tint = Image.new("RGBA", mask.size, (235, 100, 60, 0))
    tint.putalpha(mask.point(lambda value: round(value * 0.51)))
    return QImage(tint.tobytes(), mask.width, mask.height, mask.width * 4, QImage.Format_RGBA8888).copy()


class Artboard(QWidget):
    dropped = Signal(str)
    edited = Signal()
    requested = Signal()

    def __init__(self, empty, *, importable=False, checker=True):
        super().__init__()
        self.setMinimumSize(135, 155)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setAcceptDrops(importable)
        self.checker = checker
        self.empty = empty
        self.pixmap = QPixmap()
        self.overlay = QImage()
        self.empty_symbol = "photo" if importable else "wardrobe"
        self.art_scale = self.art_opacity = 1.
        self.overlay_visible = False
        self.marking = False
        self.brush = 35
        self.last_point = None
        self.setAccessibleName(empty)
        self.loading = ""
        self.spinner = GenerationSpinner(size=36)
        centered = QVBoxLayout(self)
        centered.setContentsMargins(0, 0, 0, 0)
        centered.addWidget(self.spinner, 0, Qt.AlignCenter)

    def set_loading(self, message="", *, waiting=False):
        self.loading = message
        self.spinner.setVisible(bool(message) and not waiting)
        self.setAccessibleName(message or self.empty)
        self.setToolTip(message)
        self.update()

    @property
    def target(self):
        if self.pixmap.isNull():
            return QRectF()
        fit = self.pixmap.size().scaled((self.size() - QSize(14, 14)) * self.art_scale, Qt.KeepAspectRatio)
        return QRectF((self.width()-fit.width())/2, (self.height()-fit.height())/2, fit.width(), fit.height())

    def sizeHint(self):
        return QSize(390, 322)

    def set_image(self, path=None, selection=None):
        self.set_pixmap(QPixmap(str(path)) if path and Path(path).is_file() else QPixmap())
        self.overlay = selection_overlay(selection, self.pixmap.size())
        self.update()

    def set_pixmap(self, pixmap):
        self.pixmap = pixmap
        self.update()

    def set_empty(self, text):
        self.empty = text
        if not self.loading:
            self.setAccessibleName(text)
        self.update()

    def set_brush_mode(self, enabled):
        self.marking = enabled

    def mask(self):
        if not self.overlay.isNull():
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            self.overlay.save(buffer, "PNG")
            with Image.open(BytesIO(bytes(buffer.data()))) as image:
                return image.getchannel("A").point(lambda v: 255 if v > 48 else 0)
        return None

    def clear_selection(self):
        self.overlay = QImage()
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            surface = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            clip = QPainterPath()
            clip.addRoundedRect(surface, 10, 10)
            painter.setClipPath(clip)
            painter.fillRect(surface, surface_color("#f8f5f0", "#2a2623") if self.checker else surface_color("#f4efe8", "#28231f"))
            if self.checker and not self.pixmap.isNull() and not self.loading:
                tile = 14
                painter.setPen(Qt.NoPen)
                painter.setBrush(surface_color("#f1ede6", "#302b27"))
                for y in range(0, self.height(), tile):
                    offset = (y // tile % 2) * tile
                    for x in range(offset, self.width(), tile * 2):
                        painter.drawRect(x, y, tile, tile)
            if self.loading:
                painter.setPen(surface_color("#6e4935", "#e6bda3"))
                top = self.height() / 2 + (28 if not self.spinner.isHidden() else -10)
                box = QRectF(20, top, self.width() - 40, self.height() - top - 8)
                painter.drawText(box, Qt.AlignHCenter | Qt.TextWordWrap, self.loading)
            elif self.pixmap.isNull():
                painter.setOpacity(.62)
                symbol(self.empty_symbol, 34).paint(painter, (self.width() - 34) // 2, self.height() // 2 - 41, 34, 34)
                painter.setOpacity(1.0)
                painter.setPen(surface_color("#6e6258", "#c4b4a4"))
                painter.drawText(QRectF(10, self.height()/2+6, self.width()-20, 64), Qt.AlignHCenter | Qt.TextWordWrap, self.empty)
            else:
                painter.setOpacity(self.art_opacity)
                painter.drawPixmap(self.target, self.pixmap, QRectF(self.pixmap.rect()))
                painter.setOpacity(1.)
                if (self.marking or self.overlay_visible) and not self.overlay.isNull():
                    painter.drawImage(self.target, self.overlay)
            painter.setClipping(False)
            outline = QPen(surface_color("#ded4c7", "#55493f"), 1)
            if self.pixmap.isNull() and self.acceptDrops():
                outline.setStyle(Qt.DashLine)
            painter.setPen(outline)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(surface, 10, 10)

    def mousePressEvent(self, event):
        if self.marking and event.button() == Qt.LeftButton and self.target.contains(event.position()):
            self.stroke(event.position(), event.position())
            self.last_point = event.position()

    def mouseMoveEvent(self, event):
        if self.last_point is not None and event.buttons() & Qt.LeftButton:
            self.stroke(self.last_point, event.position())
            self.last_point = event.position()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.last_point is not None:
            self.last_point = None
            self.edited.emit()
        elif (event.button() == Qt.LeftButton and self.acceptDrops() and self.pixmap.isNull()
              and self.rect().contains(event.position().toPoint())):
            self.requested.emit()

    def stroke(self, start, end):
        if self.overlay.isNull():
            self.overlay = QImage(self.pixmap.size(), QImage.Format_ARGB32_Premultiplied)
            self.overlay.fill(Qt.transparent)
        def location(point):
            return QPointF((point.x() - self.target.x()) * self.pixmap.width() / self.target.width(),
                           (point.y() - self.target.y()) * self.pixmap.height() / self.target.height())
        color = QColor(235, 100, 60, 130)
        width = self.brush * self.pixmap.width() / self.target.width()
        with QPainter(self.overlay) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setCompositionMode(QPainter.CompositionMode_Source)
            painter.setPen(QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            if start == end:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(location(start), width / 2, width / 2)
            else:
                painter.drawLine(location(start), location(end))
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = next((url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()), "")
        if path:
            self.dropped.emit(path)
            event.acceptProposedAction()
