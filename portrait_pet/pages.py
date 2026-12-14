from functools import partial

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QHBoxLayout, QHeaderView, QSizePolicy, QSlider, QSpinBox, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .catalog import ASSETS, INTERVAL_LIMITS, MOTIONS, MOTION_BY_KEY, OPACITY_RANGE, SCALE_RANGE, generation_order, percent_value
from .player import FramePlayer
from .tray import pet_tray_icon
from .widgets import Artboard, GenerationButton, PercentSlider, button, card, combo, draw_spinner, horizontal, label, textarea


def page(parent, title, help_text):
    parent.setObjectName("workflowPage")
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
    layout.addWidget(label(title, "title"))
    layout.addWidget(label(help_text, "muted", wrap=True))
    return layout


def sync_summary(missing, stale):
    parts = []
    if stale:
        parts.append(f"{len(stale)} 个动作需重新同步")
    if missing - stale:
        parts.append(f"{len(missing - stale)} 个动作待同步")
    return "，".join(parts)


class PortraitPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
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
        self.show_mask = button("显示涂抹区", style="toggle")
        self.show_mask.setCheckable(True)
        self.show_mask.toggled.connect(self.toggle_mask)
        left_layout.addLayout(horizontal(self.upload, self.mark, self.show_mask, None))
        self.brush_bar = QWidget()
        brush_layout = horizontal(label("笔刷大小", "small"))
        brush_layout.setContentsMargins(0, 0, 0, 0)
        brush = QSlider(Qt.Horizontal)
        brush.setRange(12, 110)
        brush.setValue(35)
        brush.valueChanged.connect(lambda value: setattr(self.source, "brush", value))
        brush_layout.addWidget(brush)
        brush_layout.addWidget(self.clear)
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
        self.sync_status = label("", "small", wrap=True)
        right_layout.addWidget(self.sync_status)
        pair.addWidget(left, 1)
        pair.addWidget(right, 1)
        layout.addLayout(pair, 1)
        prompt, prompt_layout = card("本次立绘提示词")
        self.note = textarea("选填，可分行写要求。例如去掉刘海，头发从两侧自然披到肩前，保留眼镜。")
        self.note.setAccessibleName("本次立绘提示词")
        prompt_layout.addWidget(self.note)
        self.revise = QCheckBox("参考预览中的版本")
        self.revise.setChecked(True)
        self.revise.setToolTip("填写要求后只修改当前预览立绘。取消勾选可从照片重新生成。")
        self.submit = GenerationButton(studio, "生成立绘", studio.submit_portrait, hint="生成一个新的立绘候选版本，可反复调整提示词。")
        self.has_photo = False
        self.revise.toggled.connect(self.update_submit)
        self.note.textChanged.connect(self.update_submit)
        self.sync = GenerationButton(studio, "同步动作", studio.sync_outfit_motions, style="")
        prompt_layout.addLayout(horizontal(self.revise, None, self.submit, self.sync))
        layout.addWidget(prompt)

    def editing_preview(self):
        return bool(self.revise.isChecked() and self.versions.currentData() and self.note.toPlainText().strip())

    def update_submit(self):
        if self.editing_preview():
            self.submit.update_state(True, "按预览修改", "只发送当前立绘，按提示词修改并逐项审核。")
        else:
            self.submit.update_state(self.has_photo)

    def toggle_brush(self, enabled):
        self.source.set_brush_mode(enabled)
        self.brush_bar.setVisible(enabled)
        self.source.update()
        self.photo_hint.setText("涂亮要保留的人，覆盖脸、衣服和可见的手脚。" if enabled else self.input_limits)

    def toggle_mask(self, visible):
        self.source.overlay_visible = visible
        self.show_mask.setText("隐藏涂抹区" if visible else "显示涂抹区")
        self.source.update()

    def set_project(self, portrait):
        self.show_mask.setChecked(False)
        self.mark.setChecked(False)
        self.revise.setChecked(True)
        self.note.clear()
        self.source.set_pixmap(QPixmap.fromImage(portrait.photo))
        self.source.overlay = portrait.overlay
        self.fill_versions(portrait.versions, portrait.approved, portrait.selected)
        self.preview.set_pixmap(QPixmap.fromImage(portrait.preview))
        self.note.setPlainText(portrait.note)
        self.set_version_badge(portrait.approved)
        self.set_controls(not portrait.photo.isNull(), not portrait.overlay.isNull(), portrait.approved)

    def refresh_photo(self):
        p = self.studio.project
        self.show_mask.setChecked(False)
        self.source.set_image(*p.photo_paths(self.studio.wardrobe_page.selected_id()))
        self.refresh_controls()

    def refresh_controls(self):
        p = self.studio.project
        outfit_id = self.studio.wardrobe_page.selected_id()
        source, mask = p.photo_paths(outfit_id)
        approved = p.outfit(outfit_id).sprite
        self.set_controls(source.is_file(), mask.is_file(), approved)
        selected = self.versions.currentData()
        notes = p.motion_notes()
        missing, stale = p.motion_sync_status(outfit_id, selected, notes)
        summary = sync_summary(missing, stale)
        if missing and selected != approved:
            summary = f"选用此版本后，{summary}。"
        if selected and notes and not missing:
            summary = "此版本的动作已同步"
        self.sync_status.setText(summary)
        self.sync_status.setVisible(bool(summary))
        caption = "重新同步动作" if stale else "同步动作"
        self.sync.update_state(bool(missing) and selected == approved, f"{caption}（{len(missing)}）" if missing else None,
                               summary or "为已选用的立绘补齐这只桌宠已有的动作。")

    def set_controls(self, exists, has_selection, approved):
        busy = self.studio.busy
        self.source_badge.setText("已选定人物" if has_selection else ("已导入" if exists else "未导入"))
        self.upload.setEnabled(not busy)
        self.mark.setEnabled(exists and not busy)
        self.source.setEnabled(not busy)
        self.clear.setEnabled(has_selection and not busy)
        self.show_mask.setEnabled(has_selection)
        self.has_photo = exists
        self.update_submit()
        self.note.setEnabled(not busy)
        selected = self.versions.currentData()
        self.approve.setEnabled(bool(selected and selected != approved) and not busy)
        self.revise.setEnabled(bool(selected) and not busy)
        self.versions.setEnabled(bool(selected) and not busy)
        self.zoom.setEnabled(bool(selected) and self.studio.job_button is not self.submit)

    def refresh_versions(self, chosen=None):
        p = self.studio.project
        outfit_id = self.studio.wardrobe_page.selected_id()
        approved = p.outfit(outfit_id).sprite
        self.fill_versions(p.outfit_versions(outfit_id), approved, chosen or approved)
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
        self.set_version_badge(p.outfit(self.studio.wardrobe_page.selected_id()).sprite)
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


