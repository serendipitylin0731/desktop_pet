from functools import partial

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QGridLayout, QHBoxLayout, QSizePolicy, QSlider, QSpinBox, QStyle,
                               QStyledItemDelegate, QStyleOptionViewItem, QTreeWidgetItem, QVBoxLayout, QWidget)

from .catalog import ASSETS, INTERVAL_LIMITS, MOTIONS, MOTION_BY_KEY, OPACITY_RANGE, SCALE_RANGE, generation_order, percent_value
from .player import FramePlayer
from .store import read_json
from .tray import pet_tray_icon
from .symbols import decorate
from .widgets import Artboard, ElidedLabel, GenerationButton, PercentSlider, button, card, draw_spinner, horizontal, label, set_badge
from .workspace import Collection, DesktopSwitch, PromptBox, Versions


def page(parent):
    parent.setObjectName("workflowPage")
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(12)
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
        self.note_version = None
        self.version_drafts = {}
        self.defer_photo = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        surface, body = card()
        pair = QGridLayout()
        pair.setHorizontalSpacing(14)
        pair.setVerticalSpacing(8)
        pair.setColumnStretch(0, 1)
        pair.setColumnStretch(1, 1)
        pair.setRowStretch(1, 1)
        body.addLayout(pair)
        layout.addWidget(surface, 1)
        self.source_badge = label("未导入", "badge")
        pair.addLayout(horizontal(label("参考照片", "cardTitle"), None, self.source_badge), 0, 0)
        self.source = Artboard("点击或拖入半身照、全身照", importable=True, checker=False)
        self.source.dropped.connect(studio.load_photo)
        self.source.requested.connect(studio.choose_photo)
        self.source.edited.connect(studio.save_mask)
        pair.addWidget(self.source, 1, 0)
        self.upload = button("导入照片", studio.choose_photo)
        self.mark = button("涂抹选人", style="toggle")
        self.mark.setCheckable(True)
        self.mark.toggled.connect(self.toggle_brush)
        self.clear = button("清除涂抹", studio.clear_mask, "quiet")
        self.show_mask = button("显示涂抹区", style="toggle")
        self.show_mask.setCheckable(True)
        self.show_mask.toggled.connect(self.toggle_mask)
        pair.addLayout(horizontal(self.upload, self.mark, None, spacing=5), 2, 0)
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
        pair.addWidget(self.brush_bar, 4, 0, 1, 2)
        self.input_limits = "JPG、PNG、WebP · ≤20 MB\n短边 ≥128 px · ≤3600 万像素"
        self.photo_hint = label(self.input_limits, "small", wrap=True)
        pair.addLayout(horizontal(self.photo_hint, self.show_mask), 3, 0)
        self.portrait_badge = label("待生成", "badge")
        self.preview = Artboard("导入照片后，点击「生成立绘」")
        self.zoom = decorate(button("", lambda: studio.zoom_image(self.preview.pixmap, "立绘预览"), "tool"), "zoom", 17)
        self.zoom.setToolTip("放大立绘")
        self.zoom.setAccessibleName("放大立绘")
        pair.addLayout(horizontal(label("立绘预览", "cardTitle"), None, self.portrait_badge, self.zoom), 0, 1)
        pair.addWidget(self.preview, 1, 1)
        self.version_bar = Versions("立绘", self.version_changed, studio.approve_portrait)
        self.versions = self.version_bar.menu
        self.approve = self.version_bar.apply
        self.version_bar.setMaximumWidth(266)
        pair.addWidget(self.version_bar, 2, 1)
        self.sync_status = label("", "small", wrap=True)
        pair.addWidget(self.sync_status, 3, 1)
        self.prompt_hint = label("", "small", wrap=True)
        prompt = PromptBox("立绘提示词", self.prompt_hint,
                           "选填，例如去掉刘海，头发从两侧自然披到肩前，保留眼镜。", "本次立绘提示词")
        self.note = prompt.note
        self.revise = QCheckBox("参考预览中的版本")
        self.revise.setChecked(True)
        self.revise.setToolTip("填写要求后只修改当前预览立绘。取消勾选可从照片重新生成。")
        self.submit = GenerationButton(studio, "生成立绘", studio.submit_portrait, hint="生成一个新的立绘候选版本，可反复调整提示词。",
                                       note=self.note)
        self.has_photo = False
        self.revise.toggled.connect(self.update_submit)
        self.note.textChanged.connect(self.update_submit)
        self.sync = GenerationButton(studio, "同步动作", studio.sync_outfit_motions, style="")
        self.to_motions = button("前往动作", lambda: studio.set_stage(1))
        prompt.controls.addWidget(self.revise)
        prompt.controls.addStretch()
        prompt.controls.addWidget(self.to_motions)
        prompt.controls.addWidget(self.sync)
        prompt.controls.addWidget(self.submit)
        layout.addWidget(prompt)

    def editing_preview(self):
        return bool(self.revise.isChecked() and self.versions.currentData() and self.note.toPlainText().strip())

    def update_submit(self):
        if self.editing_preview():
            self.prompt_hint.setText("仅修改预览中的立绘。")
            self.submit.update_state(True, "按预览修改", "只发送当前立绘，按提示词修改并逐项审核。")
        else:
            if self.revise.isChecked() and self.versions.currentData():
                self.prompt_hint.setText("填写要求可修改立绘，留空则按照片生成。")
            else:
                self.prompt_hint.setText("以照片中的发型、五官和穿着为准。" if self.has_photo else "先导入这套服装的照片。")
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

    def set_project(self, portrait, *, defer_photo=False):
        self.defer_photo = defer_photo
        self.show_mask.setChecked(False)
        self.mark.setChecked(False)
        self.revise.setChecked(True)
        self.source.set_pixmap(QPixmap.fromImage(portrait.photo))
        self.source.overlay = portrait.overlay
        self.fill_versions(portrait.versions, portrait.approved, portrait.selected)
        self.preview.set_pixmap(QPixmap.fromImage(portrait.preview))
        self.show_note(portrait.selected, portrait.note)
        self.set_version_badge(portrait.approved)
        self.set_controls(not portrait.photo.isNull(), not portrait.overlay.isNull())

    def show_note(self, version, saved):
        if self.note_version:
            self.version_drafts[self.note_version] = self.note.toPlainText()
        self.note_version = version
        self.note.setPlainText(self.version_drafts.get(version, saved))

    def refresh_photo(self):
        self.defer_photo = False
        p = self.studio.project
        self.show_mask.setChecked(False)
        self.source.set_image(*p.photo_paths(self.studio.wardrobe_page.selected_id()))
        self.refresh_controls()

    def showEvent(self, event):
        if self.defer_photo:
            self.refresh_photo()
        super().showEvent(event)

    def refresh_controls(self):
        p = self.studio.project
        outfit_id = self.studio.wardrobe_page.selected_id()
        source, mask = p.photo_paths(outfit_id)
        approved = p.outfit(outfit_id).sprite
        self.set_controls(source.is_file(), mask.is_file())
        selected = self.versions.currentData()
        notes = p.motion_notes()
        missing, stale = p.motion_sync_status(outfit_id, selected, notes)
        summary = sync_summary(missing, stale)
        if missing and selected != approved:
            summary = f"选用此版本后，{summary}。"
        if selected and notes and not missing:
            summary = "此版本的动作已同步"
        self.sync_status.setText(summary or ("选用后即可制作动作。" if selected else "立绘满意后，点「选用此立绘」。"))
        self.sync_status.setVisible(bool(summary or selected != approved or not selected))
        caption = "重新同步动作" if stale else "同步动作"
        self.sync.setVisible((bool(missing) and selected == approved) or self.studio.job_button is self.sync)
        self.to_motions.setVisible(bool(selected and selected == approved and not missing and not self.studio.busy))
        self.sync.update_state(bool(missing) and selected == approved, f"{caption}（{len(missing)}）" if missing else None,
                               summary or "为已选用的立绘补齐这只桌宠已有的动作。")

    def set_controls(self, exists, has_selection):
        busy = self.studio.busy
        set_badge(self.source_badge, "已选定人物" if has_selection else ("已导入" if exists else "未导入"), ready=exists)
        self.upload.setText("更换照片" if exists else "导入照片")
        self.upload.setEnabled(not busy)
        self.mark.setVisible(exists)
        self.show_mask.setVisible(has_selection)
        self.show_mask.setToolTip("查看本套服装保存的选人范围")
        self.mark.setEnabled(exists and not busy)
        self.source.setEnabled(not busy)
        self.clear.setEnabled(has_selection and not busy)
        self.show_mask.setEnabled(has_selection)
        self.has_photo = exists
        self.update_submit()
        self.note.setEnabled(not busy)
        selected = self.versions.currentData()
        self.version_bar.refresh(busy)
        self.revise.setVisible(bool(selected))
        self.zoom.setVisible(bool(selected))
        self.preview.set_empty("点击下方「生成立绘」" if exists else "导入照片后，在这里查看立绘")
        self.revise.setEnabled(bool(selected) and not busy)
        self.zoom.setEnabled(bool(selected) and self.studio.job_button is not self.submit)

    def refresh_versions(self, chosen=None):
        p = self.studio.project
        outfit_id = self.studio.wardrobe_page.selected_id()
        approved = p.outfit(outfit_id).sprite
        self.fill_versions(p.outfit_versions(outfit_id), approved, chosen or approved)
        self.version_changed()

    def fill_versions(self, versions, approved, previous):
        self.version_bar.populate(versions, approved, previous if previous in versions else next(iter(versions), None))

    def version_changed(self):
        p = self.studio.project
        version = self.versions.currentData()
        self.preview.set_image(p.portrait(version) if version else None)
        self.show_note(version, p.portrait_info(version).get("note", "") if version else "")
        self.set_version_badge(p.outfit(self.studio.wardrobe_page.selected_id()).sprite)
        self.refresh_controls()

    def set_version_badge(self, approved):
        version = self.versions.currentData()
        active = bool(version and version == approved)
        set_badge(self.portrait_badge, "已选用" if active else ("候选版本" if version else "待生成"), ready=active)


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
        self.coverage = {}
        self.counts = {}
        self.missing = set()
        self.stale = set()
        self.candidate_missing = set()
        self.candidate_stale = set()
        layout = page(self)
        self.collection = Collection("动作")
        side_layout = self.collection.body
        self.tree = self.collection.tree
        self.tree.setObjectName("motionCatalog")
        self.tree.setAccessibleName("动作预设")
        self.tree.setItemDelegateForColumn(0, MotionCheckDelegate(self.tree))
        self.tree.setIconSize(QSize(20, 20))
        ring_path = str(ASSETS / "motion-generated.svg")
        self.generated_icon = QIcon(ring_path)
        self.generated_icon.addFile(ring_path, QSize(), QIcon.Selected)
        legend = horizontal(spacing=5)
        for icon, caption in ((QIcon(str(ASSETS / "motion-queued.svg")), "已勾选"),
                              (self.generated_icon, "已生成")):
            mark = label("")
            mark.setPixmap(icon.pixmap(QSize(18, 18), self.devicePixelRatioF()))
            legend.addWidget(mark)
            legend.addWidget(label(caption, "small"))
            legend.addSpacing(5)
        legend.addStretch()
        self.clear_batch = button("清空勾选", self.clear_selection, "groupSelect")
        legend.addWidget(self.clear_batch)
        self.legend = QWidget()
        legend.setContentsMargins(0, 0, 0, 0)
        self.legend.setLayout(legend)
        side_layout.addWidget(self.legend)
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
            item = QTreeWidgetItem(groups[motion.group], [motion.label])
            item.setData(0, Qt.UserRole, motion.key)
            if motion.key == "sit2stand":
                item.setData(0, Qt.UserRole + 2, "起立")
            item.setCheckState(0, Qt.Unchecked)
            item.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.items[motion.key] = item
            play = DesktopSwitch(f"{motion.group} · {motion.label}桌面播放")
            play.toggled.connect(partial(self.toggle_playback, motion.key))
            self.tree.setItemWidget(item, 1, play)
            self.play_buttons[motion.key] = play
        self.tree.expandAll()
        self.tree.chosen.connect(self.choose_action)
        self.tree.itemChanged.connect(self.update_batch)
        self.collection.search.textChanged.connect(self.update_batch)
        self.batch = GenerationButton(studio, "生成勾选动作", lambda: studio.submit_motions(self.selected_keys(), batch=True))
        self.batch_hint = label("", "small", wrap=True)
        side_layout.addWidget(self.batch_hint)
        side_layout.addWidget(self.batch)
        self.complete = GenerationButton(studio, "补齐已有动作", self.complete_missing, "quiet")
        side_layout.addWidget(self.complete)
        layout.addWidget(self.collection, 27)
        self.outfits = studio.wardrobe_page.outfits
        editor = QVBoxLayout()
        editor.setSpacing(12)
        self.candidate_hint = label("", "small", wrap=True)
        self.candidate_hint.hide()
        editor.addWidget(self.candidate_hint)
        self.motion_badge = label("", "badge")
        animation, preview_layout = card()
        self.motion_group = label("", "cardTitle")
        self.version_bar = Versions("动作", self.choose_version, self.apply_version)
        self.version_bar.setMaximumWidth(236)
        self.actions = self.version_bar.menu
        self.approve = self.version_bar.apply
        self.go_wardrobe = button("去衣柜选用立绘", self.open_portrait, "primary")
        preview_layout.addLayout(horizontal(self.motion_group, self.motion_badge, None, self.go_wardrobe, self.version_bar))
        self.version_warning = label("", "small", wrap=True)
        self.version_warning.hide()
        preview_layout.addWidget(self.version_warning)
        self.player = FramePlayer("生成后可播放或逐帧查看", zoom_title="动作帧预览")
        preview_layout.addWidget(self.player, 1)
        editor.addWidget(animation, 1)
        self.direction = label("", "small", wrap=True)
        prompt = self.prompt = PromptBox("动作提示词", self.direction, "", "本次动作提示词")
        self.note = prompt.note
        self.note.textChanged.connect(self.save_draft)
        self.submit = GenerationButton(studio, "生成当前动作", lambda: studio.submit_motions([self.key]), note=self.note)
        self.scope = label("", "small", wrap=True)
        self.scope.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        prompt.controls.addWidget(self.scope, 1)
        prompt.controls.addWidget(self.submit)
        editor.addWidget(prompt)
        layout.addLayout(editor, 73)

    def open_portrait(self):
        self.studio.wardrobe_page.tabs.setCurrentIndex(0)
        self.studio.set_stage(0)

    def clear_selection(self):
        with QSignalBlocker(self.tree):
            for key in self.selected_keys():
                self.items[key].setCheckState(0, Qt.Unchecked)
        self.update_batch()

    @property
    def sprite(self):
        return self.studio.project.outfit(self.studio.wardrobe_page.selected_id()).sprite

    def set_project(self):
        self.drafts.clear()
        self.collection.search.clear()
        self.tree.expandAll()
        self.clear_queue()
        with QSignalBlocker(self.tree):
            for item in self.items.values():
                item.setCheckState(0, Qt.Unchecked)
            self.tree.setCurrentItem(self.items["idle_stand"])
        self.refresh_outfits()

    def refresh_outfits(self):
        current = self.tree.currentItem()
        if current is None or not current.data(0, Qt.UserRole):
            current = self.items.get(self.key, self.items["idle_stand"])
        self.choose_action(current, rebuild=True)

    def complete_missing(self):
        keys = list(self.studio.project.motion_notes())
        self.studio.submit_motions(keys, batch=True, trigger=self.complete)

    def selected_keys(self):
        return [key for key, item in self.items.items() if key not in self.generated and item.checkState(0) == Qt.Checked]

    def select_group(self, group):
        if self.studio.busy or not self.sprite:
            return
        requested = [m.key for m in MOTIONS if m.group == group and not self.items[m.key].isHidden()]
        plan = generation_order(requested, self.generated, MOTION_BY_KEY, batch=True)
        with QSignalBlocker(self.tree):
            for key in plan:
                self.items[key].setCheckState(0, Qt.Checked)
        self.update_batch()

    def update_batch(self):
        has_outfits = bool(self.coverage)
        ready = bool(self.sprite)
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
                    elif ready and not busy:
                        flags |= Qt.ItemIsUserCheckable
                    if item.checkState(0) == Qt.Checked:
                        available.add(key)
                    description = hint or "未生成"
                if not ready:
                    hint = "请先选用这套服装的立绘"
                if key in self.active_jobs:
                    description = "正在生成"
                elif key in self.queued:
                    description = "等待生成"
                item.setFlags(flags)
                item.setData(0, Qt.AccessibleDescriptionRole, description)
                item.setToolTip(0, hint or ("已生成，可单独修改" if key in self.generated else ""))
        keys = self.selected_keys()
        for group, select in self.group_buttons.items():
            pending = [m.key for m in MOTIONS if m.group == group and m.key not in self.generated
                       and not self.items[m.key].isHidden()]
            remaining = any(key not in keys for key in pending)
            group_caption = "选中匹配" if self.collection.search.text().strip() else "全选本组"
            select.setText((group_caption if remaining else "已全选") if pending and ready else "")
            select.setEnabled(ready and remaining and not busy)
        count = sum(key not in done for done in self.coverage.values() for key in keys)
        complete = len(self.generated) == len(MOTIONS)
        self.clear_batch.setVisible(bool(keys) and not busy)
        self.legend.setVisible(not complete and ready)
        if busy and self.queued:
            self.batch_hint.setText(f"生成中 {len(self.active_jobs)} 项 · 等待 {len(self.queued) - len(self.active_jobs)} 项")
        elif not ready:
            self.batch_hint.setText("动作会为每套已选用立绘的服装生成。")
        elif keys:
            hidden = sum(self.items[key].isHidden() for key in keys)
            extra = f"，含 {hidden} 个隐藏项" if hidden else ""
            self.batch_hint.setText(f"共勾选 {len(keys)} 个{extra} · 制作 {count} 组")
        elif complete:
            self.batch_hint.setText("桌面开关对所有服装生效。")
        else:
            self.batch_hint.setText("勾选多个动作可批量生成。灰框提示所需的待机。")
        self.batch.setVisible((bool(keys) and ready) or self.studio.job_button is self.batch)
        self.batch.update_state(bool(keys and ready), f"生成勾选动作（{len(keys)}）" if keys else None)
        if self.key:
            motion = MOTION_BY_KEY[self.key]
            missing = [d for d in motion.dependencies if d not in self.generated]
            self.direction.setText(motion.direction)
            can_submit = ready and all(d in keys for d in missing)
            hint = self.items[self.key].toolTip(0)
            title = None
            if not can_submit:
                scope = hint
            elif missing:
                title = f"生成待机和当前动作（{1 + len(missing)} 项）"
                affected = sum(bool({self.key, *missing} - done) for done in self.coverage.values())
                scope = f"包含所需的待机，涉及 {affected} 套服装。"
            elif self.key in self.generated:
                title = "重新生成当前动作"
                scope = f"将为全部 {len(self.coverage)} 套服装重新生成，保留原版本。"
            else:
                n = sum(self.key not in done for done in self.coverage.values())
                scope = f"仅补齐缺少此动作的 {n} 套服装。" if n != len(self.coverage) else f"将为全部 {n} 套已选用立绘的服装生成。"
            self.scope.setText(scope)
            if ready and not self.player.frames and self.key not in self.missing:
                self.player.preview.set_empty("生成后可播放或逐帧查看" if can_submit else scope)
            self.submit.update_state(can_submit, title, scope)

    def refresh_catalog(self, *, reuse_others=False):
        p, busy = self.studio.project, self.studio.busy
        sprite = self.sprite
        self.counts = p.motion_counts(sprite) if sprite else {}
        previous = self.coverage if reuse_others else {}
        self.coverage = {}
        for outfit in p.outfits():
            if not outfit.sprite:
                continue
            if outfit.sprite == sprite:
                self.coverage[sprite] = set(self.counts)
            elif outfit.sprite in previous:
                self.coverage[outfit.sprite] = previous[outfit.sprite]
            else:
                self.coverage[outfit.sprite] = p.completed_motions(outfit.sprite)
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
        self.tree.headerItem().setText(0, f"动作  ·  {len(self.generated)}/{len(MOTIONS)} 已生成")
        self.tree.headerItem().setToolTip(0, "所有已选用立绘的服装都生成后，动作标为完成。")
        self.tree.headerItem().setToolTip(1, "开关对所有服装生效。同步状态对应当前预览服装。")
        if self.collection.search.text():
            self.collection.filter_rows()
        self.go_wardrobe.setVisible(not sprite and not busy)
        self.motion_badge.setVisible(bool(sprite))
        self.prompt.setVisible(bool(sprite) or busy)
        self.note.setEnabled(bool(sprite) and not busy)
        self.version_bar.refresh(busy)
        missing = set(notes) - self.generated
        self.complete.setVisible(bool(sprite and missing) or self.studio.job_button is self.complete)
        self.complete.update_state(bool(missing), f"补齐已有动作（{len(missing)} 项）")
        self.update_batch()
        self.update_badge()

    def update_row(self, key, sprite):
        done = key in self.generated
        item = self.items[key]
        motion = MOTION_BY_KEY[key]
        item.setText(0, motion.label)
        if key not in self.active_jobs:
            item.setIcon(0, self.generated_icon if done else QIcon())
        if not done and item.data(0, Qt.CheckStateRole) is None:
            item.setCheckState(0, Qt.Unchecked)
        play = self.play_buttons[key]
        enabled = done and self.studio.project.playback_enabled(sprite, key)
        with QSignalBlocker(play):
            play.setChecked(enabled)
        ready = sum(key in keys for keys in self.coverage.values())
        state = f"{ready}/{len(self.coverage)} 套" if ready else "—"
        if key in self.missing:
            state = "需重新同步" if key in self.stale else "待同步"
        hint = "控制所有服装的桌面播放，关闭后仍可预览" if done else (
            f"{ready}/{len(self.coverage)} 套已生成。补齐后可设置桌面播放" if sprite else "请先选用立绘")
        play.show_state(done, bool(sprite) and not self.studio.busy, hint, state)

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

    def choose_action(self, current, *, rebuild=False):
        if current is None or not current.data(0, Qt.UserRole):
            return
        self.key = current.data(0, Qt.UserRole)
        motion = MOTION_BY_KEY[self.key]
        self.note.setPlaceholderText(f"选填，例如{motion.timing_hint}")
        self.note.setPlainText(self.draft(self.key))
        self.refresh_versions(rebuild=rebuild)

    def draft(self, key):
        if key not in self.drafts:
            self.drafts[key] = self.studio.project.motion_notes().get(key, "")
        return self.drafts[key]

    def save_draft(self):
        if self.key:
            self.drafts[self.key] = self.note.toPlainText()

    def refresh_versions(self, *, rebuild=True, outfit_changed=False):
        if not self.key:
            return
        p = self.studio.project
        outfit = p.outfit(self.studio.wardrobe_page.selected_id())
        sprite = outfit.sprite
        active = p.motion_paths(self.key, sprite) if sprite else []
        active_id = active[0].parent.name if active else None
        versions = p.motion_versions(self.key, sprite) if sprite else []
        self.version_bar.populate([v.name for v in versions], active_id, active_id)
        self.load_frames(active)
        # Changing the inspected action does not invalidate the other outfits'
        # frame counts. Rescan after writes and when entering the page.
        if rebuild or bool(active) != (self.key in self.coverage.get(sprite, set())):
            self.refresh_catalog(reuse_others=outfit_changed)
        else:
            self.version_bar.refresh(self.studio.busy)
            self.update_batch()
            self.update_badge()
        if not self.items[self.key].isHidden():
            if self.key == "idle_stand":
                self.tree.scrollToTop()
            else:
                self.tree.scrollToItem(self.items[self.key])

    def choose_version(self):
        version = self.actions.currentData()
        if not version:
            return
        paths = self.studio.project.motion_paths(self.key, self.sprite, version=version)
        if not paths:
            self.refresh_versions()
            self.studio.status("所选版本的动作帧不完整，已保留原版本。", True)
            return
        self.version_bar.refresh(self.studio.busy)
        self.load_frames(paths)

    def apply_version(self):
        version, project, sprite = self.actions.currentData(), self.studio.project, self.sprite
        if self.studio.busy or not version or not sprite or version == self.version_bar.active:
            return
        if not project.motion_paths(self.key, sprite, version=version):
            self.refresh_versions()
            self.studio.status("所选版本的动作帧不完整，已保留原版本。", True)
            return
        saved_note = project.motion_notes().get(self.key, "")
        try:
            project.select_motion(self.key, version, sprite)
        except (OSError, ValueError) as error:
            self.studio.status(f"无法选用动作版本。{error}", True)
            return
        if self.note.toPlainText() == saved_note:
            self.note.setPlainText(project.motion_notes().get(self.key, ""))
        self.refresh_versions()
        self.studio.portrait_page.refresh_controls()
        if self.studio.pet.project is project and self.studio.pet.sprite == sprite:
            self.studio.pet.refresh_assets()
        if self.key == "idle_stand" and project.playback_enabled(sprite, self.key):
            self.studio.standing_changed({sprite})

    def load_frames(self, frames):
        motion = MOTION_BY_KEY[self.key]
        reset_count = 0
        if (self.key == "idle_sit" and frames and self.version_bar.active
                and self.actions.currentData() != self.version_bar.active
                and read_json(frames[0].parent / "generation.json").get("pose_standard") == "side-left"):
            reset_count = sum("idle_sit" in MOTION_BY_KEY[key].dependencies for key in self.counts)
        self.version_warning.setVisible(bool(reset_count))
        if reset_count:
            self.version_warning.setText(f"选用此坐姿后，这套服装有 {reset_count} 个关联动作需重新同步。")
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
            status = f"未生成 · {MOTION_BY_KEY[self.key].count} 帧" if sprite else "先选用立绘"
        motion = MOTION_BY_KEY[self.key]
        name = motion.label
        prefix = {"站立动作": "站姿 · ", "坐姿动作": "坐姿 · "}.get(motion.group, "")
        self.motion_group.setText(prefix + name)
        if self.approve.isEnabled() and not pending:
            status = "预览 · " + status
        elif self.key in self.candidate_missing and self.player.frames and not pending:
            status += " · 候选需重新同步" if self.key in self.candidate_stale else " · 候选待同步"
        set_badge(self.motion_badge, status, ready=bool(self.player.frames) and not pending and not self.approve.isEnabled())
        if not sprite:
            empty = "为这套服装选用立绘后，即可制作动作"
        elif self.key in self.missing:
            empty = "同步这套服装的动作后即可播放"
        else:
            empty = self.items[self.key].toolTip(0) or "生成后可播放或逐帧查看"
        self.player.preview.set_empty(empty)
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
        layout = page(self)
        controls, control_layout = card("运行设置")
        controls.setMinimumWidth(262)
        controls.setMaximumWidth(332)
        controls.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        control_layout.setContentsMargins(14, 12, 14, 12)
        control_layout.setSpacing(9)
        layout.addWidget(controls, 27)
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
        control_layout.addLayout(horizontal(self.through, None, studio.startup_box()))
        self.live_hint = label("", "small", wrap=True)
        control_layout.addWidget(self.live_hint)
        line = QWidget()
        line.setObjectName("separator")
        line.setFixedHeight(1)
        control_layout.addWidget(line)
        control_layout.addWidget(label("自动行为", "cardTitle"))
        control_layout.addWidget(label("平均间隔 · 每次随机浮动 20%", "small"))
        self.intervals = {}
        self.steps = {}
        for kind, title in (("action", "触发动作"), ("posture", "变换姿势"), ("outfit", "切换服装")):
            field = QSpinBox()
            field.setRange(*INTERVAL_LIMITS)
            field.setSuffix(" 秒")
            field.setAccessibleName(f"{title}平均间隔")
            field.setKeyboardTracking(False)
            field.setButtonSymbols(QSpinBox.NoButtons)
            field.setAlignment(Qt.AlignCenter)
            field.setFixedWidth(83)
            field.valueChanged.connect(partial(self.change_interval, kind))
            self.intervals[kind] = field
            less = button("−", field.stepDown, "step")
            more = button("＋", field.stepUp, "step")
            less.setAccessibleName(f"减少{title}间隔")
            more.setAccessibleName(f"增加{title}间隔")
            for step in (less, more):
                step.setAutoRepeat(True)
            self.steps[kind] = (less, more)
            control_layout.addLayout(horizontal(label(title), None, less, field, more, spacing=3))
        self.interval_hint = label("", "small", wrap=True)
        control_layout.addWidget(self.interval_hint)
        control_layout.addStretch()
        control_layout.addWidget(label("托盘图标", "cardTitle"))
        self.tray = label("")
        self.tray.setFixedSize(36, 36)
        control_layout.addLayout(horizontal(self.tray, button("选择图片", studio.choose_icon),
                                             button("使用立绘", studio.reset_icon, "quiet"), None, spacing=4))

        preview_card, preview_layout = card()
        self.available = label("等待立绘", "badge")
        self.wearing = ElidedLabel("cardTitle")
        header = horizontal(self.wearing, self.available)
        header.setStretch(0, 1)
        preview_layout.addLayout(header)
        self.preview = Artboard("先在衣柜选用立绘，再部署到桌面")
        self.preview.empty_symbol = "desktop"
        preview_layout.addWidget(self.preview, 1)
        self.assets = label("", "small", wrap=True)
        self.edit_outfit = button("管理服装", lambda: self.edit(0), "quiet")
        self.edit_motions = button("管理动作", lambda: self.edit(1), "quiet")
        summary = horizontal(self.assets, self.edit_outfit, self.edit_motions)
        summary.setStretch(0, 1)
        preview_layout.addLayout(summary)
        self.start = button("部署到桌面", studio.activate_pet, "primary")
        self.go_wardrobe = button("去衣柜选用立绘", lambda: self.edit(0), "primary")
        self.stop = button("收起桌宠", studio.stop_pet)
        self.save = button("保存当前设置", studio.save_pet_defaults, "quiet")
        self.save.setToolTip("保存桌宠的位置、大小、透明度与窗口穿透")
        self.saved_timer = QTimer(self, interval=1600, singleShot=True)
        self.saved_timer.timeout.connect(lambda: self.save.setText("保存当前设置"))
        preview_layout.addLayout(horizontal(self.save, None, self.stop, self.start, self.go_wardrobe))
        layout.addWidget(preview_card, 73)

    def edit(self, index):
        wardrobe = self.studio.wardrobe_page
        if wardrobe.outfits.isEnabled():
            outfit = self.studio.project.desktop_outfit()
            if outfit.sprite:
                wardrobe.outfits.setCurrentIndex(wardrobe.outfits.findData(outfit.id))
            if index == 0:
                wardrobe.tabs.setCurrentIndex(0)
        self.studio.set_stage(index)

    def update_preview(self):
        if self.saved_timer.isActive():
            self.saved_timer.stop()
            self.save.setText("保存当前设置")
        self.preview.art_scale = self.scale.value() / SCALE_RANGE[1]
        self.preview.art_opacity = self.opacity.value() / 100
        self.preview.update()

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
        self.update_preview()

    def sync_live(self):
        if self.studio.pet.project is not None and self.studio.pet.project is self.studio.project:
            self.sync_settings()

    def apply_live(self, setter, value):
        self.update_preview()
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
        count = sum(p.playback_enabled(sprite, key) for key in available)
        can_sit = bool(self.studio.pet.paths.get("idle_sit")) if current else "idle_sit" in available and p.playback_enabled(sprite, "idle_sit")
        outfit_id = self.studio.pet.outfit_id if current else p.desktop_outfit().id
        can_change = bool(sprite and p.other_outfits(outfit_id, sprite))
        hints = []
        if not can_sit:
            hints.append("换姿需要开启坐姿待机。")
        if not can_change:
            hints.append("换装需要开启两套服装。")
        self.interval_hint.setText("".join(hints))
        self.interval_hint.setVisible(bool(hints))
        for kind, field in self.intervals.items():
            with QSignalBlocker(field):
                field.setValue(p.mean_interval(kind))
                field.setEnabled({"action": True, "posture": can_sit, "outfit": can_change}[kind])
                for step in self.steps[kind]:
                    step.setEnabled(field.isEnabled())
        self.live_hint.setText("自动保存。双击托盘图标可关闭穿透。" if not active or current
                               else "切换到该桌宠后应用大小、透明度和穿透设置。")
        outfit = p.outfit(outfit_id)
        total = len(p.enabled_outfits())
        self.wearing.setText(f"桌面预览  /  {outfit.name}" if portrait else "桌面预览")
        self.assets.setText(f"已开启 {total} 套服装 · {count} 个动作" if portrait else "")
        self.assets.setVisible(bool(portrait))
        self.edit_outfit.setVisible(bool(portrait))
        self.edit_motions.setVisible(bool(portrait))
        self.go_wardrobe.setVisible(not portrait)
        set_badge(self.available, "桌面运行中" if current else ("待部署" if portrait else "等待立绘"), ready=current)
        self.start.setText("重新部署" if current else ("切换到桌面" if active else "部署到桌面"))
        self.start.setVisible(bool(portrait))
        self.start.setEnabled(portrait is not None and not self.studio.busy)
        self.stop.setEnabled(current)
        self.stop.setVisible(current)
        self.save.setEnabled(current)
        self.save.setVisible(current)
