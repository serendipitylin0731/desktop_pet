from functools import partial

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QHeaderView, QSizePolicy, QTabWidget, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from .catalog import TRANSFORM_COUNT, TRANSFORM_FRAME_MS, transform_interval
from .pages import PortraitPage, page
from .player import FramePlayer
from .store import ORIGINAL_OUTFIT, read_json
from .console import load_console_portrait
from .widgets import GenerationButton, button, card, combo, horizontal, label, textarea


class WardrobePage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.drafts = {}
        self.outfit_draft_key = None
        self.transform_draft_key = None
        self.missing_pairs = []
        layout = page(self, "衣柜", "为每套服装导入照片。脸部、发型、神态与穿着均参考该套照片。")
        self.photo_hint = layout.itemAt(1).widget()
        self.outfits = combo("当前服装")
        self.outfits.setMinimumWidth(170)
        self.outfits.setMaximumWidth(290)
        self.outfits.currentIndexChanged.connect(self.choose_outfit)
        self.rename = button("改名", studio.rename_outfit, "quiet")
        self.add = button("＋ 添加服装", studio.add_outfit)
        self.wear = button("设为桌宠服装", self.wear_outfit)
        layout.addLayout(horizontal(label("当前服装", "section"), self.outfits, self.rename, None, self.add, self.wear))
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.switch_tab)
        self.portrait = PortraitPage(studio)
        self.tabs.addTab(self.portrait, "照片与立绘")
        self.tabs.addTab(self.build_transform_panel(), "变装帧")
        layout.addWidget(self.tabs, 1)

    def build_transform_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 8, 0, 0)
        row = horizontal(spacing=12)
        sidebar, side = card("桌面服装")
        sidebar.setMinimumWidth(204)
        sidebar.setMaximumWidth(248)
        self.outfit_tree = QTreeWidget()
        self.outfit_tree.setAccessibleName("桌面服装部署")
        self.outfit_tree.setRootIsDecorated(False)
        self.outfit_tree.setHeaderLabels(["服装", "部署"])
        self.outfit_tree.header().setStretchLastSection(False)
        self.outfit_tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.outfit_tree.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.outfit_tree.header().resizeSection(1, 54)
        self.outfit_tree.setIconSize(QSize(40, 46))
        self.outfit_tree.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.outfit_tree.itemClicked.connect(self.select_row)
        self.outfit_buttons = {}
        self.outfit_rows = {}
        side.addWidget(self.outfit_tree, 1)
        side.addWidget(label("开启的服装可在桌面自动轮换，也可从托盘切换。", "small", wrap=True))
        row.addWidget(sidebar, 1)
        self.source = combo("变装起始服装")
        self.target = combo("变装目标服装")
        for item in (self.source, self.target):
            item.setMinimumWidth(102)
            item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            item.currentIndexChanged.connect(self.change_pair)
        self.transform_status = label("", "badge")
        render, body = card()
        self.pair_hint = label("", "small")
        controls = horizontal(label("双向变装", "cardTitle"), self.source, label("⇄", "section"), self.target,
                              self.transform_status)
        controls.setStretch(1, 1)
        controls.setStretch(3, 1)
        body.addLayout(controls)
        self.player = FramePlayer("选择两套服装后生成双向变装",
                                  zoom_title="双向变装预览", interval=TRANSFORM_FRAME_MS, paired=True)
        body.addWidget(self.player, 1)
        row.addWidget(render, 3)
        layout.addLayout(row, 1)
        prompt, prompt_layout = card()
        prompt_layout.addLayout(horizontal(label("变装效果", "cardTitle"), self.pair_hint, None))
        self.transform_note = textarea("可选，输入颜色（金色、银白、玫瑰粉、薄荷青、紫色或 #RRGGBB）与强度（轻柔、明亮、无特效），例如「银白 轻柔」。")
        self.transform_note.setFixedHeight(56)
        self.transform_note.setAccessibleName("本次变装提示词")
        prompt_layout.addWidget(self.transform_note)
        self.submit_transform = GenerationButton(self.studio, "生成双向变装", self.generate_transform)
        self.next_pair = button("下一组", self.open_next_pair)
        self.next_motion = button("前往动作", self.continue_to_motions)
        self.transform_timing = label("", "small")
        self.transform_timing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        buttons = horizontal(self.transform_timing, self.submit_transform, self.next_pair, self.next_motion)
        buttons.setStretch(0, 1)
        prompt_layout.addLayout(buttons)
        layout.addWidget(prompt)
        return panel

    def select_row(self, item, column):
        if column == 0 and self.outfits.isEnabled():
            self.outfits.setCurrentIndex(self.outfits.findData(item.data(0, Qt.UserRole)))

    def populate_outfit_rows(self):
        p = self.studio.project
        self.outfit_tree.clear()
        self.outfit_buttons.clear()
        self.outfit_rows.clear()
        for outfit in p.outfits():
            item = QTreeWidgetItem(self.outfit_tree, [outfit.name])
            item.setData(0, Qt.UserRole, outfit.id)
            item.setToolTip(0, outfit.name)
            if outfit.sprite:
                item.setIcon(0, QIcon(str(p.portrait(outfit.sprite))))
            control = button("", style="playback")
            control.setCheckable(True)
            control.setAccessibleName(f"{outfit.name}桌面部署")
            control.toggled.connect(partial(self.toggle_outfit, outfit.id))
            self.outfit_tree.setItemWidget(item, 1, control)
            self.outfit_buttons[outfit.id] = control
            self.outfit_rows[outfit.id] = item

    def toggle_outfit(self, outfit_id, enabled):
        project, pet = self.studio.project, self.studio.pet
        if self.studio.busy or (pet.project is project and pet.outfit_change):
            self.refresh_controls()
            return
        try:
            project.set_outfit_enabled(outfit_id, enabled)
        except (OSError, ValueError) as error:
            self.studio.status(f"无法保存服装设置。{error}", True)
        else:
            if pet.project is project:
                if not enabled and outfit_id == pet.outfit_id:
                    pet.switch_outfit(project.desktop_outfit().id)
                pet.schedule("outfit", restart=False)
            self.studio.home.refresh()
        self.refresh_controls()

    def refresh_directions(self):
        self.player.set_directions(self.source.currentText(), self.target.currentText())

    def set_project(self, portrait):
        self.drafts.clear()
        self.outfit_draft_key = self.transform_draft_key = None
        self.tabs.setCurrentIndex(0)
        with QSignalBlocker(self.source), QSignalBlocker(self.target):
            self.source.clear()
            self.target.clear()
        self.refresh(ORIGINAL_OUTFIT, portrait)

    def refresh(self, selected=None, portrait=None):
        project = self.studio.project
        selected = selected or self.selected_id() or ORIGINAL_OUTFIT
        with QSignalBlocker(self.outfits), QSignalBlocker(self.studio.motion_page.outfits):
            self.outfits.clear()
            for outfit in project.outfits():
                self.outfits.addItem(outfit.name, outfit.id)
            self.outfits.setCurrentIndex(max(0, self.outfits.findData(selected)))
        self.populate_outfit_rows()
        self.choose_outfit(portrait=portrait)

    def selected_id(self):
        return self.outfits.currentData() or ORIGINAL_OUTFIT

    def choose_outfit(self, *_, portrait=None):
        project = self.studio.project
        chosen = self.selected_id()
        if self.outfit_draft_key:
            self.drafts[self.outfit_draft_key] = self.portrait.note.toPlainText()
        self.outfit_draft_key = ("outfit", chosen)
        self.portrait.set_project(portrait or load_console_portrait(project, chosen))
        if self.outfit_draft_key in self.drafts:
            self.portrait.note.setPlainText(self.drafts[self.outfit_draft_key])
        self.refresh_controls()
        self.fill_pairs(project.outfit(chosen).sprite)
        motion = self.studio.motion_page
        with QSignalBlocker(motion.outfits):
            motion.outfits.setCurrentIndex(self.outfits.currentIndex())
        if self.studio.stack.currentIndex() == 1 and 1 not in self.studio.pending_pages:
            motion.refresh_versions()

    def refresh_controls(self):
        project, busy = self.studio.project, self.studio.busy
        outfit = project.outfit(self.selected_id())
        active = self.studio.pet.project is project
        selected_sprite = self.studio.pet.sprite if active else project.desktop_outfit().sprite
        chosen = outfit and outfit.sprite and selected_sprite == outfit.sprite
        self.wear.setText("已穿在桌宠身上" if chosen and active else ("已设为桌宠服装" if chosen else "设为桌宠服装"))
        changing = active and self.studio.pet.outfit_change is not None
        ready = {o.id for o in project.enabled_outfits()}
        self.wear.setToolTip("在「变装帧」左侧开启部署" if outfit and outfit.sprite and outfit.id not in ready else "")
        self.wear.setEnabled(self.selected_id() in ready and not chosen and not busy and not changing)
        if outfit and outfit.sprite and outfit.id not in ready:
            self.wear.setText("部署已关闭")
        for o in project.outfits():
            control = self.outfit_buttons.get(o.id)
            if control is None:
                continue
            on = o.id in ready
            only = on and len(ready) == 1
            with QSignalBlocker(control):
                control.setChecked(on)
            control.setText(("开启" if on else "关闭") if o.sprite else "待选")
            control.setEnabled(bool(o.sprite) and not only and not busy and not changing)
            hint = "关闭后仍可编辑、同步和预览" if on else "开启后允许在桌面穿着这套服装"
            if only:
                hint = "至少保留一套可部署的服装"
            control.setToolTip(hint if o.sprite else "请先选用立绘")
        if self.selected_id() in self.outfit_rows:
            self.outfit_tree.setCurrentItem(self.outfit_rows[self.selected_id()])
        self.add.setEnabled(not busy)
        self.rename.setEnabled(bool(outfit))
        choosing = self.studio.job_button not in (self.portrait.submit, self.submit_transform)
        self.outfits.setEnabled(choosing)
        self.outfit_tree.setEnabled(choosing)
        self.studio.motion_page.outfits.setEnabled(choosing)
        self.portrait.refresh_controls()
        self.update_transform_controls()

    def fill_pairs(self, selected):
        project = self.studio.project
        choices = [outfit for outfit in project.outfits() if outfit.sprite]
        desktop = project.desktop_outfit().sprite
        partners = [o.sprite for o in choices if o.sprite != selected]
        partners.sort(key=lambda sprite: sprite != desktop)
        self.missing_pairs = [sprite for sprite in partners if selected
                              and not project.transform_paths(sprite, selected, allow_reverse=True)]
        sources = self.missing_pairs or partners
        source = sources[0] if sources else selected
        target = selected if partners and selected else next((s for s in partners if s != source), None)
        with QSignalBlocker(self.source), QSignalBlocker(self.target):
            for widget in (self.source, self.target):
                widget.clear()
                for outfit in choices:
                    widget.addItem(outfit.name, outfit.sprite)
                widget.setPlaceholderText("先生成服装")
            self.source.setCurrentIndex(self.source.findData(source))
            self.target.setCurrentIndex(self.target.findData(target))
        self.change_pair()

    def open_next_pair(self):
        if self.missing_pairs:
            selected = self.studio.project.outfit(self.selected_id()).sprite
            with QSignalBlocker(self.source), QSignalBlocker(self.target):
                self.source.setCurrentIndex(self.source.findData(self.missing_pairs[0]))
                self.target.setCurrentIndex(self.target.findData(selected))
            self.change_pair()
            self.tabs.setCurrentIndex(1)

    def continue_to_motions(self):
        if self.portrait.sync.isEnabled():
            self.studio.sync_outfit_motions()
        else:
            self.studio.set_stage(1)

    def change_pair(self):
        source, target = self.source.currentData(), self.target.currentData()
        project = self.studio.project
        paths, reverse = project.transform_pair(source, target)
        self.refresh_directions()
        frame_count = len(paths) or TRANSFORM_COUNT
        interval = transform_interval(frame_count)
        self.player.timer.setInterval(interval)
        self.player.set_frames(paths, hold_last=True, reverse=reverse)
        origin = "本地合成" if frame_count == TRANSFORM_COUNT else "旧版"
        self.transform_timing.setText(f"{origin} · {frame_count} 帧 · {interval} 毫秒 / 帧 · 双向可用")
        selected = project.outfit(self.selected_id()).sprite
        if paths and selected in (source, target):
            self.missing_pairs = [item for item in self.missing_pairs if item not in (source, target)]
        count = len(self.missing_pairs)
        self.tabs.setTabText(1, f"变装帧（{count} 组待生成）" if count else "变装帧")
        direction = "双向已生成"
        if paths and frame_count != TRANSFORM_COUNT and paths[0].name != "f01.png":
            direction = "逆向播放"
        self.transform_status.setText(f"{direction} · {len(paths)} 帧" if paths else "待生成")
        if self.transform_draft_key:
            self.drafts[self.transform_draft_key] = self.transform_note.toPlainText()
        self.transform_draft_key = ("transform", frozenset((source, target)))
        saved = read_json(paths[0].parent / "generation.json").get("note", "") if paths else ""
        self.transform_note.setPlainText(self.drafts.get(self.transform_draft_key, saved))
        self.update_transform_controls()

    def update_transform_controls(self):
        permitted = not self.studio.busy
        source, target = self.source.currentData(), self.target.currentData()
        available = self.source.count() > 1 and permitted
        self.source.setEnabled(available)
        self.target.setEnabled(available)
        self.transform_note.setEnabled(available)
        valid = bool(source and target and source != target)
        self.submit_transform.update_state(valid, "重新生成双向变装" if self.player.frames else None)
        selected = self.studio.project.outfit(self.selected_id()).sprite
        pending = self.missing_pairs
        current = selected in (source, target) and any(other in (source, target) for other in pending)
        self.next_pair.setVisible(bool(pending) and not current)
        self.next_pair.setEnabled(permitted)
        self.next_motion.setVisible(bool(valid and not pending and selected in (source, target)
                                         and self.portrait.versions.currentData() == selected))
        self.next_motion.setEnabled(permitted)
        self.next_motion.setText(self.portrait.sync.text() if self.portrait.sync.isEnabled() else "前往动作")
        if self.source.count() < 2:
            hint = "请先为两套服装选用立绘。"
        elif pending:
            hint = "先生成变装帧，再同步动作。" if current else f"当前服装还有 {len(pending)} 组变装帧待生成。"
        else:
            hint = "可调整效果后重新生成。" if self.player.frames else "请选择两套不同的服装。"
        self.pair_hint.setText(hint)

    def wear_outfit(self):
        self.studio.wear_outfit(self.selected_id())

    def generate_transform(self):
        self.studio.submit_transform(self.source.currentData(), self.target.currentData(), self.transform_note.toPlainText().strip())

    def switch_tab(self, index):
        self.photo_hint.setVisible(index == 0)
        if index == 0 and hasattr(self, "player"):
            self.player.pause()
        elif index == 1:
            self.update_transform_controls()

    def pause(self):
        self.player.pause()
