from functools import partial

from PySide6.QtCore import QEvent, QSize, QSignalBlocker, Qt, QThreadPool, QTimer, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QListView,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from .dialogs import StudioDialog
from .catalog import FRAME_MS
from .worker import Worker
from .widgets import Artboard, button, horizontal, label


class FramePlayer(QWidget):
    def __init__(self, empty, *, zoom_title=None, interval=FRAME_MS, selection=None):
        super().__init__()
        self.frames = []
        self.pixmaps = {}
        self.thumbnail_job = None
        self.thumbnails_ready = False
        self.empty = empty
        self.zoom_title = zoom_title
        self.enlarged = None
        self.held_key = None
        self.direction = 1
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.preview = Artboard(empty)
        self.preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.preview.setMinimumHeight(210)
        layout.addWidget(self.preview, 1)
        self.status = label("", "small")
        self.play = button("播放", self.toggle_play)
        self.previous = button("上一帧", partial(self.relative_frame, -1), "quiet")
        self.next = button("下一帧", partial(self.relative_frame, 1), "quiet")
        self.zoom = button("放大", self.open_zoom, "quiet")
        self.zoom.setVisible(bool(zoom_title))
        self.previous.setToolTip("← 或小键盘 4，长按按原速后退")
        self.next.setToolTip("→ 或小键盘 6，长按按原速前进")
        controls = horizontal(self.play, self.previous, self.next, self.status, None, self.zoom)
        if selection is not None:
            controls.addWidget(selection)
        layout.addLayout(controls)
        self.timeline = QListWidget()
        self.timeline.setAccessibleName("逐帧时间轴")
        self.timeline.setViewMode(QListView.IconMode)
        self.timeline.setFlow(QListView.LeftToRight)
        self.timeline.setWrapping(False)
        self.timeline.setResizeMode(QListView.Adjust)
        self.timeline.setMovement(QListView.Static)
        self.timeline.setIconSize(QSize(51, 51))
        self.timeline.setGridSize(QSize(63, 78))
        self.timeline.setFixedHeight(96)
        self.timeline.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.timeline.currentRowChanged.connect(self.scrub)
        self.timeline.itemClicked.connect(lambda *_: self.pause())
        layout.addWidget(self.timeline)
        self.timer = QTimer(self, interval=interval)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.set_frames([])
        QApplication.instance().installEventFilter(self)

    def set_frames(self, frames, *, round_trip=False):
        self.round_trip = round_trip and len(frames) > 1
        self.play.setToolTip("按桌面速度往返预览，平滑回到第一帧" if self.round_trip else "从第一帧播放一轮，然后回到第一帧")
        self.pause()
        if self.enlarged:
            self.enlarged.timer.setInterval(self.timer.interval())
            self.enlarged.set_frames(frames, round_trip=self.round_trip)
        if frames and frames == self.frames:
            with QSignalBlocker(self.timeline):
                self.timeline.setCurrentRow(0)
            self.render_frame(0)
            return
        self.stop_thumbnails()
        self.thumbnails_ready = False
        self.frames = frames
        self.pixmaps.clear()
        with QSignalBlocker(self.timeline):
            self.timeline.clear()
            for index in range(len(frames)):
                self.timeline.addItem(QListWidgetItem(f"{index + 1:02}"))
            if frames:
                self.timeline.setCurrentRow(0)
        if self.isVisible():
            self.start_thumbnails()
        self.refresh_controls()
        self.render_frame(0)

    def set_loading(self, message="", *, waiting=False):
        if message:
            self.pause()
        self.preview.set_loading(message, waiting=waiting)
        if self.enlarged:
            self.enlarged.set_loading(message, waiting=waiting)
        self.refresh_controls()

    def refresh_controls(self):
        self.timeline.setEnabled(not self.preview.loading)
        for action in (self.play, self.previous, self.next, self.zoom):
            action.setEnabled(bool(self.frames and not self.preview.loading))

    def start_thumbnails(self):
        if not self.frames or self.thumbnails_ready or self.thumbnail_job:
            return
        size = self.timeline.iconSize()
        frames = self.frames

        def thumbnails(progress, cancelled):
            result = []
            for path in frames:
                if cancelled.is_set():
                    break
                image = QImage(str(path))
                if not image.isNull():
                    image = image.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                result.append(image)
            return result

        job = Worker(thumbnails)
        self.thumbnail_job = job
        job.succeeded.connect(self.show_thumbnails, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job.run)

    def stop_thumbnails(self):
        if self.thumbnail_job:
            self.thumbnail_job.cancelled.set()
            self.thumbnail_job = None

    def showEvent(self, event):
        super().showEvent(event)
        self.start_thumbnails()

    def hideEvent(self, event):
        self.pause()
        self.stop_thumbnails()
        super().hideEvent(event)

    @Slot(object)
    def show_thumbnails(self, images):
        if self.thumbnail_job is None or self.sender() is not self.thumbnail_job:
            return
        self.thumbnail_job = None
        self.thumbnails_ready = True
        for index, image in enumerate(images):
            self.timeline.item(index).setIcon(QIcon(QPixmap.fromImage(image)))

    def render_frame(self, index):
        if self.frames:
            if index not in self.pixmaps:
                self.pixmaps[index] = QPixmap(str(self.frames[index]))
            self.preview.set_pixmap(self.pixmaps[index])
            self.status.setText(f"{index + 1:02}/{len(self.frames):02} 帧")
        else:
            self.preview.set_image()
            self.status.clear()

    def relative_frame(self, delta):
        self.pause()
        if self.frames:
            self.timeline.setCurrentRow((self.timeline.currentRow() + delta) % len(self.frames))

    def scrub(self, index):
        if index >= 0:
            self.pause()
            self.render_frame(index)

    def show_frame(self, index):
        with QSignalBlocker(self.timeline):
            self.timeline.setCurrentRow(index)
        self.render_frame(index)

    def toggle_play(self):
        if self.frames:
            self.pause()
            self.show_frame(0)
            self.play.setText("重播")
            self.timer.start()

    def pause(self):
        self.timer.stop()
        self.held_key = None
        self.direction = 1
        self.play.setText("播放")

    def tick(self):
        if self.round_trip and self.held_key is None and self.timeline.currentRow() == len(self.frames) - 1:
            self.direction = -1
        index = (self.timeline.currentRow() + self.direction) % len(self.frames)
        self.show_frame(index)
        if self.held_key is None and index == 0:
            self.pause()

    def eventFilter(self, target, event):
        kind = event.type()
        if kind == QEvent.WindowDeactivate and target is self.window():
            if self.held_key is not None:
                self.pause()
        if kind not in (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride):
            return False
        if (not self.frames or self.preview.loading or not self.isVisible()
                or not isinstance(target, QWidget) or target.window() is not self.window()):
            return False
        key = event.key()
        keypad = bool(event.modifiers() & Qt.KeypadModifier)
        if key == Qt.Key_Left or (keypad and key == Qt.Key_4):
            direction = -1
        elif key == Qt.Key_Right or (keypad and key == Qt.Key_6):
            direction = 1
        else:
            return False
        if event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        if kind == QEvent.KeyRelease and self.held_key == key:
            if not event.isAutoRepeat():
                self.pause()
            return True
        control = target
        while control is not None:
            if isinstance(control, (QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QAbstractSpinBox)):
                return False
            control = control.parentWidget()
        event.accept()
        if kind == QEvent.KeyPress and not event.isAutoRepeat() and self.held_key != key:
            self.relative_frame(direction)
            self.held_key, self.direction = key, direction
            self.timer.start()
        return True

    def open_zoom(self):
        if not self.frames or not self.zoom_title:
            return
        self.pause()
        dialog = StudioDialog(self, self.zoom_title)
        dialog.setSizeGripEnabled(True)
        screen = self.screen().availableGeometry()
        dialog.resize(min(980, screen.width()), min(900, screen.height()))
        self.enlarged = large = FramePlayer(self.empty, interval=self.timer.interval())
        dialog.body.addWidget(large)
        large.set_frames(self.frames, round_trip=self.round_trip)
        large.show_frame(self.timeline.currentRow())
        try:
            dialog.exec()
            if self.frames:
                self.show_frame(large.timeline.currentRow())
        finally:
            self.enlarged = None
            dialog.deleteLater()
