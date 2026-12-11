from functools import partial

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from .catalog import ASSETS
from .widgets import button, horizontal, label


MOTION_REPORT = ASSETS.parent / "reports" / "motion-audit.html"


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
        layout.setContentsMargins(34, 25, 34, 24)
        layout.setSpacing(18)
        self.settings = button("生图设置", studio.provider_dialog)
        self.report = button("动作实测报告", self.open_report)
        layout.addLayout(horizontal(label("我的桌宠", "homeTitle"), None, self.report, self.settings))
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

    def open_report(self):
        if not MOTION_REPORT.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(MOTION_REPORT))):
            self.studio.status(f"无法打开动作实测报告，请检查文件：{MOTION_REPORT}", error=True)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        desired = 4 if self.width() >= 1470 else 3 if self.width() >= 1100 else 2
        if desired != self.columns:
            self.columns = desired
            self.refresh()

    def refresh(self):
        self.report.setVisible(MOTION_REPORT.is_file())
        pet = self.studio.pet
        projects = self.studio.library.projects()
        active = pet.project
        values = [(p.id, p.name, p.approved, p.desktop_outfit().sprite) for p in projects]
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
        heading = "其他桌宠" if active else "桌宠列表"
        self.content.addWidget(label(heading, "sectionTitle"))
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(13)
        columns = self.columns or 3
        for index in range(columns):
            grid.setColumnStretch(index, 1)
        rest = [p for p in projects if not active or p.id != active.id]
        for index, project in enumerate(rest):
            grid.addWidget(self.tile(project), index // columns, index % columns)
        index = len(rest)
        grid.addWidget(self.add_tile(), index // columns, index % columns)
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

    def feature(self, project):
        frame = QFrame()
        frame.setObjectName("pinnedPet")
        row = horizontal(spacing=20)
        row.setContentsMargins(16, 14, 20, 14)
        artwork = self.artwork(project.portrait(self.studio.pet.sprite), 116)
        artwork.setFixedWidth(148)
        row.addWidget(artwork)
        words = QVBoxLayout()
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(7)
        words.addLayout(horizontal(label("正在桌面", "ready"), None))
        words.addWidget(label(project.name, "activePetName", wrap=True))
        words.addWidget(label(project.desktop_outfit().name, "muted"))
        row.addLayout(words, 1)
        actions = QVBoxLayout()
        actions.addWidget(button("打开控制台", partial(self.studio.enter_project, project), "primary"))
        actions.addWidget(button("收起桌宠", self.studio.stop_pet))
        for i in range(actions.count()):
            actions.itemAt(i).widget().setEnabled(not self.studio.busy)
        row.addLayout(actions)
        frame.setLayout(row)
        return frame

    def tile(self, project):
        frame = PetCard(partial(self.studio.enter_project, project))
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(15, 13, 15, 13)
        layout.setSpacing(8)
        outfit = project.desktop_outfit()
        path = project.portrait(outfit.sprite) if outfit.sprite else None
        layout.addWidget(self.artwork(path, 160))
        title = label(project.name, "petCardName", wrap=True)
        title.setMaximumHeight(52)
        layout.addWidget(title)
        layout.addWidget(label("可部署到桌面" if path else "待制作立绘", "small"))
        open_button = button("打开控制台", partial(self.studio.enter_project, project), "quiet")
        launch = button("切换到桌面" if self.studio.pet.project else "部署到桌面",
                        partial(self.studio.activate_project, project), "primary")
        launch.setEnabled(bool(path) and not self.studio.busy)
        open_button.setEnabled(not self.studio.busy)
        layout.addLayout(horizontal(open_button, None, launch))
        return frame

    def add_tile(self):
        add = QPushButton("＋\n添加桌宠")
        add.setObjectName("addPet")
        add.setAccessibleName("添加桌宠")
        add.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        add.setToolTip("先为桌宠命名，再导入照片。")
        add.clicked.connect(self.studio.new_project)
        add.setEnabled(not self.studio.busy)
        return add