class MotionTree(QTreeWidget):
    chosen = Signal(object)

    def __init__(self):
        super().__init__()
        self.itemClicked.connect(self.commit_click)

    def commit_click(self, item, column):
        if column == 0 and item is self.currentItem():
            self.chosen.emit(item)

    def setCurrentItem(self, item, *args):
        super().setCurrentItem(item, *args)
        self.chosen.emit(item)

    def keyPressEvent(self, event):
        before = self.currentItem()
        super().keyPressEvent(event)
        if self.currentItem() is not before:
            self.chosen.emit(self.currentItem())

    def mouseMoveEvent(self, event):
        # Embedded playback buttons hand focus back to the view on Windows.
        # A pointer passing over another index must never move the current row.
        if event.buttons() == Qt.NoButton:
            event.ignore()
            return
        super().mouseMoveEvent(event)


class MotionPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.drafts = {}
        self.key = None
        self.coverage = {}
        self.counts = {}
        self.missing = set()
        self.stale = set()
        self.candidate_missing = set()
        self.candidate_stale = set()
        layout = page(self, "动作", "切换预览服装会同步衣柜的选择。生成动作时会为每套已选用立绘的服装制作对应帧。")
        self.candidate_hint = label("", "small", wrap=True)
        self.candidate_hint.hide()
        layout.addWidget(self.candidate_hint)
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
        self.tree = MotionTree()
        self.tree.setAutoScroll(False)
        self.tree.setDragEnabled(False)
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
        self.queued = {}  # Motion key -> outfit sprites still waiting for published frames.
        self.active_jobs = {}
        self.job_messages = {}
        self.progress = ""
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
        self.tree.chosen.connect(self.choose_action)
        self.tree.itemChanged.connect(self.update_batch)
        side_layout.addWidget(self.tree, 1)
        self.batch = GenerationButton(studio, "生成勾选动作", lambda: studio.submit_motions(self.selected_keys(), batch=True))
        self.batch_hint = label("可勾选多个动作", "small", wrap=True)
        side_layout.addWidget(self.batch_hint)
        side_layout.addWidget(self.batch)
        self.complete = GenerationButton(studio, "补齐已有动作", self.complete_missing, "quiet")
        side_layout.addWidget(self.complete)
        row.addWidget(sidebar)
        self.outfits = combo("预览服装")
        self.outfits.setFixedWidth(170)
        self.outfits.setModel(studio.wardrobe_page.outfits.model())
        self.outfits.currentIndexChanged.connect(studio.wardrobe_page.outfits.setCurrentIndex)
        self.motion_badge = label("未生成", "badge")
        animation, preview_layout = card()
        preview_layout.addLayout(horizontal(label("预览服装", "cardTitle"), self.outfits, None, self.motion_badge))
        self.actions = combo("预览版本")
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
        self.submit = GenerationButton(studio, "生成当前动作", lambda: studio.submit_motions([self.key]))
        prompt_layout.addLayout(horizontal(label("每个动作可单独修改提示词并重新生成。", "small"), None, self.submit))
        layout.addWidget(prompt)

    @property
    def sprite(self):
        return self.studio.project.outfit(self.studio.wardrobe_page.selected_id()).sprite

    def set_project(self):
        self.drafts.clear()
        self.clear_queue()
        with QSignalBlocker(self.tree):
            for item in self.items.values():
                item.setCheckState(0, Qt.Unchecked)
            self.tree.setCurrentItem(self.items["idle_stand"])
        self.refresh_outfits()

    def refresh_outfits(self):
        self.coverage = self.studio.project.motion_coverage()
        self.choose_action(self.tree.currentItem())

    def complete_missing(self):
        keys = list(self.studio.project.motion_notes())
        self.studio.submit_motions(keys, batch=True, trigger=self.complete)

    def selected_keys(self):
        return [key for key, item in self.items.items() if key not in self.generated and item.checkState(0) == Qt.Checked]

    def select_group(self, group):
        if self.studio.busy or not self.coverage:
            return
        requested = [motion.key for motion in MOTIONS if motion.group == group]
        plan = generation_order(requested, self.generated, MOTION_BY_KEY, batch=True)
        with QSignalBlocker(self.tree):
            for key in plan:
                self.items[key].setCheckState(0, Qt.Checked)
        self.update_batch()

    def update_batch(self):
        has_outfits = bool(self.coverage)
        busy = self.studio.busy
        available = set(self.generated)
        with QSignalBlocker(self.tree):
            for motion in MOTIONS:
                key = motion.key
                item = self.items[key]
                flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                missing = [MOTION_BY_KEY[d].label for d in motion.dependencies if d not in available]
                hint = "请先勾选或完成" + "、".join(f"「{name}」" for name in missing) if missing else ""
                if not has_outfits:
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
                if key in self.active_jobs:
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
            select.setEnabled(has_outfits and remaining and not busy)
        count = sum(key not in done for done in self.coverage.values() for key in keys)
        if busy and self.queued:
            self.batch_hint.setText(f"正在生成 {len(self.active_jobs)} 项 · 等待 {len(self.queued) - len(self.active_jobs)} 项")
        else:
            self.batch_hint.setText(f"已勾选 {len(keys)} 个 · 预计生成 {count} 张" if keys else "先勾选所需的待机，再勾选动作")
        self.batch.update_state(bool(keys and has_outfits))
        if self.key:
            motion = MOTION_BY_KEY[self.key]
            missing = [d for d in motion.dependencies if d not in self.generated]
            dependency = "依赖：" + "、".join(MOTION_BY_KEY[d].label for d in motion.dependencies) if motion.dependencies else "依赖：已选用的服装立绘"
            self.direction.setText(f"{motion.label} · {motion.direction}  {dependency}")
            can_submit = has_outfits and all(d in keys for d in missing)
            self.submit.update_state(can_submit, f"生成依赖及当前动作（{1 + len(missing)} 项）" if can_submit and missing else None,
                                     "" if can_submit else self.items[self.key].toolTip(0))

    def refresh_catalog(self):
        p, busy = self.studio.project, self.studio.busy
        sprite = self.sprite
        self.counts = p.motion_counts(sprite) if sprite else {}
        self.coverage = {o.sprite: set(self.counts) if o.sprite == sprite else p.completed_motions(o.sprite)
                         for o in p.outfits() if o.sprite}
        self.generated = set.intersection(*self.coverage.values()) if self.coverage else set()
        outfit_id = self.studio.wardrobe_page.selected_id()
        notes = p.motion_notes()
        self.missing, self.stale = p.motion_sync_status(outfit_id, sprite, notes)
        candidate = self.studio.portrait_page.versions.currentData()
        self.candidate_missing, self.candidate_stale = p.motion_sync_status(outfit_id, candidate if candidate != sprite else None, notes)
        summary = sync_summary(self.candidate_missing, self.candidate_stale)
        self.candidate_hint.setText(f"选用衣柜中预览的候选立绘后，{summary}。动作预览使用已选用的立绘。" if summary else "")
        self.candidate_hint.setVisible(bool(summary))
        with QSignalBlocker(self.tree):
            for key in self.items:
                self.update_row(key, sprite)
        self.note.setEnabled(bool(self.coverage) and not busy)
        self.actions.setEnabled(self.actions.count() > 0 and not busy)
        missing = set(notes) - self.generated
        self.complete.setVisible(bool(self.coverage and missing) or self.studio.job_button is self.complete)
        self.complete.update_state(bool(missing), f"补齐已有动作（{len(missing)} 项）")
        self.update_batch()
        self.update_badge()

    def update_row(self, key, sprite):
        done = key in self.generated
        item = self.items[key]
        motion = MOTION_BY_KEY[key]
        caption = f"{motion.label}  ·  {self.counts.get(key, motion.count)}"
        if key in self.stale:
            caption += " · 需重新同步"
        elif key in self.missing:
            caption += " · 待同步"
        elif key in self.candidate_missing:
            caption += " · 候选需重新同步" if key in self.candidate_stale else " · 候选待同步"
        item.setText(0, caption)
        if key not in self.active_jobs:
            item.setIcon(0, self.generated_icon if done else QIcon())
        if not done and item.data(0, Qt.CheckStateRole) is None:
            item.setCheckState(0, Qt.Unchecked)
        play = self.play_buttons[key]
        enabled = done and self.studio.project.playback_enabled(sprite, key)
        with QSignalBlocker(play):
            play.setChecked(enabled)
        ready = sum(key in keys for keys in self.coverage.values())
        play.setText(("开启" if enabled else "关闭") if done else (f"{ready}/{len(self.coverage)} 套" if ready else "未生成"))
        play.setToolTip("允许桌宠播放此动作" if done else "生成后可设置桌面播放")
        play.setEnabled(bool(sprite) and done and not self.studio.busy)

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
        if pet.project is project:
            pet.refresh_assets()
        if key == "idle_stand" and project.playback_enabled(sprite, key) == enabled:
            # Playback settings apply to every outfit.
            self.studio.standing_changed()

    def queue_motions(self, pending):
        self.queued = pending
        self.update_badge()

    @property
    def running(self):
        return next(iter(self.active_jobs), None)

    @property
    def running_sprite(self):
        return self.active_jobs.get(self.running)

    @Slot(str, str, str)
    def report_motion(self, key, sprite, message):
        if self.active_jobs.get(key) == sprite and self.studio.worker and not self.studio.worker.cancelled.is_set():
            self.job_messages[key] = message
            self.update_badge()

    @Slot(str, str)
    def motion_started(self, key, sprite):
        self.active_jobs[key] = sprite
        self.job_messages.pop(key, None)
        self.progress = ""
        self.queued.setdefault(key, set()).add(sprite)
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
            icon = QIcon(image)
            for key in self.active_jobs:
                self.items[key].setIcon(0, icon)

    def stop_spinner(self, key=None):
        for entry in (list(self.active_jobs) if key is None else [key]):
            self.items[entry].setData(0, Qt.UserRole + 1, None)
            self.active_jobs.pop(entry, None)
            self.job_messages.pop(entry, None)
        if not self.active_jobs:
            self.spinner_timer.stop()
            self.progress = ""

    def clear_queue(self):
        self.queued.clear()
        with QSignalBlocker(self.tree):
            self.stop_spinner()
        self.update_badge()

    @Slot(str, str)
    def variant_saved(self, key, sprite):
        if key in self.queued:
            self.queued[key].discard(sprite)
        self.coverage = self.studio.project.motion_coverage()
        if self.key == key and sprite == self.sprite:
            self.refresh_versions()

    @Slot(str)
    def motion_saved(self, key):
        with QSignalBlocker(self.tree):
            self.stop_spinner(key)
        self.queued.pop(key, None)
        self.studio.portrait_page.refresh_controls()
        if key == self.key:
            self.refresh_versions()
        else:
            self.refresh_catalog()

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
        if key not in self.drafts:
            self.drafts[key] = self.studio.project.motion_notes().get(key, "")
        return self.drafts[key]

    def save_draft(self):
        if self.key:
            self.drafts[self.key] = self.note.toPlainText()

    def refresh_versions(self):
        if not self.key:
            return
        p = self.studio.project
        outfit = p.outfit(self.studio.wardrobe_page.selected_id())
        sprite = outfit.sprite
        active = p.motion_paths(self.key, sprite) if sprite else []
        active_id = active[0].parent.name if active else None
        with QSignalBlocker(self.actions):
            self.actions.clear()
            versions = p.motion_versions(self.key, sprite) if sprite else []
            for number, folder in zip(range(len(versions), 0, -1), versions):
                self.actions.addItem(f"版本 {number:02}", folder.name)
            self.actions.setCurrentIndex(self.actions.findData(active_id))
            self.actions.setPlaceholderText("暂无动作版本")
        self.load_frames(active)
        self.refresh_catalog()

    def choose_version(self):
        if version := self.actions.currentData():
            project, sprite = self.studio.project, self.sprite
            paths = project.motion_paths(self.key, sprite, version=version)
            if not paths:
                self.refresh_versions()
                self.studio.status("所选版本的动作帧不完整，已保留原版本。", True)
                return
            project.select_motion(self.key, version, sprite)
            self.note.setPlainText(project.motion_notes().get(self.key, ""))
            self.load_frames(paths)
            self.counts[self.key] = len(paths)
            with QSignalBlocker(self.tree):
                self.update_row(self.key, sprite)
            if self.studio.pet.project is project and self.studio.pet.sprite == sprite:
                self.studio.pet.refresh_assets()
            if self.key == "idle_stand" and project.playback_enabled(sprite, self.key):
                self.studio.standing_changed({sprite})

    def load_frames(self, frames):
        motion = MOTION_BY_KEY[self.key]
        self.player.timer.setInterval(motion.interval_for(len(frames)))
        self.player.set_frames(self.studio.project.playback_frames(self.key, self.sprite, frames),
                               hold_last=motion.is_transition)
        self.update_badge()

    def update_badge(self):
        if not self.key:
            return
        sprite = self.sprite
        pending = sprite in self.queued.get(self.key, ())
        preparing = not self.running and self.progress and self.key == next(iter(self.queued), None)
        running = pending and (preparing or self.active_jobs.get(self.key) == sprite)
        if running:
            status = "正在生成"
        elif pending:
            status = "等待生成"
        elif self.player.frames:
            status = f"{len(self.player.frames)} 帧"
        elif self.key in self.stale:
            status = "需重新同步"
        elif self.key in self.missing:
            status = "待同步"
        else:
            status = "未生成" if sprite else "先选用立绘"
        name = MOTION_BY_KEY[self.key].label
        self.motion_badge.setText(f"{name} · {status}")
        message = f"{name} · {status}"
        if running:
            message = self.job_messages.get(self.key) or message
        if pending and self.studio.worker and self.studio.worker.cancelled.is_set():
            message = "正在停止，等待已发出的请求返回…"
        self.player.set_loading(message if pending else "", waiting=not running)

    def pause(self):
        self.player.pause()


