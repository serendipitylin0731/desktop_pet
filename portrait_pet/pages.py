from functools import partial

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QSizePolicy, QSlider, QSpinBox, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .catalog import ASSETS, INTERVAL_LIMITS, MOTIONS, MOTION_BY_KEY, OPACITY_RANGE, SCALE_RANGE, generation_order, percent_value
from .player import FramePlayer
from .store import read_json
from .tray import pet_tray_icon
from .widgets import Artboard, PercentSlider, button, card, combo, draw_spinner, horizontal, label, textarea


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
        self.input_limits = "JPG / PNG / WebP · ≤20 MB · 最短边 ≥128 px · ≤3600 万像素"
        self.photo_hint = label(self.input_limits, "small", wrap=True)
        left_layout.addWidget(self.photo_hint)
        self.portrait_badge = label("待生成", "badge")
        right, right_layout = card("立绘预览", self.portrait_badge)
        self.preview = Artboard("生成后可在这里查看透明立绘")
        right_layout.addWidget(self.preview, 1)
        self.versions = combo("立绘版本")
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
        self.photo_hint.setText("涂亮要保留的人，覆盖脸、衣服和可见的手脚。" if enabled else self.input_limits)

    def set_project(self, portrait):
        self.mark.setChecked(False)
        self.revise.setChecked(True)
        self.note.clear()
        self.source.set_pixmap(QPixmap.fromImage(portrait.photo))
        self.source.overlay = portrait.overlay
        self.fill_versions(portrait.versions, portrait.approved, portrait.approved)
        self.preview.set_pixmap(QPixmap.fromImage(portrait.preview))
        self.note.setPlainText(portrait.note)
        self.set_version_badge(portrait.approved)
        self.set_controls(not portrait.photo.isNull(), not portrait.overlay.isNull(), portrait.approved)

    def refresh_photo(self):
        p = self.studio.project
        self.source.set_image(p.source, p.selection)
        self.refresh_controls()

    def refresh_controls(self):
        p = self.studio.project
        self.set_controls(p.source.is_file(), p.selection.is_file(), p.approved)

    def set_controls(self, exists, has_selection, approved):
        busy = self.studio.busy
        self.source_badge.setText("已选定人物" if has_selection else ("已导入" if exists else "未导入"))
        self.upload.setEnabled(not busy)
        self.mark.setEnabled(exists and not busy)
        self.source.setEnabled(not busy)
        self.clear.setEnabled(has_selection and not busy)
        self.submit.setEnabled(exists and not busy)
        self.note.setEnabled(not busy)
        selected = self.versions.currentData()
        self.approve.setEnabled(bool(selected and selected != approved) and not busy)
        self.revise.setEnabled(bool(selected) and not busy)
        self.versions.setEnabled(bool(selected) and not busy)
        self.zoom.setEnabled(bool(selected))

    def refresh_versions(self, chosen=None):
        p = self.studio.project
        approved = p.approved
        self.fill_versions(p.portraits(), approved, chosen or approved)
        self.version_changed()

    def fill_versions(self, versions, approved, previous):
        with QSignalBlocker(self.versions):
            self.versions.clear()
            for number, version in zip(range(len(versions), 0, -1), versions):
                selected = " · 已选用" if version == approved else ""
                self.versions.addItem(f"版本 {number:02}{selected}", version)
            if not versions:
                self.versions.addItem("暂无立绘")
            index = self.versions.findData(previous)
            self.versions.setCurrentIndex(max(0, index))

    def version_changed(self):
        p = self.studio.project
        version = self.versions.currentData()
        self.preview.set_image(p.portrait(version) if version else None)
        if version:
            self.note.setPlainText(p.portrait_info(version).get("note", ""))
        self.set_version_badge(p.approved)
        self.refresh_controls()

    def set_version_badge(self, approved):
        version = self.versions.currentData()
        self.portrait_badge.setText("已选用" if version and version == approved else ("候选版本" if version else "待生成"))


