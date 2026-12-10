from functools import partial

from PySide6.QtCore import QSize, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QListView, QListWidget, QListWidgetItem, QSizePolicy, QVBoxLayout, QWidget

from .catalog import FRAME_MS
from .widgets import Artboard, button, horizontal, label


class FramePlayer(QWidget):
    def __init__(self, empty, zoom, *, interval=FRAME_MS, loop=True, selection=None):
        super().__init__()
        self.frames = []
        self.pixmaps = {}
        self.loop = loop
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
        self.zoom = button("放大", lambda: zoom(self.preview.pixmap), "quiet")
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

    def set_frames(self, frames):
        self.pause()
        self.frames = frames
        self.pixmaps.clear()
        with QSignalBlocker(self.timeline):
            self.timeline.clear()
            for index, path in enumerate(frames):
                preview = QPixmap(str(path)).scaled(51, 51, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.timeline.addItem(QListWidgetItem(QIcon(preview), f"{index + 1:02}"))
            if frames:
                self.timeline.setCurrentRow(0)
        for action in (self.play, self.previous, self.next, self.zoom):
            action.setEnabled(bool(frames))
        self.render_frame(0)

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

    def toggle_play(self):
        if self.timer.isActive():
            self.pause()
        elif self.frames:
            if not self.loop and self.timeline.currentRow() == len(self.frames) - 1:
                self.timeline.setCurrentRow(0)
            self.timer.start()
            self.play.setText("暂停")

    def pause(self):
        self.timer.stop()
        self.play.setText("播放")

    def tick(self):
        index = self.timeline.currentRow() + 1
        if index == len(self.frames) and not self.loop:
            self.pause()
            return
        index %= len(self.frames)
        with QSignalBlocker(self.timeline):
            self.timeline.setCurrentRow(index)
        self.render_frame(index)
