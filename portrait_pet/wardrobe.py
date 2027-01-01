from functools import partial

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QStackedWidget, QTabBar, QTreeWidgetItem, QVBoxLayout, QWidget

from .catalog import TRANSFORM_COUNT, TRANSFORM_FRAME_MS, transform_interval
from .console import load_console_portrait, outfit_cover
from .pages import PortraitPage, page
from .player import FramePlayer
from .store import ORIGINAL_OUTFIT, read_json
from .symbols import decorate
from .widgets import GenerationButton, button, card, combo, horizontal, label, set_badge
from .workspace import Collection, DesktopSwitch, PromptBox


class WardrobePage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.drafts = {}
        self.outfit_draft_key = None
        self.transform_draft_key = None
        self.missing_pairs = []
        # The studio places these controls above the page stack. The same
        # selection drives portrait, outfit pairing and motion preview.
        self.outfit_bar = QWidget()
        toolbar = QHBoxLayout(self.outfit_bar)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(7)
        toolbar.addWidget(label("预览服装", "section"))
        self.outfits = combo("预览服装")
        self.outfits.setIconSize(QSize(26, 26))
        self.outfits.setFixedWidth(196)
        self.outfits.currentIndexChanged.connect(self.choose_outfit)
        self.rename = button("改名", studio.rename_outfit, "quiet")
        self.rename.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.rename.setAccessibleName("服装改名")
        self.wear = button("穿到桌面", self.wear_outfit)
        self.wear_state = label("", "ready")
        toolbar.addWidget(self.outfits, 1)
        toolbar.addWidget(self.rename)
        toolbar.addWidget(self.wear)
        toolbar.addWidget(self.wear_state)
        self.tabs = QTabBar()
        self.tabs.setAccessibleName("衣柜编辑内容")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.addTab("照片与立绘")
        self.tabs.addTab("双向换装")

        layout = page(self)
        self.collection = Collection("服装")
        side = self.collection.body
        self.outfit_tree = self.collection.tree
        self.outfit_tree.setRootIsDecorated(False)
        self.outfit_tree.setObjectName("outfitCatalog")
        self.outfit_tree.setIconSize(QSize(42, 48))
        self.outfit_tree.chosen.connect(self.select_row)
        self.outfit_buttons = {}
        self.outfit_rows = {}
        side.addWidget(label("开启的服装可在桌面自动轮换。", "small", wrap=True))
        self.add = decorate(button("添加服装", studio.add_outfit), "add", 16)
        side.addWidget(self.add)
        layout.addWidget(self.collection, 27)
        self.panels = QStackedWidget()
        self.portrait = PortraitPage(studio)
        self.panels.addWidget(self.portrait)
        self.panels.addWidget(self.build_transform_panel())
        self.tabs.currentChanged.connect(self.switch_tab)
        layout.addWidget(self.panels, 73)

    def build_transform_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.source = combo("搭配服装")
        self.source.setMinimumWidth(122)
        self.source.setMaximumWidth(260)
        self.source.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.source.setIconSize(QSize(26, 26))
        self.source.setPlaceholderText("暂无可搭配的服装")
        self.source.currentIndexChanged.connect(self.change_pair)
        self.transform_status = label("", "badge")
        render, body = card()
        self.pair_hint = label("", "small", wrap=True)
        self.pair_title = label("搭配服装", "cardTitle")
        self.setup_pair = button("", self.prepare_partner)
        controls = horizontal(self.pair_title, self.source, None, self.transform_status, self.setup_pair)
        controls.setStretch(1, 3)
        controls.setStretch(2, 1)
        body.addLayout(controls)
        self.player = FramePlayer("选用两套立绘后可制作换装",
                                  zoom_title="双向换装预览", interval=TRANSFORM_FRAME_MS, paired=True)
        body.addWidget(self.player, 1)
        layout.addWidget(render, 1)
        prompt = self.prompt = PromptBox("换装效果", self.pair_hint,
                           "选填，如「银白 轻柔」「玫瑰粉 明亮」「#78BEE5」或「无特效」。", "本次换装提示词")
        self.transform_note = prompt.note
        self.submit_transform = GenerationButton(self.studio, "生成双向换装", self.generate_transform, note=self.transform_note)
        self.next_pair = button("下一组", self.open_next_pair)
        self.next_motion = button("前往动作", self.continue_to_motions)
        self.transform_timing = label("", "small", wrap=True)
        self.transform_timing.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        prompt.controls.addWidget(self.transform_timing, 2)
        prompt.controls.addStretch(1)
        for control in (self.next_pair, self.next_motion, self.submit_transform):
            prompt.controls.addWidget(control)
        layout.addWidget(prompt)
        return panel

    def select_row(self, item, column=0):
        if column == 0 and self.outfits.isEnabled():
            self.outfits.setCurrentIndex(self.outfits.findData(item.data(0, Qt.UserRole)))

    def populate_outfit_rows(self):
        p = self.studio.project
        with QSignalBlocker(self.outfit_tree):
            self.outfit_tree.clear()
            self.outfit_buttons.clear()
            self.outfit_rows.clear()
            for outfit in p.outfits():
                item = QTreeWidgetItem(self.outfit_tree, [outfit.name])
                item.setData(0, Qt.UserRole, outfit.id)
                item.setToolTip(0, outfit.name)
                if cover := outfit_cover(p, outfit):
                    icon = QIcon(str(p.portrait(cover)))
                    item.setIcon(0, icon)
                    self.outfits.setItemIcon(self.outfits.findData(outfit.id), icon)
                control = DesktopSwitch(f"{outfit.name} · 桌面服装")
                control.toggled.connect(partial(self.toggle_outfit, outfit.id))
                self.outfit_tree.setItemWidget(item, 1, control)
                self.outfit_buttons[outfit.id] = control
                self.outfit_rows[outfit.id] = item
        self.collection.filter_rows()

    def rename_current(self):
        outfit = self.studio.project.outfit(self.selected_id())
        self.outfits.setItemText(self.outfits.currentIndex(), outfit.name)
        self.populate_outfit_rows()
        self.refresh_directions()
        if self.outfit_rows[outfit.id].isHidden():
            self.collection.search.clear()
        self.refresh_controls()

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
            self.studio.refresh_identity()
            self.studio.home.refresh()
        self.refresh_controls()

    def target_sprite(self):
        return self.studio.project.outfit(self.selected_id()).sprite

    def refresh_directions(self):
        self.player.set_directions(self.source.currentText(), self.outfits.currentText())

    def set_project(self, portrait):
        self.drafts.clear()
        self.portrait.note_version = None
        self.portrait.version_drafts.clear()
        self.outfit_draft_key = self.transform_draft_key = None
        self.tabs.setCurrentIndex(0)
        with QSignalBlocker(self.source):
            self.source.clear()
        self.refresh(portrait.outfit_id, portrait)

    def refresh(self, selected=None, portrait=None):
        project = self.studio.project
        selected = selected or self.selected_id() or ORIGINAL_OUTFIT
        self.collection.search.clear()
        with QSignalBlocker(self.outfits):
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
        row = self.outfit_rows.get(chosen)
        if row and row.isHidden():
            self.collection.search.clear()
        if self.outfit_draft_key:
            self.drafts[self.outfit_draft_key] = (self.portrait.versions.currentData(),
                                                  self.portrait.note.toPlainText(), self.portrait.revise.isChecked())
        self.outfit_draft_key = ("outfit", chosen)
        # The reference photo can be much larger than an animation frame.
        # Decode it only when its own editor is opened.
        defer = portrait is None and (self.studio.stack.currentIndex() != 0 or self.tabs.currentIndex() != 0)
        self.portrait.set_project(portrait or load_console_portrait(project, chosen, include_photo=not defer),
                                  defer_photo=defer)
        if self.outfit_draft_key in self.drafts:
            version, note, revise = self.drafts[self.outfit_draft_key]
            index = self.portrait.versions.findData(version)
            if index >= 0:
                self.portrait.versions.setCurrentIndex(index)
            self.portrait.note.setPlainText(note)
            self.portrait.revise.setChecked(revise)
        self.fill_pairs()
        self.refresh_controls()
        if self.studio.stack.currentIndex() == 1 and 1 not in self.studio.pending_pages:
            self.studio.motion_page.refresh_versions(outfit_changed=True)

    def refresh_controls(self):
        project, busy = self.studio.project, self.studio.busy
        outfit = project.outfit(self.selected_id())
        active = self.studio.pet.project is project
        selected_sprite = self.studio.pet.sprite if active else project.desktop_outfit().sprite
        chosen = outfit and outfit.sprite and selected_sprite == outfit.sprite
        changing = active and self.studio.pet.outfit_change is not None
        ready = {o.id for o in project.enabled_outfits()}
        if changing:
            caption, hint = "换装中…", "桌宠正在换装"
        elif not outfit.sprite:
            caption, hint = "待选用立绘", "先在衣柜中选用立绘"
        elif outfit.id not in ready:
            caption, hint = "未开启部署", "请在衣柜左侧开启这套服装的桌面开关"
        elif chosen:
            caption, hint = ("桌面使用中", "当前桌面正在使用这套服装") if active else ("默认服装", "下次部署会穿着这套服装")
        else:
            caption, hint = ("穿到桌面", "给运行中的桌宠换装") if active else ("设为部署服装", "下次部署时穿着这套服装")
        can_wear = self.selected_id() in ready and not chosen and not changing
        self.wear.setVisible(can_wear)
        self.wear.setText("穿到桌面" if active else "设为部署服装")
        self.wear.setToolTip(hint)
        self.wear.setEnabled(can_wear and not busy)
        self.wear_state.setVisible(bool(outfit.sprite and not can_wear))
        self.wear_state.setToolTip(hint)
        set_badge(self.wear_state, caption, ready=bool(chosen and not changing))
        outfits = project.outfits()
        self.outfit_tree.headerItem().setText(0, f"服装  ·  {len(ready)}/{len(outfits)} 已开启")
        for o in outfits:
            control = self.outfit_buttons.get(o.id)
            if control is None:
                continue
            on = o.id in ready
            only = on and len(ready) == 1
            with QSignalBlocker(control):
                control.setChecked(on)
            hint = "关闭后仍可编辑、同步和预览" if on else "开启后允许桌宠穿这套服装"
            if only:
                hint = "至少保留一套可部署的服装"
            draft = not self.outfit_rows[o.id].icon(0).isNull()
            control.show_state(o.sprite, not only and not busy and not changing, hint if o.sprite else "请先选用立绘",
                               "待选用" if draft else "待制作")
        row = self.outfit_rows.get(self.selected_id())
        if row and self.outfit_tree.currentItem() is not row:
            with QSignalBlocker(self.outfit_tree):
                self.outfit_tree.setCurrentItem(row)
                self.outfit_tree.scrollToItem(row)
        self.add.setEnabled(not busy)
        self.rename.setEnabled(bool(outfit))
        choosing = self.studio.job_button not in (self.portrait.submit, self.submit_transform)
        self.outfits.setEnabled(choosing)
        self.outfit_tree.setEnabled(choosing)
        self.outfits.setToolTip(outfit.name + "。切换预览不会改变桌面服装。")
        self.portrait.refresh_controls()
        self.update_transform_controls()

    def fill_pairs(self):
        project = self.studio.project
        selected = self.target_sprite()
        desktop = project.desktop_outfit().sprite
        partners = [o for o in project.outfits() if selected and o.sprite and o.sprite != selected]
        partners.sort(key=lambda o: o.sprite != desktop)
        self.missing_pairs = [o.sprite for o in partners if not project.transform_paths(o.sprite, selected, allow_reverse=True)]
        with QSignalBlocker(self.source):
            self.source.clear()
            for outfit in partners:
                icon = self.outfits.itemIcon(self.outfits.findData(outfit.id))
                self.source.addItem(icon, outfit.name, outfit.sprite)
            if partners:
                self.source.setCurrentIndex(self.source.findData(self.missing_pairs[0]) if self.missing_pairs else 0)
        self.change_pair()

    def prepare_partner(self):
        if self.target_sprite():
            partner = next((o for o in self.studio.project.outfits() if not o.sprite), None)
            if not partner:
                self.studio.add_outfit()
                return
            self.outfits.setCurrentIndex(self.outfits.findData(partner.id))
        self.tabs.setCurrentIndex(0)

    def open_next_pair(self):
        if self.missing_pairs:
            self.source.setCurrentIndex(self.source.findData(self.missing_pairs[0]))
            self.tabs.setCurrentIndex(1)

    def continue_to_motions(self):
        if self.portrait.sync.isEnabled():
            self.studio.sync_outfit_motions()
        else:
            self.studio.set_stage(1)

    def change_pair(self):
        source, target = self.source.currentData(), self.target_sprite()
        paths, reverse = self.studio.project.transform_pair(source, target)
        self.refresh_directions()
        frame_count = len(paths) or TRANSFORM_COUNT
        interval = transform_interval(frame_count)
        self.player.timer.setInterval(interval)
        self.player.set_frames(paths, hold_last=True, reverse=reverse)
        if source and target and not paths:
            self.player.preview.set_image(self.studio.project.portrait(source))
            self.player.reverse_preview.set_image(self.studio.project.portrait(target))
        origin = "本地合成" if frame_count == TRANSFORM_COUNT else "旧版"
        self.transform_timing.setText(f"{origin} · {frame_count} 帧 · {interval} 毫秒 / 帧" if source else "")
        self.transform_timing.setVisible(not paths)
        if paths and source in self.missing_pairs:
            self.missing_pairs.remove(source)
        count = len(self.missing_pairs)
        self.tabs.setTabText(1, f"换装（{count} 组待生成）" if count else "双向换装")
        direction = "双向已生成"
        if paths and frame_count != TRANSFORM_COUNT and paths[0].name != "f01.png":
            direction = "逆向播放"
        set_badge(self.transform_status, f"{direction} · {len(paths)} 帧" if paths else ("待生成" if source else "待配对"),
                  ready=bool(paths))
        if self.transform_draft_key:
            self.drafts[self.transform_draft_key] = self.transform_note.toPlainText()
        self.transform_draft_key = ("transform", frozenset((source, target)))
        saved = read_json(paths[0].parent / "generation.json").get("note", "") if paths else ""
        self.transform_note.setPlainText(self.drafts.get(self.transform_draft_key, saved))
        self.update_transform_controls()

    def update_transform_controls(self):
        permitted = not self.studio.busy
        source, target = self.source.currentData(), self.target_sprite()
        valid = bool(source and target and source != target)
        self.source.setVisible(valid)
        self.pair_title.setText("搭配服装" if valid else "双向换装")
        self.transform_status.setVisible(valid)
        self.setup_pair.setVisible(not valid and permitted)
        existing = any(not o.sprite for o in self.studio.project.outfits())
        self.setup_pair.setText("去选用立绘" if existing else "添加服装")
        self.prompt.setVisible(valid or not permitted)
        self.source.setEnabled(valid and permitted)
        self.transform_note.setEnabled(valid and permitted)
        self.submit_transform.update_state(valid, "重新生成双向换装" if self.player.frames else None)
        pending = self.missing_pairs
        self.next_pair.setVisible(bool(pending) and source not in pending)
        self.next_pair.setEnabled(permitted)
        self.next_motion.setVisible(bool(valid and not pending and self.portrait.versions.currentData() == target))
        self.next_motion.setEnabled(permitted)
        self.next_motion.setText(self.portrait.sync.text() if self.portrait.sync.isEnabled() else "前往动作")
        if not target:
            hint = "请先在「照片与立绘」选用当前服装的立绘。"
        elif not valid:
            hint = "另一套服装也选用立绘后，即可制作双向换装。"
        elif pending:
            hint = "先生成换装帧，再同步动作。" if source in pending else f"还有 {len(pending)} 组换装待生成。"
        else:
            hint = "色彩和强度可选。重新生成会同时更新两个方向。"
        self.pair_hint.setText(hint)
        self.player.preview.set_empty(hint if not valid else "生成后可播放换装过程")
        if not valid:
            self.player.preview.set_image()

    def wear_outfit(self):
        self.studio.wear_outfit(self.selected_id())

    def generate_transform(self):
        self.studio.submit_transform(self.source.currentData(), self.target_sprite(), self.transform_note.toPlainText().strip())

    def switch_tab(self, index):
        self.panels.setCurrentIndex(index)
        if index == 0:
            self.player.pause()
        elif index == 1:
            self.update_transform_controls()

    def pause(self):
        self.player.pause()