class MotionCheckDelegate(QStyledItemDelegate):
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.data(Qt.UserRole + 1):
            option.features &= ~QStyleOptionViewItem.HasCheckIndicator
            return
        # Keep the row available for inspecting the motion while its checkbox is locked.
        if option.features & QStyleOptionViewItem.HasCheckIndicator and not index.flags() & Qt.ItemIsUserCheckable:
            option.state &= ~QStyle.State_Enabled

    def editorEvent(self, event, model, option, index):
        if (event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick)
                and event.button() == Qt.LeftButton and not index.flags() & Qt.ItemIsUserCheckable
                and index.data(Qt.CheckStateRole) is not None):
            opt = QStyleOptionViewItem(option)
            self.initStyleOption(opt, index)
            indicator = opt.widget.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, opt, opt.widget)
            if indicator.contains(event.position().toPoint()):
                return True
        return super().editorEvent(event, model, option, index)


class MotionPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.drafts = {}
        self.key = None
        layout = page(self, "动作帧", "为指定服装生成动作，通过时间轴逐帧查看透明 PNG。")
        self.outfits = combo("动作适用服装")
        self.outfits.setMinimumWidth(164)
        self.outfits.currentIndexChanged.connect(self.choose_outfit)
        layout.addLayout(horizontal(label("为这套服装制作动作", "section"), self.outfits, None))
        row = QHBoxLayout()
        row.setSpacing(12)
        sidebar, side_layout = card("动作预设")
        sidebar.setMinimumWidth(350)
        sidebar.setMaximumWidth(370)
        ring_path = str(ASSETS / "motion-generated.svg")
        self.generated_icon = QIcon(ring_path)
        self.generated_icon.addFile(ring_path, QSize(), QIcon.Selected)
        legend = horizontal(spacing=5)
        for icon, caption in ((QIcon(str(ASSETS / "motion-queued.svg")), "待生成"),
                              (self.generated_icon, "已生成")):
            mark = label("")
            mark.setPixmap(icon.pixmap(QSize(18, 18), self.devicePixelRatioF()))
            legend.addWidget(mark)
            legend.addWidget(label(caption, "small"))
            legend.addSpacing(5)
        legend.addStretch()
        side_layout.addLayout(legend)
        self.tree = QTreeWidget()
        self.tree.setObjectName("motionCatalog")
        self.tree.setAccessibleName("动作预设")
        self.tree.setHeaderLabels(["批量制作", "桌面播放"])
        self.tree.setIndentation(10)
        self.tree.setColumnCount(2)
        self.tree.setItemDelegateForColumn(0, MotionCheckDelegate(self.tree))
        self.tree.setIconSize(QSize(20, 20))
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 68)
        self.tree.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)
        self.tree.setMinimumHeight(228)
        self.items = {}
        self.play_buttons = {}
        self.group_buttons = {}
        self.generated = set()
        self.queued = set()
        self.running = None
        self.spinner_angle = 0
        self.spinner_timer = QTimer(self, interval=50)
        self.spinner_timer.timeout.connect(self.spin_row)
        groups = {}
        for motion in MOTIONS:
            if motion.group not in groups:
                group = QTreeWidgetItem(self.tree, [motion.group])
                group.setFlags(Qt.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                groups[motion.group] = group
                select = button("全选本组", partial(self.select_group, motion.group), "groupSelect")
                select.setAccessibleName(f"全选{motion.group}")
                select.setToolTip("勾选本组待制作动作，并补选所需的待机")
                self.tree.setItemWidget(group, 1, select)
                self.group_buttons[motion.group] = select
            item = QTreeWidgetItem(groups[motion.group], [f"{motion.label}  ·  {motion.count}"])
            item.setData(0, Qt.UserRole, motion.key)
            item.setCheckState(0, Qt.Unchecked)
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.items[motion.key] = item
            play = button("未生成", style="playback")
            play.setCheckable(True)
            play.setAccessibleName(f"{motion.group} · {motion.label}桌面播放")
            play.toggled.connect(partial(self.toggle_playback, motion.key))
            self.tree.setItemWidget(item, 1, play)
            self.play_buttons[motion.key] = play
        self.tree.expandAll()
        self.tree.currentItemChanged.connect(self.choose_action)
        self.tree.itemChanged.connect(self.update_batch)
        side_layout.addWidget(self.tree, 1)
        self.batch = button("生成勾选动作", lambda: studio.submit_motions(self.selected_keys(), batch=True), "primary")
        self.batch_hint = label("可勾选多个动作", "small", wrap=True)
        side_layout.addWidget(self.batch_hint)
        side_layout.addWidget(self.batch)
        row.addWidget(sidebar)
        self.motion_badge = label("未生成", "badge")
        animation, preview_layout = card("逐帧预览", self.motion_badge)
        self.actions = combo("动作版本")
        self.actions.setMinimumWidth(138)
        self.actions.currentIndexChanged.connect(self.choose_version)
        self.player = FramePlayer("动作生成后，可播放或逐帧查看",
                                  zoom_title="动作帧预览", selection=self.actions)
        preview_layout.addWidget(self.player, 1)
        row.addWidget(animation, 1)
        layout.addLayout(row, 1)
        prompt, prompt_layout = card("本次动作提示词")
        self.note = textarea("")
        self.note.textChanged.connect(self.save_draft)
        self.note.setAccessibleName("本次动作提示词")
        self.direction = label("", "small", wrap=True)
        prompt_layout.addWidget(self.direction)
        prompt_layout.addWidget(self.note)
        self.submit = button("生成当前动作", lambda: studio.submit_motions([self.key]), "primary")
        prompt_layout.addLayout(horizontal(label("每个动作可单独修改提示词并重新生成。", "small"), None, self.submit))
        layout.addWidget(prompt)

    @property
    def sprite(self):
        outfit = self.studio.project.outfit(self.outfits.currentData())
        return outfit.sprite if outfit else None

    def set_project(self):
        self.drafts.clear()
        with QSignalBlocker(self.tree):
            for item in self.items.values():
                item.setCheckState(0, Qt.Unchecked)
            self.tree.setCurrentItem(self.items["idle_stand"])
        self.refresh_outfits(self.studio.project.desktop_outfit().id)

    def refresh_outfits(self, preferred=None):
        project = self.studio.project
        selected = preferred or self.outfits.currentData()
        with QSignalBlocker(self.outfits):
            self.outfits.clear()
            for outfit in project.outfits():
                if outfit.sprite:
                    self.outfits.addItem(outfit.name, outfit.id)
            if not self.outfits.count():
                self.outfits.setPlaceholderText("请先选用立绘")
            self.outfits.setCurrentIndex(max(0, self.outfits.findData(selected)))
        self.choose_outfit()

    def choose_outfit(self):
        with QSignalBlocker(self.tree):
            for item in self.items.values():
                item.setCheckState(0, Qt.Unchecked)
        self.choose_action(self.tree.currentItem())

    def selected_keys(self):
        return [key for key, item in self.items.items() if key not in self.generated and item.checkState(0) == Qt.Checked]

    def select_group(self, group):
        if self.studio.busy or not self.sprite:
            return
        requested = [motion.key for motion in MOTIONS if motion.group == group]
        plan = generation_order(requested, self.generated, MOTION_BY_KEY, batch=True)
        with QSignalBlocker(self.tree):
            for key in plan:
                self.items[key].setCheckState(0, Qt.Checked)
        self.update_batch()

    def update_batch(self):
        sprite = self.sprite
        busy = self.studio.busy
        available = set(self.generated)
        with QSignalBlocker(self.tree):
            for motion in MOTIONS:
                key = motion.key
                item = self.items[key]
                flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                missing = [MOTION_BY_KEY[d].label for d in motion.dependencies if d not in available]
                hint = "请先勾选或完成" + "、".join(f"「{name}」" for name in missing) if missing else ""
                if not sprite:
                    hint = "请先选用这套服装的立绘"
                if key in self.generated:
                    item.setData(0, Qt.CheckStateRole, None)
                    description = "已生成"
                else:
                    if hint:
                        item.setCheckState(0, Qt.Unchecked)
                    elif not busy:
                        flags |= Qt.ItemIsUserCheckable
                    if item.checkState(0) == Qt.Checked:
                        available.add(key)
                    description = hint or "未生成"
                if key == self.running:
                    description = "正在生成"
                elif key in self.queued:
                    description = "等待生成"
                item.setFlags(flags)
                item.setData(0, Qt.AccessibleDescriptionRole, description)
                item.setToolTip(0, hint or ("已生成，可单独修改" if key in self.generated else ""))
        keys = self.selected_keys()
        for group, select in self.group_buttons.items():
            pending = [m.key for m in MOTIONS if m.group == group and m.key not in self.generated]
            remaining = any(key not in keys for key in pending)
            caption = "已全选" if pending else "均已生成"
            select.setText("全选本组" if remaining else caption)
            select.setEnabled(bool(sprite) and remaining and not busy)
        self.batch_hint.setText(f"已勾选 {len(keys)} 个 · 预计生成 {len(keys)} 张" if keys else "先勾选所需的待机，再勾选动作")
        self.batch.setEnabled(bool(keys and sprite) and not busy)
        if self.key:
            motion = MOTION_BY_KEY[self.key]
            missing = [d for d in motion.dependencies if d not in self.generated]
            dependency = "依赖：" + "、".join(MOTION_BY_KEY[d].label for d in motion.dependencies) if motion.dependencies else "依赖：已选用的服装立绘"
            self.direction.setText(f"{motion.label} · {motion.direction}  {dependency}")
            can_submit = bool(sprite) and all(d in keys for d in missing)
            self.submit.setEnabled(can_submit and not busy)
            self.submit.setToolTip("" if can_submit else self.items[self.key].toolTip(0))
            self.submit.setText(f"生成依赖及当前动作（{1 + len(missing)} 项）" if can_submit and missing else "生成当前动作")

    def refresh_catalog(self):
        p, busy = self.studio.project, self.studio.busy
        sprite = self.sprite
        self.outfits.setEnabled(bool(sprite) and not busy)
        self.generated = {m.key for m in MOTIONS if sprite and p.motion_paths(m.key, sprite)}
        with QSignalBlocker(self.tree):
            for key in self.items:
                self.update_row(key, sprite)
        self.note.setEnabled(bool(sprite) and not busy)
        self.actions.setEnabled(self.actions.count() > 0 and not busy)
        self.update_batch()

    def update_row(self, key, sprite):
        done = key in self.generated
        item = self.items[key]
        if key != self.running:
            item.setIcon(0, self.generated_icon if done else QIcon())
        if not done and item.data(0, Qt.CheckStateRole) is None:
            item.setCheckState(0, Qt.Unchecked)
        play = self.play_buttons[key]
        enabled = done and self.studio.project.playback_enabled(sprite, key)
        with QSignalBlocker(play):
            play.setChecked(enabled)
        play.setText(("开启" if enabled else "关闭") if done else "未生成")
        play.setToolTip("允许桌宠播放此动作" if done else "生成后可设置桌面播放")
        play.setEnabled(done and not self.studio.busy)

    def toggle_playback(self, key, enabled):
        project, sprite = self.studio.project, self.sprite
        if key not in self.generated or self.studio.busy:
            return
        try:
            project.set_playback(sprite, key, enabled)
        except (OSError, ValueError) as error:
            self.studio.status(f"无法保存播放设置。{error}", True)
        with QSignalBlocker(self.tree):
            self.update_row(key, sprite)
        pet = self.studio.pet
        if pet.project is project and pet.sprite == sprite:
            pet.refresh_assets()

    def queue_motions(self, keys):
        self.queued = set(keys)
        self.update_badge()

    @Slot(str)
    def motion_started(self, key):
        self.running = key
        with QSignalBlocker(self.tree):
            self.items[key].setData(0, Qt.UserRole + 1, True)
        self.spin_row()
        self.spinner_timer.start()
        self.update_batch()
        self.update_badge()

    def spin_row(self):
        side = self.tree.iconSize().width()
        ratio = self.devicePixelRatioF()
        image = QPixmap(round(side * ratio), round(side * ratio))
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.transparent)
        with QPainter(image) as painter:
            draw_spinner(painter, QRect(0, 0, side, side), self.spinner_angle)
        self.spinner_angle = (self.spinner_angle - 18) % 360
        with QSignalBlocker(self.tree):
            self.items[self.running].setIcon(0, QIcon(image))

    def stop_spinner(self):
        self.spinner_timer.stop()
        if self.running:
            self.items[self.running].setData(0, Qt.UserRole + 1, None)
        self.running = None

    def clear_queue(self):
        self.queued.clear()
        with QSignalBlocker(self.tree):
            self.stop_spinner()
        self.update_badge()

    @Slot(str)
    def motion_saved(self, key):
        with QSignalBlocker(self.tree):
            if self.running == key:
                self.stop_spinner()
        self.queued.discard(key)
        self.generated.add(key)
        if key == self.key:
            self.refresh_versions()
            return
        with QSignalBlocker(self.tree):
            self.update_row(key, self.sprite)
        self.update_batch()

    def choose_action(self, current, *_):
        if current is None or not current.data(0, Qt.UserRole):
            return
        self.key = current.data(0, Qt.UserRole)
        motion = MOTION_BY_KEY[self.key]
        self.note.setPlaceholderText(f"可选，例如：{motion.timing_hint}")
        with QSignalBlocker(self.note):
            self.note.setPlainText(self.draft(self.key))
        self.refresh_versions()

    def draft(self, key):
        sprite = self.sprite
        token = (sprite, key)
        if token not in self.drafts:
            paths = self.studio.project.motion_paths(key, sprite) if sprite else []
            info = read_json(paths[0].parent / "generation.json") if paths else {}
            self.drafts[token] = info.get("note", "")
        return self.drafts[token]

    def save_draft(self):
        if self.key:
            self.drafts[(self.sprite, self.key)] = self.note.toPlainText()

    def refresh_versions(self):
        if not self.key:
            return
        p = self.studio.project
        sprite = self.sprite
        versions = p.motion_versions(self.key, sprite) if sprite else []
        active = p.motion_paths(self.key, sprite) if sprite else []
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
            self.studio.project.select_motion(self.key, version, self.sprite)
            paths = self.studio.project.motion_paths(self.key, self.sprite)
            if paths:
                self.note.setPlainText(read_json(paths[0].parent / "generation.json").get("note", ""))
            self.load_frames(paths)

    def load_frames(self, frames):
        motion = MOTION_BY_KEY[self.key]
        self.player.timer.setInterval(motion.frame_ms)
        self.player.set_frames(self.studio.project.playback_frames(self.key, self.sprite, frames))
        self.update_badge()

    def update_badge(self):
        if not self.key:
            return
        if self.key == self.running:
            status = "正在生成"
        elif self.key in self.queued:
            status = "等待生成"
        elif self.player.frames:
            status = f"{len(self.player.frames)} 帧"
        else:
            status = "未生成" if self.sprite else "先选用立绘"
        self.motion_badge.setText(f"{MOTION_BY_KEY[self.key].label} · {status}")

    def pause(self):
        self.player.pause()


class DesktopPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = page(self, "放到桌面", "桌宠会置顶显示。拖动可以移动位置，单击播放动作。")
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
        self.scale = PercentSlider("桌宠大小", SCALE_RANGE)
        self.opacity = PercentSlider("桌宠透明度", OPACITY_RANGE)
        self.scale.valueChanged.connect(lambda value: self.apply_live(studio.pet.set_scale, value))
        self.opacity.valueChanged.connect(lambda value: self.apply_live(studio.pet.set_opacity, value))
        for title, control in (("大小", self.scale), ("透明度", self.opacity)):
            row_layout = horizontal(label(title))
            row_layout.addWidget(control, 1)
            control_layout.addLayout(row_layout)
        self.through = QCheckBox("窗口穿透")
        self.through.toggled.connect(lambda value: self.apply_live(studio.pet.set_through, value))
        studio.pet.appearance_changed.connect(self.sync_live)
        control_layout.addWidget(self.through)
        control_layout.addWidget(label("开启后可通过双击托盘图标恢复桌宠交互。", "small", wrap=True))
        control_layout.addWidget(label("自动行为 · 平均间隔", "cardTitle"))
        self.intervals = {}
        for kind, title in (("action", "触发动作"), ("posture", "变换姿势"), ("outfit", "切换服装")):
            field = QSpinBox()
            field.setRange(*INTERVAL_LIMITS)
            field.setSuffix(" 秒")
            field.setAccessibleName(f"{title}平均间隔")
            field.setKeyboardTracking(False)
            field.valueChanged.connect(partial(self.change_interval, kind))
            self.intervals[kind] = field
            control_layout.addLayout(horizontal(label(title), None, field))
        self.interval_hint = label("", "small", wrap=True)
        control_layout.addWidget(self.interval_hint)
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
        current = pet.project is self.studio.project
        scale = pet.scale if current else saved.get("scale", 100)
        opacity = pet.opacity if current else saved.get("opacity", 100)
        through = pet.through if current else saved.get("through", False)
        with QSignalBlocker(self.scale), QSignalBlocker(self.opacity), QSignalBlocker(self.through):
            self.scale.setValue(percent_value(scale, SCALE_RANGE))
            self.opacity.setValue(percent_value(opacity, OPACITY_RANGE))
            self.through.setChecked(bool(through))

    def sync_live(self):
        if self.isVisible() and self.studio.pet.project is self.studio.project:
            self.sync_settings()

    def apply_live(self, setter, value):
        if self.studio.pet.project is self.studio.project:
            setter(value)

    def change_interval(self, kind, seconds):
        p = self.studio.project
        if not self.intervals[kind].isEnabled():
            return
        try:
            p.set_mean_interval(kind, seconds)
        except (ValueError, OSError) as error:
            with QSignalBlocker(self.intervals[kind]):
                self.intervals[kind].setValue(p.mean_interval(kind))
            self.studio.status(f"无法保存平均间隔。{error}", True)
            return
        if self.studio.pet.project is p:
            self.studio.pet.schedule(kind)

    def refresh(self):
        p = self.studio.project
        active = self.studio.pet.project
        current = active is not None and active.id == p.id
        sprite = self.studio.pet.sprite if current else p.desktop_outfit().sprite
        stand = p.motion_paths("idle_stand", sprite)
        portrait = p.portrait(sprite) if sprite else None
        frame = stand[0] if stand else portrait
        self.preview.set_image(frame)
        icon = self.studio.pet.tray.icon() if current else pet_tray_icon(p, frame)
        self.tray.setPixmap(icon.pixmap(38, 38))
        available = {m.key for m in MOTIONS if sprite and p.motion_paths(m.key, sprite)}
        count = len(available)
        can_sit = bool(self.studio.pet.paths.get("idle_sit")) if current else "idle_sit" in available and p.playback_enabled(sprite, "idle_sit")
        outfit_id = self.studio.pet.outfit_id if current else p.desktop_outfit().id
        can_change = bool(sprite and p.other_outfits(outfit_id, sprite))
        hints = ["每次等待在平均值上下浮动 20%。"]
        if not can_sit:
            hints.append("生成并开启当前服装的坐姿待机后可调整换姿。")
        if not can_change:
            hints.append("有两套可穿服装后可调整换装。")
        self.interval_hint.setText("".join(hints))
        for kind, field in self.intervals.items():
            with QSignalBlocker(field):
                field.setValue(p.mean_interval(kind))
                field.setEnabled({"action": True, "posture": can_sit, "outfit": can_change}[kind])
        self.assets.setText(f"已生成 {count}/{len(MOTIONS)} 个动作。" if portrait else "")
        self.available.setText("运行中" if current else ("可启动" if portrait else "等待立绘"))
        self.start.setText("重新部署" if current else ("切换到桌面" if active else "启动桌宠"))
        self.start.setEnabled(portrait is not None)
        self.stop.setEnabled(current)
        self.save.setEnabled(current)
