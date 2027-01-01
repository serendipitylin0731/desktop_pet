from functools import partial

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .catalog import ASSETS
from .console import outfit_cover
from .symbols import decorate
from .widgets import ElidedLabel, button, horizontal, label


class PetCard(QFrame):
    def __init__(self, open_pet):
        super().__init__()
        self.setObjectName("shelfCard")
        self.open_pet = open_pet

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.open_pet()
        else:
            super().mouseReleaseEvent(event)


class HomePage(QWidget):
    def __init__(self, studio):
        super().__init__()
        self.studio = studio
        self.columns = 0
        self.signature = None
        self.setObjectName("workflowPage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 18, 28, 18)
        layout.setSpacing(18)
        self.settings = decorate(button("生图设置", studio.provider_dialog), "settings", 16)
        layout.addLayout(horizontal(label("我的桌宠", "homeTitle"), None, studio.startup_box(), self.settings))
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.shelf = QWidget()
        self.shelf.setObjectName("workflowPage")
        self.content = QVBoxLayout(self.shelf)
        self.content.setContentsMargins(0, 0, 5, 4)
        self.content.setSpacing(13)
        self.scroll.setWidget(self.shelf)
        layout.addWidget(self.scroll, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        desired = 4 if self.width() >= 1470 else 3 if self.width() >= 1100 else 2
        if desired != self.columns:
            self.columns = desired
            self.refresh()

    def refresh(self):
        pet = self.studio.pet
        projects = self.studio.library.projects()
        active = pet.project
        values = []
        for project in projects:
            outfit = project.desktop_outfit()
            values.append((project.id, project.name, outfit, outfit_cover(project, outfit)))
        signature = (self.columns, values, active.id if active else None, pet.sprite, self.studio.busy)
        if signature == self.signature:
            return
        self.signature = signature
        while self.content.count():
            item = self.content.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.settings.setEnabled(not self.studio.busy)
        if active:
            self.content.addWidget(self.feature(active))
        rest = [p for p in projects if not active or p.id != active.id]
        if active and rest:
            self.content.addWidget(label("其他桌宠", "sectionTitle"))
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(13)
        columns = self.columns or 3
        for index in range(columns):
            grid.setColumnStretch(index, 1)
        for index, project in enumerate(rest):
            grid.addWidget(self.tile(project), index // columns, index % columns)
        index = len(rest)
        grid.addWidget(self.add_tile(), index // columns, index % columns, 1, 1 if projects else columns)
        self.content.addWidget(panel)
        self.content.addStretch()

    def artwork(self, path, side):
        thumb = QLabel()
        thumb.setAlignment(Qt.AlignCenter)
        thumb.setObjectName("shelfArt")
        thumb.setMinimumHeight(side)
        asset = QPixmap(str(path or ASSETS / "logo.png"))
        if not asset.isNull():
            target = side if path else round(side * 0.35)
            ratio = self.devicePixelRatioF()
            preview = asset.scaled(QSize(target, target) * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            preview.setDevicePixelRatio(ratio)
            thumb.setPixmap(preview)
        return thumb

    def name_row(self, project, active=False):
        rename = decorate(button("", partial(self.studio.rename_pet, project), "tool"), "edit", 16)
        rename.setAccessibleName(f"给{project.name}改名")
        rename.setToolTip("桌宠改名")
        name = ElidedLabel("activePetName" if active else "petCardName")
        name.setText(project.name)
        name.setMaximumWidth(name.fontMetrics().horizontalAdvance(project.name) + 16)
        row = horizontal(name, rename, None, spacing=4)
        row.setStretch(0, 1)
        return row

    def actions(self, project, active=False):
        if active:
            deploy = button("收起桌宠", self.studio.stop_pet)
        else:
            deploy = button("切换到桌面" if self.studio.pet.project else "部署到桌面",
                            partial(self.studio.activate_project, project))
        if not active and not project.desktop_outfit().sprite:
            deploy.hide()
        edit = button("打开控制台", partial(self.studio.enter_project, project), "primary")
        for control in (deploy, edit):
            control.setEnabled(not self.studio.busy)
        return horizontal(None, deploy, edit)

    def feature(self, project):
        frame = PetCard(partial(self.studio.enter_project, project))
        frame.setObjectName("pinnedPet")
        row = horizontal(spacing=20)
        row.setContentsMargins(16, 14, 20, 14)
        artwork = self.artwork(project.portrait(self.studio.pet.sprite), 116)
        artwork.setFixedWidth(148)
        row.addWidget(artwork)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(7)
        words.addLayout(horizontal(label("桌面运行中", "ready"), None))
        words.addLayout(self.name_row(project, True))
        outfit = ElidedLabel("muted")
        outfit.setText(project.outfit(self.studio.pet.outfit_id).name)
        words.addWidget(outfit)
        row.addLayout(words, 1)
        row.addLayout(self.actions(project, True))
        frame.setLayout(row)
        return frame

    def tile(self, project):
        frame = PetCard(partial(self.studio.enter_project, project))
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(15, 13, 15, 13)
        layout.setSpacing(8)
        outfit = project.desktop_outfit()
        cover = outfit_cover(project, outfit)
        path = project.portrait(cover) if cover else None
        layout.addWidget(self.artwork(path, 160))
        layout.addLayout(self.name_row(project))
        detail = ElidedLabel("small")
        detail.setText(outfit.name if outfit.sprite else ("待选用立绘" if cover else "待制作立绘"))
        layout.addWidget(detail)
        layout.addLayout(self.actions(project))
        return frame

    def add_tile(self):
        add = QPushButton()
        add.setObjectName("addPet")
        add.setAccessibleName("添加桌宠")
        body = QVBoxLayout(add)
        body.setAlignment(Qt.AlignCenter)
        body.setSpacing(8)
        for text, style in (("＋", "plus"), ("添加桌宠", "sectionTitle"), ("取个名字，再导入半身照或全身照", "muted")):
            line = label(text, style)
            line.setAttribute(Qt.WA_TransparentForMouseEvents)
            body.addWidget(line, alignment=Qt.AlignCenter)
        add.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        add.setToolTip("先为桌宠命名，再导入照片。")
        add.clicked.connect(self.studio.new_project)
        add.setEnabled(not self.studio.busy)
        return add