class DesktopPage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        layout = page(self, "部署", "桌宠会置顶显示。拖动可以移动位置，单击播放动作。")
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
        control_layout.addWidget(studio.startup_box())
        control_layout.addWidget(label("运行设置自动保存。双击托盘图标可关闭窗口穿透。", "small", wrap=True))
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
        control_layout.addLayout(horizontal(self.save, None, studio.deploy_stop))
        row.addWidget(controls, 1)
        layout.addLayout(row, 1)
        layout.addWidget(label("桌宠上右键可指定动作、调整大小和透明度。", "small", wrap=True))

    def sync_settings(self):
        pet = self.studio.pet
        saved = pet.defaults()
        current = pet.project is not None and pet.project is self.studio.project
        scale = pet.scale if current else saved.get("scale", 100)
        opacity = pet.opacity if current else saved.get("opacity", 100)
        through = pet.through if current else saved.get("through") is True
        with QSignalBlocker(self.scale), QSignalBlocker(self.opacity), QSignalBlocker(self.through):
            self.scale.setValue(percent_value(scale, SCALE_RANGE))
            self.opacity.setValue(percent_value(opacity, OPACITY_RANGE))
            self.through.setChecked(through)

    def sync_live(self):
        if self.studio.pet.project is not None and self.studio.pet.project is self.studio.project:
            self.sync_settings()

    def apply_live(self, setter, value):
        pet = self.studio.pet
        if pet.project is None:
            # Before the first deployment there is no window to take a
            # snapshot of. Keep the saved position when editing the sliders.
            pet.queue_defaults({**pet.defaults(), "scale": self.scale.value(),
                                "opacity": self.opacity.value(), "through": self.through.isChecked()})
        elif pet.project is self.studio.project:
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
