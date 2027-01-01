from functools import partial

from PySide6.QtCore import QEvent, QSize, QSignalBlocker, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QListView,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QSizePolicy, QTextEdit, QVBoxLayout, QWidget)

from .dialogs import StudioDialog
from .catalog import FRAME_MS
from .symbols import decorate
from .worker import Worker
from .widgets import Artboard, button, horizontal, label


class FrameDecoder(Worker):
    """Decode in playback order. QPixmap creation stays on the GUI thread."""
    # Carry the job itself through the queue. Qt can reuse the native address
    # of a cancelled sender before its last events reach the GUI thread.
    decoded = Signal(object, int, QImage)
    decoding_finished = Signal(object)

    def __init__(self, paths, *, icon_size=None, target_size=None, order=None):
        super().__init__(self.decode)
        self.paths = paths
        self.icon_size = icon_size
        self.icons = None
        self.target_size = target_size
        self.order = order if order is not None else range(len(paths))

    @Slot()
    def run(self):
        try:
            super().run()
        finally:
            # One-shot worker. Release the bound callback even on cancellation.
            self.job = None
            self.decoding_finished.emit(self)

    def decode(self, progress, cancelled):
        icons = [None] * len(self.paths) if self.icon_size else []
        for index in self.order:
            if cancelled.is_set():
                break
            image = QImage(str(self.paths[index]))
            if self.target_size and not image.isNull():
                image = image.scaled(self.target_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.decoded.emit(self, index, image)
            if self.icon_size:
                icons[index] = (image.scaled(self.icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                if not image.isNull() else image)
        if self.icon_size and not cancelled.is_set():
            self.icons = icons


class FramePlayer(QWidget):
    def __init__(self, empty, *, zoom_title=None, interval=FRAME_MS, paired=False):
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
        layout.setSpacing(6)
        self.preview = Artboard(empty)
        self.preview.empty_symbol = "wardrobe" if paired else "motion"
        self.preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.preview.setMinimumHeight(130)
        self.reverse_preview = None
        self.reverse_frames = []
        if paired:
            self.reverse_preview = Artboard(empty)
            self.titles = []
            columns = self.columns = horizontal(spacing=12)
            for board in (self.preview, self.reverse_preview):
                column = QVBoxLayout()
                title = label("", "section")
                title.setAlignment(Qt.AlignCenter)
                title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                self.titles.append(title)
                column.addWidget(title)
                board.setMinimumSize(130, 124)
                board.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
                column.addWidget(board, 1)
                columns.addLayout(column, 1)
            layout.addLayout(columns, 1)
        else:
            layout.addWidget(self.preview, 1)
        self.status = label("", "small")
        self.play = decorate(button("播放", self.toggle_play, "play"), "play", 16)
        self.previous = decorate(button("", partial(self.relative_frame, -1), "tool"), "previous", 16)
        self.next = decorate(button("", partial(self.relative_frame, 1), "tool"), "next", 16)
        self.previous.setAccessibleName("上一帧")
        self.next.setAccessibleName("下一帧")
        self.zoom = decorate(button("放大", self.open_zoom, "quiet"), "zoom", 16)
        if not zoom_title:
            self.zoom.hide()
        self.previous.setToolTip("上一帧 · ← 或小键盘 4，长按按原速后退")
        self.next.setToolTip("下一帧 · → 或小键盘 6，长按按原速前进")
        self.status.setAlignment(Qt.AlignCenter)
        self.status.setFixedWidth(68)
        self.timing = label("", "small")
        controls = horizontal(self.play, self.previous, self.status, self.next, None,
                              self.timing, self.zoom, spacing=6)
        self.controls = QWidget()
        controls.setContentsMargins(0, 0, 0, 0)
        self.controls.setLayout(controls)
        layout.addWidget(self.controls)
        self.timeline = QListWidget()
        self.timeline.setAccessibleName("逐帧时间轴")
        self.timeline.setViewMode(QListView.IconMode)
        self.timeline.setFlow(QListView.LeftToRight)
        self.timeline.setWrapping(False)
        self.timeline.setResizeMode(QListView.Adjust)
        self.timeline.setMovement(QListView.Static)
        self.timeline.setObjectName("timeline")
        self.timeline.setIconSize(QSize(47, 47))
        self.timeline.setGridSize(QSize(59, 69))
        self.timeline.setFixedHeight(82)
        self.timeline.setHorizontalScrollMode(QListView.ScrollPerPixel)
        self.timeline.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.timeline.currentRowChanged.connect(self.scrub)
        self.timeline.itemClicked.connect(lambda *_: self.pause())
        layout.addWidget(self.timeline)
        self.timer = QTimer(self, interval=interval)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.set_frames([])
        QApplication.instance().installEventFilter(self)

    def set_directions(self, source, target):
        self.directions = (source, target)
        paired = bool(source and target)
        for title in self.titles:
            title.setVisible(paired)
        self.reverse_preview.setVisible(paired)
        self.columns.setStretch(1, int(paired))
        self.fit_titles()

    def fit_titles(self):
        width = max(30, (self.width() - 120) // 4)
        for title, names in zip(self.titles, (self.directions, self.directions[::-1])):
            title.setToolTip("  →  ".join(names) if all(names) else "")
            short = [title.fontMetrics().elidedText(name, Qt.ElideRight, width) for name in names]
            title.setText("  →  ".join(short) if all(names) else "待选择服装")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.reverse_preview and hasattr(self, "directions"):
            self.fit_titles()

    def set_frames(self, frames, *, hold_last=False, reverse=None):
        self.hold_last = hold_last and len(frames) > 1
        self.timing.setText(f"{self.timer.interval()} 毫秒 / 帧" if frames else "")
        self.timeline.setVisible(bool(frames))
        self.controls.setVisible(bool(frames))
        self.play.setToolTip("从第一帧播放一次，停在最后一帧" if self.hold_last else "从第一帧播放一轮，然后回到第一帧")
        self.pause()
        if self.enlarged:
            self.enlarged.timer.setInterval(self.timer.interval())
            self.enlarged.set_frames(frames, hold_last=self.hold_last, reverse=reverse)
        reverse = reverse or []
        if frames and frames == self.frames and reverse == self.reverse_frames:
            with QSignalBlocker(self.timeline):
                self.timeline.setCurrentRow(0)
            self.render_frame(0)
            return
        self.stop_thumbnails()
        self.thumbnails_ready = False
        self.frames = frames
        self.reverse_frames = reverse
        # Both boards share a clock and a single decode cache. Older projects
        # may have two independently rendered sequences of different lengths.
        self.decode_paths = list(frames)
        self.reverse_indices = []
        if reverse and frames:
            if reverse == frames[::-1]:
                self.reverse_indices = list(reversed(range(len(frames))))
            else:
                self.decode_paths.extend(reverse)
                self.reverse_indices = [len(frames) + round(i * (len(reverse) - 1) / max(len(frames) - 1, 1))
                                        for i in range(len(frames))]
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
        if self.reverse_preview:
            self.reverse_preview.set_loading(message, waiting=waiting)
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
        order = None
        if self.reverse_indices:
            # Decode the two upcoming images together so the right board
            # need not wait for the entire forward timeline on cold start.
            order = list(dict.fromkeys(i for pair in enumerate(self.reverse_indices) for i in pair))
        job = FrameDecoder(self.decode_paths, icon_size=self.timeline.iconSize(), order=order)
        self.thumbnail_job = job
        job.decoded.connect(self.cache_frame, Qt.QueuedConnection)
        job.decoding_finished.connect(self.decoder_finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job.run)

    @Slot(object)
    def decoder_finished(self, job):
        if job is not self.thumbnail_job:
            return
        self.thumbnail_job = None
        if job.icons is not None:
            self.thumbnails_ready = True
            for index, image in enumerate(job.icons[:len(self.frames)]):
                self.timeline.item(index).setIcon(QIcon(QPixmap.fromImage(image)))

    @Slot(object, int, QImage)
    def cache_frame(self, job, index, image):
        if job is self.thumbnail_job and index not in self.pixmaps:
            self.pixmaps[index] = QPixmap.fromImage(image)
            row = self.timeline.currentRow()
            if row == index or (self.reverse_indices and self.reverse_indices[row] == index):
                self.render_frame(row)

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
        # Keep only the frame still displayed by the artboard while hidden.
        # A full 48-frame preview can otherwise retain another 75 MiB.
        self.pixmaps.clear()
        self.thumbnails_ready = False
        super().hideEvent(event)

    def display(self, board, index):
        if index not in self.pixmaps and not (self.timer.isActive() and self.thumbnail_job):
            self.pixmaps[index] = QPixmap(str(self.decode_paths[index]))
        if index in self.pixmaps and not self.pixmaps[index].isNull():
            board.set_pixmap(self.pixmaps[index])

    def render_frame(self, index):
        if self.frames:
            self.display(self.preview, index)
            self.status.setText(f"{index + 1:02}/{len(self.frames):02} 帧")
        else:
            self.preview.set_image()
            self.status.clear()
        if self.reverse_indices:
            self.display(self.reverse_preview, self.reverse_indices[index])
        elif self.reverse_preview:
            self.reverse_preview.set_image()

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
        if not self.timer.isActive() or not self.frames:
            return
        index = (self.timeline.currentRow() + self.direction) % len(self.frames)
        if self.sender() is self.timer and self.thumbnail_job and (
                index not in self.pixmaps or (self.reverse_indices and self.reverse_indices[index] not in self.pixmaps)):
            return
        self.show_frame(index)
        if self.held_key is None and index == (len(self.frames) - 1 if self.hold_last else 0):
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
        dialog.resize(min(1420 if self.reverse_preview else 980, screen.width()), min(900, screen.height()))
        self.enlarged = large = FramePlayer(self.empty, interval=self.timer.interval(), paired=bool(self.reverse_preview))
        if self.reverse_preview:
            large.set_directions(*self.directions)
        dialog.body.addWidget(large)
        large.set_frames(self.frames, hold_last=self.hold_last, reverse=self.reverse_frames)
        if self.thumbnails_ready:
            large.pixmaps.update(self.pixmaps)
            for index in range(len(self.frames)):
                large.timeline.item(index).setIcon(self.timeline.item(index).icon())
            large.thumbnails_ready = True
        large.show_frame(self.timeline.currentRow())
        try:
            dialog.exec()
            if self.frames:
                self.show_frame(large.timeline.currentRow())
        finally:
            self.enlarged = None
            dialog.deleteLater()
