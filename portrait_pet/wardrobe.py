from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

from .catalog import TRANSFORM_COUNT, TRANSFORM_FRAME_MS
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
        layout = page(self, "衣柜", "为每套服装导入照片。脸部、发型、神态与穿着均参考该套照片。")
        self.outfits = combo("当前服装")
        self.outfits.setMinimumWidth(170)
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
        self.transform_note = textarea("可选，例如使用淡蓝色缎带，布边细一些。脸部、发型和服装都会过渡到目标立绘。")
        self.transform_note.setAccessibleName("本次变装提示词")
        prompt_layout.addWidget(self.transform_note)
        self.submit_transform = GenerationButton(self.studio, "生成变装帧", self.generate_transform)
        prompt_layout.addLayout(horizontal(label(f"生成 {TRANSFORM_COUNT} 帧 · {TRANSFORM_FRAME_MS} 毫秒 / 帧", "small"),
                                           None, self.submit_transform))
        layout.addWidget(prompt)
        return panel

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
        with QSignalBlocker(self.outfits):
            self.outfits.clear()
            for outfit in project.outfits():
                self.outfits.addItem(outfit.name, outfit.id)
            self.outfits.setCurrentIndex(max(0, self.outfits.findData(selected)))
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

    def refresh_controls(self):
        project, busy = self.studio.project, self.studio.busy
        outfit = project.outfit(self.selected_id())
        active = self.studio.pet.project is project
        selected_sprite = self.studio.pet.sprite if active else project.desktop_outfit().sprite
        chosen = outfit and outfit.sprite and selected_sprite == outfit.sprite
        self.wear.setText("已穿在桌宠身上" if chosen and active else ("已设为桌宠服装" if chosen else "设为桌宠服装"))
        changing = active and self.studio.pet.outfit_change is not None
        self.wear.setEnabled(bool(outfit and outfit.sprite and not chosen) and not busy and not changing)
        self.add.setEnabled(not busy)
        self.rename.setEnabled(bool(outfit))
        self.portrait.refresh_controls()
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
        direction = "已生成" if direct else "逆向播放"
        self.transform_status.setText(f"{direction} · {len(paths)} 帧" if paths else "待生成")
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
        self.submit_transform.update_state(bool(source and target and source != target))

    def wear_outfit(self):
        self.studio.wear_outfit(self.selected_id())

    def generate_transform(self):
        self.studio.submit_transform(self.source.currentData(), self.target.currentData(), self.transform_note.toPlainText().strip())

    def switch_tab(self, index):
        if index == 0 and hasattr(self, "player"):
            self.player.pause()

    def pause(self):
        self.player.pause()
