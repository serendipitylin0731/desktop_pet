from functools import partial

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QListView, QListWidget,
                               QListWidgetItem, QSizePolicy, QSlider, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .catalog import ASSETS, FRAME_MS, MOTIONS, MOTION_BY_KEY, OPACITY_OPTIONS, SCALE_OPTIONS
from .store import read_json
from .widgets import Artboard, button, card, horizontal, label, textarea


def page(parent, title, help_text):
    parent.setObjectName("workflowPage")
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    layout.addWidget(label(title, "title"))
    layout.addWidget(label(help_text, "muted", wrap=True))
    return layout


class PortraitPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = page(self, "照片与立绘", "用半身或全身照片生成三头身桌宠立绘。选用满意的版本后即可制作动作。")
        pair = QHBoxLayout()
        pair.setSpacing(12)
        self.source_badge = label("未导入", "badge")
        left, left_layout = card("原始照片", self.source_badge)
        self.source = Artboard("将照片拖到这里，或使用下方按钮导入", importable=True, checker=False)
        self.source.dropped.connect(studio.load_photo)
        self.source.edited.connect(studio.save_mask)
        left_layout.addWidget(self.source, 1)
        self.upload = button("导入照片", studio.choose_photo)
        self.mark = button("涂抹选人", style="toggle")
        self.mark.setCheckable(True)
        self.mark.toggled.connect(self.toggle_brush)
        self.clear = button("清除涂抹", studio.clear_mask, "quiet")
        left_layout.addLayout(horizontal(self.upload, self.mark, self.clear, None))
        self.brush_bar = QWidget()
        brush_layout = horizontal(label("笔刷大小", "small"))
        brush_layout.setContentsMargins(0, 0, 0, 0)
        brush = QSlider(Qt.Horizontal)
        brush.setRange(12, 110)
        brush.setValue(35)
        brush.valueChanged.connect(lambda value: setattr(self.source, "brush", value))
        brush_layout.addWidget(brush)
        self.brush_bar.setLayout(brush_layout)
        self.brush_bar.hide()
        left_layout.addWidget(self.brush_bar)
        self.photo_hint = label("JPG / PNG / WebP · ≤20 MB · 最短边 ≥128 px", "small", wrap=True)
        left_layout.addWidget(self.photo_hint)
        self.portrait_badge = label("待生成", "badge")
        right, right_layout = card("立绘预览", self.portrait_badge)
        self.preview = Artboard("生成后可在这里查看透明立绘")
        right_layout.addWidget(self.preview, 1)
        self.versions = QComboBox()
        self.versions.setAccessibleName("立绘版本")
        self.versions.currentIndexChanged.connect(self.version_changed)
        self.approve = button("选用此立绘", studio.approve_portrait)
        self.zoom = button("放大", lambda: studio.zoom_image(self.preview.pixmap, "立绘预览"), "quiet")
        right_layout.addLayout(horizontal(self.versions, self.zoom, None, self.approve))
        right_layout.addWidget(label("棋盘格表示画布的透明区域。", "small"))
        pair.addWidget(left, 1)
        pair.addWidget(right, 1)
        layout.addLayout(pair, 1)
        prompt, prompt_layout = card("本次立绘提示词")
        self.note = textarea("可选，例如保留圆框眼镜和原表情，半身照补上深色长裤与帆布鞋。")
        self.note.setAccessibleName("本次立绘提示词")
        prompt_layout.addWidget(self.note)
        self.revise = QCheckBox("参考预览中的版本")
        self.revise.setChecked(True)
        self.submit = button("生成立绘", studio.submit_portrait, "primary")
        self.submit.setToolTip("生成时将选中的照片区域和风格参考发送到火山方舟。")
        prompt_layout.addLayout(horizontal(self.revise, None, self.submit))
        layout.addWidget(prompt)

    def toggle_brush(self, enabled):
        self.source.set_brush_mode(enabled)
        self.brush_bar.setVisible(enabled)
        self.photo_hint.setText("涂亮要保留的人，覆盖脸、衣服和可见的手脚。" if enabled else
                                "JPG / PNG / WebP · ≤20 MB · 最短边 ≥128 px")

    def set_project(self):
        self.mark.setChecked(False)
        self.revise.setChecked(True)
        self.note.clear()
        self.refresh_photo()
        self.refresh_versions()

    def refresh_photo(self):
        p = self.studio.project
        self.source.set_image(p.source, p.selection)
        self.refresh_controls()

    def refresh_controls(self):
        p, busy = self.studio.project, self.studio.busy
        exists = p.source.is_file()
        self.source_badge.setText("已选定人物" if p.selection.is_file() else ("已导入" if exists else "未导入"))
        self.upload.setEnabled(not busy)
        self.mark.setEnabled(exists and not busy)
        self.source.setEnabled(not busy)
        self.clear.setEnabled(p.selection.is_file() and not busy)
        self.submit.setEnabled(exists and not busy)
        self.note.setEnabled(not busy)
        selected = self.versions.currentData()
        self.approve.setEnabled(bool(selected and selected != p.approved) and not busy)
        self.revise.setEnabled(bool(selected) and not busy)
        self.versions.setEnabled(bool(selected) and not busy)
        self.zoom.setEnabled(bool(selected))

    def refresh_versions(self, chosen=None):
        p = self.studio.project
        previous = chosen or p.approved
        versions = p.portraits()
        with QSignalBlocker(self.versions):
            self.versions.clear()
            for number, version in zip(range(len(versions), 0, -1), versions):
                selected = " · 已选用" if version == p.approved else ""
                self.versions.addItem(f"版本 {number:02}{selected}", version)
            if not versions:
                self.versions.addItem("暂无立绘")
            index = self.versions.findData(previous)
            self.versions.setCurrentIndex(max(0, index))
        self.version_changed()

    def version_changed(self):
        p = self.studio.project
        version = self.versions.currentData()
        self.preview.set_image(p.portrait(version) if version else None)
        self.portrait_badge.setText("已选用" if version and version == p.approved else ("候选版本" if version else "待生成"))
        self.refresh_controls()


class MotionPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.frames = []
        self.pixmaps = {}
        self.drafts = {}
        self.key = None
        layout = page(self, "动作帧", "勾选所需动作。生成的透明 PNG 会按原桌宠的帧数和 90 毫秒节奏播放。")
        row = QHBoxLayout()
        row.setSpacing(12)
        sidebar, side_layout = card("动作预设")
        sidebar.setMinimumWidth(210)
        sidebar.setMaximumWidth(260)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("动作预设")
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setColumnCount(1)
        self.tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.tree.setMinimumHeight(228)
        palette = self.tree.palette()
        palette.setColor(QPalette.Highlight, QColor("#f5e4d7"))
        palette.setColor(QPalette.HighlightedText, QColor("#6b3422"))
        self.tree.setPalette(palette)
        self.items = {}
        groups = {}
        for motion in MOTIONS:
            if motion.group not in groups:
                group = QTreeWidgetItem(self.tree, [motion.group])
                group.setFlags(Qt.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                groups[motion.group] = group
            item = QTreeWidgetItem(groups[motion.group], [f"{motion.label}  ·  {motion.count}"])
            item.setData(0, Qt.UserRole, motion.key)
            item.setCheckState(0, Qt.Unchecked)
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.items[motion.key] = item
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(self.choose_action)
        self.tree.itemChanged.connect(self.update_batch)
        side_layout.addWidget(self.tree, 1)
        self.batch = button("生成勾选动作", lambda: studio.submit_motions(self.selected_keys()), "primary")
        self.batch_hint = label("可勾选多个动作", "small", wrap=True)
        side_layout.addWidget(self.batch_hint)
        side_layout.addWidget(self.batch)
        row.addWidget(sidebar)
        self.motion_badge = label("未生成", "badge")
        animation, preview_layout = card("逐帧预览", self.motion_badge)
        self.preview = Artboard("动作生成后，可播放或逐帧查看")
        self.preview.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.preview.setMinimumHeight(220)
        preview_layout.addWidget(self.preview, 1)
        self.status = label("", "small")
        self.actions = QComboBox()
        self.actions.setAccessibleName("动作版本")
        self.actions.setMinimumWidth(132)
        self.actions.currentIndexChanged.connect(self.choose_version)
        self.play = button("播放", self.toggle_play)
        self.previous = button("上一帧", partial(self.relative_frame, -1), "quiet")
        self.next = button("下一帧", partial(self.relative_frame, 1), "quiet")
        self.zoom = button("放大", lambda: studio.zoom_image(self.preview.pixmap, "动作帧预览"), "quiet")
        preview_layout.addLayout(horizontal(self.play, self.previous, self.next, self.status, None, self.zoom, self.actions))
        self.timeline = QListWidget()
        self.timeline.setAccessibleName("动作帧时间轴")
        self.timeline.setViewMode(QListView.IconMode)
        self.timeline.setFlow(QListView.LeftToRight)
        self.timeline.setWrapping(False)
        self.timeline.setResizeMode(QListView.Adjust)
        self.timeline.setMovement(QListView.Static)
        self.timeline.setIconSize(QSize(51, 51))
        self.timeline.setGridSize(QSize(61, 77))
        self.timeline.setFixedHeight(95)
        self.timeline.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.timeline.currentRowChanged.connect(self.scrub)
        self.timeline.itemClicked.connect(lambda *_: self.pause())
        preview_layout.addWidget(self.timeline)
        row.addWidget(animation, 1)
        layout.addLayout(row, 1)
        prompt, prompt_layout = card("本次动作提示词")
        self.note = textarea("可选，例如让眨眼幅度小一些，头和身体保持正面。")
        self.note.textChanged.connect(self.save_draft)
        self.note.setAccessibleName("本次动作提示词")
        self.direction = label("", "small", wrap=True)
        prompt_layout.addWidget(self.direction)
        prompt_layout.addWidget(self.note)
        self.submit = button("生成当前动作", lambda: studio.submit_motions([self.key]), "primary")
        prompt_layout.addLayout(horizontal(label("每个动作可单独修改提示词并重新生成。", "small"), None, self.submit))
        layout.addWidget(prompt)
        self.timer = QTimer(self, interval=FRAME_MS)
        self.timer.timeout.connect(self.tick)
        self.tree.setCurrentItem(self.items["idle_stand"])

    def set_project(self):
        self.drafts.clear()
        with QSignalBlocker(self.tree):
            for item in self.items.values():
                item.setCheckState(0, Qt.Unchecked)
            self.tree.setCurrentItem(self.items["idle_stand"])
        self.choose_action(self.tree.currentItem())
        self.refresh_catalog()

    def selected_keys(self):
        return [key for key, item in self.items.items() if item.checkState(0) == Qt.Checked]

    def update_batch(self):
        keys = self.selected_keys()
        sheets = sum(MOTION_BY_KEY[key].count // 16 for key in keys)
        self.batch_hint.setText(f"已勾选 {len(keys)} 个 · 预计生成 {sheets} 张" if keys else "可勾选多个动作")
        self.batch.setEnabled(bool(keys) and bool(self.studio.project.approved) and not self.studio.busy)

    def refresh_catalog(self):
        p, busy = self.studio.project, self.studio.busy
        with QSignalBlocker(self.tree):
            for motion in MOTIONS:
                available = bool(p.motion_paths(motion.key))
                self.items[motion.key].setText(0, f"{motion.label}  ·  {motion.count}  {'✓' if available else ''}")
        self.note.setEnabled(bool(p.approved) and not busy)
        self.submit.setEnabled(bool(p.approved and self.key) and not busy)
        self.actions.setEnabled(self.actions.count() > 0 and not busy)
        self.update_batch()

    def choose_action(self, current, *_):
        if current is None or not current.data(0, Qt.UserRole):
            return
        self.key = current.data(0, Qt.UserRole)
        motion = MOTION_BY_KEY[self.key]
        self.direction.setText(f"{motion.label} · {motion.direction}")
        p = self.studio.project
        active = p.motion_paths(self.key)
        info = read_json(active[0].parent / "generation.json") if active else {}
        note = self.drafts.setdefault(self.key, info.get("note", ""))
        with QSignalBlocker(self.note):
            self.note.setPlainText(note)
        self.refresh_versions()

    def save_draft(self):
        if self.key:
            self.drafts[self.key] = self.note.toPlainText()

    def refresh_versions(self):
        if not self.key:
            return
        p = self.studio.project
        versions = p.motion_versions(self.key)
        active = p.motion_paths(self.key)
        active_id = active[0].parent.name if active else None
        with QSignalBlocker(self.actions):
            self.actions.clear()
            for number, folder in zip(range(len(versions), 0, -1), versions):
                self.actions.addItem(f"版本 {number:02}", folder.name)
            index = self.actions.findData(active_id)
            self.actions.setCurrentIndex(index)
            self.actions.setPlaceholderText("暂无动作版本")
        self.load_frames(active)
        self.refresh_catalog()

    def choose_version(self):
        if version := self.actions.currentData():
            self.studio.project.select_motion(self.key, version)
            paths = self.studio.project.motion_paths(self.key)
            if paths:
                self.note.setPlainText(read_json(paths[0].parent / "generation.json").get("note", ""))
            self.load_frames(paths)

    def load_frames(self, frames):
        self.pause()
        self.frames = frames
        self.pixmaps.clear()
        motion = MOTION_BY_KEY[self.key]
        if frames:
            self.motion_badge.setText(f"{motion.label} · {len(frames)} 帧")
        else:
            self.motion_badge.setText("未生成" if self.studio.project.approved else "先选用立绘")
        with QSignalBlocker(self.timeline):
            self.timeline.clear()
            for index, path in enumerate(frames):
                preview = QPixmap(str(path)).scaled(51, 51, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.timeline.addItem(QListWidgetItem(QIcon(preview), f"{index + 1:02}"))
            if frames:
                self.timeline.setCurrentRow(0)
        self.play.setEnabled(bool(frames))
        self.previous.setEnabled(bool(frames))
        self.next.setEnabled(bool(frames))
        self.zoom.setEnabled(bool(frames))
        self.render_frame(0)

    def render_frame(self, index):
        if self.frames:
            if index not in self.pixmaps:
                self.pixmaps[index] = QPixmap(str(self.frames[index]))
            self.preview.set_pixmap(self.pixmaps[index])
            self.status.setText(f"{index + 1:02}/{len(self.frames):02} 帧")
        else:
            self.preview.set_image()
            self.status.setText("")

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
            self.timer.start()
            self.play.setText("暂停")

    def pause(self):
        self.timer.stop()
        self.play.setText("播放")

    def tick(self):
        index = (self.timeline.currentRow() + 1) % len(self.frames)
        with QSignalBlocker(self.timeline):
            self.timeline.setCurrentRow(index)
        self.render_frame(index)


class DesktopPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = page(self, "放到桌面", "像参考桌宠一样置顶显示，支持拖动、点击动作和托盘控制。")
        row = QHBoxLayout()
        row.setSpacing(12)
        self.available = label("等待立绘", "badge")
        preview_card, preview_layout = card("桌宠预览", self.available)
        self.preview = Artboard("选用立绘后，可在桌面启动桌宠")
        preview_layout.addWidget(self.preview, 1)
        self.assets = label("", "small", wrap=True)
        preview_layout.addWidget(self.assets)
        row.addWidget(preview_card, 1)
        controls, control_layout = card("运行设置")
        self.scale = QComboBox()
        self.opacity = QComboBox()
        for widget, values, selected in ((self.scale, SCALE_OPTIONS, 100), (self.opacity, OPACITY_OPTIONS, 100)):
            for value in values:
                widget.addItem(f"{value}%", value)
            widget.setCurrentIndex(widget.findData(selected))
        self.scale.setAccessibleName("桌宠大小")
        self.opacity.setAccessibleName("桌宠透明度")
        self.scale.currentIndexChanged.connect(lambda: self.apply_live())
        self.opacity.currentIndexChanged.connect(lambda: self.apply_live())
        control_layout.addLayout(horizontal(label("大小"), None, self.scale))
        control_layout.addLayout(horizontal(label("透明度"), None, self.opacity))
        self.through = QCheckBox("窗口穿透")
        self.through.toggled.connect(lambda: self.apply_live())
        control_layout.addWidget(self.through)
        control_layout.addWidget(label("开启后可通过双击托盘图标恢复桌宠交互。", "small", wrap=True))
        icon_box, icon_layout = card(style="warmCard")
        self.tray = label("")
        self.tray.setFixedSize(38, 38)
        icon_layout.addLayout(horizontal(self.tray, label("任务栏通知区域图标", "cardTitle"), None))
        icon_layout.addLayout(horizontal(button("选择图片", studio.choose_icon), button("使用立绘", studio.reset_icon, "quiet"), None))
        control_layout.addWidget(icon_box)
        control_layout.addStretch()
        self.start = button("启动桌宠", studio.activate_pet, "primary")
        self.stop = button("收起桌宠", studio.stop_pet)
        control_layout.addLayout(horizontal(self.start, self.stop, None))
        self.save = button("保存为默认启动项", studio.save_pet_defaults, "quiet")
        control_layout.addLayout(horizontal(self.save, None))
        row.addWidget(controls, 1)
        layout.addLayout(row, 1)
        layout.addWidget(label("桌宠上右键可指定动作、调整大小和透明度。开机自动运行可在 Windows 安装向导中勾选。", "small", wrap=True))

    def sync_settings(self):
        pet = self.studio.pet
        saved = self.studio.library.settings.get("pet_defaults", {})
        scale = pet.scale if pet.project else saved.get("scale", 100)
        opacity = pet.opacity if pet.project else saved.get("opacity", 100)
        through = pet.through if pet.project else saved.get("through", False)
        with QSignalBlocker(self.scale), QSignalBlocker(self.opacity), QSignalBlocker(self.through):
            self.scale.setCurrentIndex(max(0, self.scale.findData(scale)))
            self.opacity.setCurrentIndex(max(0, self.opacity.findData(opacity)))
            self.through.setChecked(bool(through))

    def apply_live(self):
        pet = self.studio.pet
        if pet.project:
            pet.set_scale(self.scale.currentData())
            pet.set_opacity(self.opacity.currentData())
            pet.set_through(self.through.isChecked())

    def refresh(self):
        p = self.studio.project
        active = self.studio.pet.project
        current = active is not None and active.id == p.id
        stand = p.motion_paths("idle_stand")
        portrait = p.portrait(p.approved) if p.approved else None
        frame = stand[0] if stand else portrait
        self.preview.set_image(frame)
        icon = p.custom_icon if p.custom_icon.is_file() else frame
        pixmap = QPixmap(str(icon or ASSETS / "logo.png"))
        self.tray.setPixmap(pixmap.scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        count = sum(bool(p.motion_paths(motion.key)) for motion in MOTIONS)
        self.assets.setText(f"已生成 {count}/{len(MOTIONS)} 个动作。" if portrait else "")
        self.available.setText("运行中" if current else ("可启动" if portrait else "等待立绘"))
        self.start.setEnabled(portrait is not None)
        self.stop.setEnabled(active is not None)
        self.save.setEnabled(active is not None)
