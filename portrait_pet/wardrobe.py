from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QTabWidget, QVBoxLayout, QWidget

from .catalog import TRANSFORM_COUNT, TRANSFORM_FRAME_MS
from .pages import page
from .player import FramePlayer
from .store import ORIGINAL_OUTFIT, read_json
from .widgets import Artboard, button, card, combo, horizontal, label, textarea


class WardrobePage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.drafts = {}
        self.outfit_draft_key = None
        self.transform_draft_key = None
        layout = page(self, "衣柜", "为同一个桌宠制作多套服装，并为两套服装之间生成逐帧变装。")
        row = QHBoxLayout()
        row.setSpacing(13)
        list_card, entries = card("服装列表")
        list_card.setFixedWidth(221)
        self.list = QListWidget()
        self.list.setObjectName("wardrobeList")
        self.list.setAccessibleName("服装列表")
        self.list.currentItemChanged.connect(self.choose_outfit)
        entries.addWidget(self.list, 1)
        self.add = button("＋ 添加服装", studio.add_outfit)
        self.rename = button("改名", studio.rename_outfit, "quiet")
        entries.addLayout(horizontal(self.add, self.rename))
        row.addWidget(list_card)
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.switch_tab)
        self.tabs.addTab(self.build_outfit_panel(), "服装立绘")
        self.tabs.addTab(self.build_transform_panel(), "变装帧")
        row.addWidget(self.tabs, 1)
        layout.addLayout(row, 1)

    def build_outfit_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 8, 0, 0)
        self.outfit_status = label("", "badge")
        render, body = card("服装预览", self.outfit_status)
        self.art = Artboard("生成这套服装后，可在这里查看立绘")
        self.art.setMinimumHeight(224)
        body.addWidget(self.art, 1)
        self.version = combo("服装版本")
        self.version.currentIndexChanged.connect(self.choose_version)
        self.zoom = button("放大", lambda: self.studio.zoom_image(self.art.pixmap, "服装立绘"), "quiet")
        self.wear = button("设为桌宠服装", self.wear_outfit)
        body.addLayout(horizontal(self.version, self.zoom, None, self.wear))
        layout.addWidget(render, 1)
        self.editor, edit_layout = card("服装提示词")
        self.note = textarea("例如薄荷绿夹克、象牙白上衣、深蓝工装裤和白色帆布鞋。")
        self.note.setAccessibleName("服装提示词")
        edit_layout.addWidget(self.note)
        self.generate = button("生成这套服装", self.generate_outfit, "primary")
        edit_layout.addLayout(horizontal(label("保留原人物的脸、发型和画风。", "small"), None, self.generate))
        layout.addWidget(self.editor)
        return panel

    def build_transform_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 8, 0, 0)
        self.source = combo("变装起始服装")
        self.target = combo("变装目标服装")
        for item in (self.source, self.target):
            item.setMinimumWidth(140)
            item.currentIndexChanged.connect(self.change_pair)
        self.transform_status = label("", "badge")
        render, body = card("变装预览", self.transform_status)
        body.addLayout(horizontal(label("从", "section"), self.source, label("换到", "section"), self.target, None))
        self.player = FramePlayer("先生成两套服装，再制作变装帧。",
                                  zoom_title="变装帧预览", interval=TRANSFORM_FRAME_MS)
        body.addWidget(self.player, 1)
        layout.addWidget(render, 1)
        prompt, prompt_layout = card("变装提示词")
        self.transform_note = textarea("可选，例如让绸带从鞋面慢慢扫向肩膀，扫过一处才换一处衣料，脸和双脚保持稳定。")
        self.transform_note.setAccessibleName("本次变装提示词")
        prompt_layout.addWidget(self.transform_note)
        self.submit_transform = button("生成变装帧", self.generate_transform, "primary")
        prompt_layout.addLayout(horizontal(label(f"{TRANSFORM_COUNT} 帧 · {TRANSFORM_FRAME_MS} 毫秒 / 帧", "small"),
                                           None, self.submit_transform))
        layout.addWidget(prompt)
        return panel

    def set_project(self):
        self.drafts.clear()
        self.outfit_draft_key = self.transform_draft_key = None
        self.tabs.setCurrentIndex(0)
        with QSignalBlocker(self.source), QSignalBlocker(self.target):
            self.source.clear()
            self.target.clear()
        self.refresh(ORIGINAL_OUTFIT)

    def refresh(self, selected=None):
        project = self.studio.project
        selected = selected or self.selected_id() or ORIGINAL_OUTFIT
        with QSignalBlocker(self.list):
            self.list.clear()
            chosen = 0
            for index, outfit in enumerate(project.outfits()):
                suffix = "" if outfit.sprite else "  ·  待生成"
                entry = QListWidgetItem(outfit.name + suffix)
                entry.setData(Qt.UserRole, outfit.id)
                self.list.addItem(entry)
                if outfit.id == selected:
                    chosen = index
            self.list.setCurrentRow(chosen)
        self.choose_outfit()

    def selected_id(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def choose_outfit(self, *_):
        project = self.studio.project
        chosen = self.selected_id()
        outfit = project.outfit(chosen)
        versions = project.outfit_versions(chosen) if outfit and chosen != ORIGINAL_OUTFIT else []
        with QSignalBlocker(self.version):
            self.version.clear()
            for number, version in zip(range(len(versions), 0, -1), versions):
                self.version.addItem(f"版本 {number:02}", version)
            if versions:
                self.version.setCurrentIndex(self.version.findData(outfit.sprite))
        self.version.setVisible(chosen != ORIGINAL_OUTFIT)
        self.version.setPlaceholderText("暂无服装版本")
        self.editor.setVisible(chosen != ORIGINAL_OUTFIT)
        self.art.set_image(project.portrait(outfit.sprite) if outfit and outfit.sprite else None)
        text = project.portrait_info(outfit.sprite).get("note", "") if outfit and outfit.sprite else ""
        if self.outfit_draft_key:
            self.drafts[self.outfit_draft_key] = self.note.toPlainText()
        self.outfit_draft_key = ("outfit", chosen, outfit.sprite if outfit else None)
        self.note.setPlainText(self.drafts.get(self.outfit_draft_key, text))
        self.refresh_controls()
        self.fill_pairs(outfit.sprite if outfit else None)

    def choose_version(self):
        if version := self.version.currentData():
            self.studio.project.select_outfit_version(self.selected_id(), version)
            if 1 not in self.studio.pending_pages:
                self.studio.motion_page.refresh_outfits()
            self.choose_outfit()

    def refresh_controls(self):
        project, busy = self.studio.project, self.studio.busy
        outfit = project.outfit(self.selected_id())
        active = self.studio.pet.project is project
        selected_sprite = self.studio.pet.sprite if active else project.desktop_outfit().sprite
        chosen = outfit and outfit.sprite and selected_sprite == outfit.sprite
        self.wear.setText("已穿在桌宠身上" if chosen and active else ("已设为桌宠服装" if chosen else "设为桌宠服装"))
        self.outfit_status.setText(outfit.name if outfit else "待生成")
        changing = active and self.studio.pet.outfit_change is not None
        self.wear.setEnabled(bool(outfit and outfit.sprite and not chosen) and not busy and not changing)
        self.zoom.setEnabled(bool(outfit and outfit.sprite))
        self.add.setEnabled(bool(project.approved) and not busy)
        self.rename.setEnabled(bool(outfit))
        self.note.setEnabled(not busy)
        self.version.setEnabled(bool(self.version.count()) and not busy)
        self.generate.setEnabled(bool(project.approved and outfit and outfit.id != ORIGINAL_OUTFIT) and not busy)
        self.update_transform_controls()

    def fill_pairs(self, selected):
        project = self.studio.project
        choices = [outfit for outfit in project.outfits() if outfit.sprite]
        from_sprite = self.source.currentData() or project.desktop_outfit().sprite
        to_sprite = self.target.currentData()
        with QSignalBlocker(self.source), QSignalBlocker(self.target):
            for widget in (self.source, self.target):
                widget.clear()
                for outfit in choices:
                    widget.addItem(outfit.name, outfit.sprite)
                widget.setPlaceholderText("先生成服装")
            self.source.setCurrentIndex(max(0, self.source.findData(from_sprite)))
            if selected and selected != self.source.currentData():
                to_sprite = selected
            i = self.target.findData(to_sprite)
            if i < 0 or self.target.itemData(i) == self.source.currentData():
                i = next((index for index in range(len(choices)) if index != self.source.currentIndex()), -1)
            self.target.setCurrentIndex(i)
        self.change_pair()

    def change_pair(self):
        source, target = self.source.currentData(), self.target.currentData()
        project = self.studio.project
        direct = project.transform_paths(source, target)
        paths = direct or project.transform_paths(source, target, allow_reverse=True)
        self.player.set_frames(paths)
        self.transform_status.setText("已生成" if direct else ("已有逆向帧" if paths else "待生成"))
        if self.transform_draft_key:
            self.drafts[self.transform_draft_key] = self.transform_note.toPlainText()
        self.transform_draft_key = ("transform", source, target)
        saved = read_json(direct[0].parent / "generation.json").get("note", "") if direct else ""
        self.transform_note.setPlainText(self.drafts.get(self.transform_draft_key, saved))
        self.update_transform_controls()

    def update_transform_controls(self):
        permitted = not self.studio.busy
        source, target = self.source.currentData(), self.target.currentData()
        available = self.source.count() > 1 and permitted
        self.source.setEnabled(available)
        self.target.setEnabled(available)
        self.transform_note.setEnabled(available)
        self.submit_transform.setEnabled(bool(source and target and source != target and available))

    def generate_outfit(self):
        self.studio.submit_outfit(self.selected_id(), self.note.toPlainText().strip())

    def wear_outfit(self):
        self.studio.wear_outfit(self.selected_id())

    def generate_transform(self):
        self.studio.submit_transform(self.source.currentData(), self.target.currentData(), self.transform_note.toPlainText().strip())

    def switch_tab(self, index):
        if index == 0 and hasattr(self, "player"):
            self.player.pause()

    def pause(self):
        self.player.pause()
