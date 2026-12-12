from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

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
        self.pair_hint = label("", "small", wrap=True)
        body.addLayout(horizontal(label("从", "section"), self.source, label("换到", "section"), self.target,
                                  None, self.pair_hint))
        self.player = FramePlayer("选择两套不同的服装，点击「生成变装帧」预览。",
                                  zoom_title="变装帧预览", interval=TRANSFORM_FRAME_MS)
        body.addWidget(self.player, 1)
        layout.addWidget(render, 1)
        prompt, prompt_layout = card("变装效果")
        self.transform_note = textarea("可选，输入颜色（金色、银白、玫瑰粉、薄荷青、紫色或 #RRGGBB）与强度（轻柔、明亮、无特效），例如「银白 轻柔」。")
        self.transform_note.setAccessibleName("本次变装提示词")
        prompt_layout.addWidget(self.transform_note)
        self.submit_transform = GenerationButton(self.studio, "生成变装帧", self.generate_transform)
        self.next_pair = button("下一组", self.open_next_pair)
        self.next_motion = button("前往动作", self.continue_to_motions)
        self.transform_timing = label("", "small")
        prompt_layout.addLayout(horizontal(self.transform_timing,
                                           None, self.submit_transform, self.next_pair, self.next_motion))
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
        with QSignalBlocker(self.outfits), QSignalBlocker(self.studio.motion_page.outfits):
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
        self.wear.setEnabled(bool(outfit and outfit.sprite and not chosen) and not busy and not changing)
        self.add.setEnabled(not busy)
        self.rename.setEnabled(bool(outfit))
        choosing = self.studio.job_button not in (self.portrait.submit, self.submit_transform)
        self.outfits.setEnabled(choosing)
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
        direct = project.transform_paths(source, target)
        paths = direct or project.transform_paths(target, source)[::-1]
        frame_count = len(paths) or TRANSFORM_COUNT
        interval = transform_interval(frame_count)
        self.player.timer.setInterval(interval)
        self.player.set_frames(paths, hold_last=True)
        origin = "本地合成" if frame_count == TRANSFORM_COUNT else "旧版"
        self.transform_timing.setText(f"{origin} · {frame_count} 帧 · {interval} 毫秒 / 帧 · 双向可用")
        selected = project.outfit(self.selected_id()).sprite
        if paths and selected in (source, target):
            self.missing_pairs = [item for item in self.missing_pairs if item not in (source, target)]
        count = len(self.missing_pairs)
        self.tabs.setTabText(1, f"变装帧（{count} 组待生成）" if count else "变装帧")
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
        valid = bool(source and target and source != target)
        self.submit_transform.update_state(valid, "重新生成变装帧" if self.player.frames else None)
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
        if index == 0 and hasattr(self, "player"):
            self.player.pause()
        elif index == 1:
            self.update_transform_controls()

    def pause(self):
        self.player.pause()
