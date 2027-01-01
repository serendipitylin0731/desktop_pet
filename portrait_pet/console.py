from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .catalog import ASSETS
from .widgets import GenerationSpinner, label, selection_overlay


@dataclass
class ConsolePortrait:
    outfit_id: str
    photo: QImage
    overlay: QImage
    versions: list[str]
    approved: str | None
    selected: str | None
    preview: QImage
    note: str


def outfit_cover(project, outfit):
    """Prefer the applied version. A first draft is only a thumbnail, never deployable."""
    return outfit.sprite or next(iter(project.outfit_versions(outfit.id)), None)


def load_console_portrait(project, outfit_id=None, *, include_photo=True):
    outfit_id = outfit_id or project.desktop_outfit().id
    source, selection = project.photo_paths(outfit_id)
    versions = project.outfit_versions(outfit_id)
    approved = project.outfit(outfit_id).sprite
    selected = project.data.get("portrait_previews", {}).get(outfit_id)
    if selected not in versions:
        latest = next(iter(versions), None)
        # Earlier releases recorded the source of a refinement, but not its preview selection.
        refined = latest and approved and latest != approved and project.portrait_info(latest).get("base") == approved
        selected = latest if refined else approved or latest
    photo = QImage(str(source)) if include_photo and source.is_file() else QImage()
    return ConsolePortrait(
        outfit_id, photo, selection_overlay(selection, photo.size()) if include_photo else QImage(),
        versions, approved, selected,
        QImage(str(project.portrait(selected))) if selected else QImage(),
        project.portrait_info(selected).get("note", "") if selected else "",
    )


class ConsoleLoadingPage(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("workflowPage")
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignCenter)
        layout.setSpacing(16)
        self.spinner = GenerationSpinner(size=78, description="正在打开控制台")
        emblem = QLabel(self.spinner)
        emblem.setAlignment(Qt.AlignCenter)
        emblem.setGeometry(self.spinner.rect())
        mark = QPixmap(str(ASSETS / "logo.png"))
        ratio = self.devicePixelRatioF()
        mark = mark.scaled(round(44 * ratio), round(44 * ratio), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        mark.setDevicePixelRatio(ratio)
        emblem.setPixmap(mark)
        layout.addWidget(self.spinner, alignment=Qt.AlignHCenter)
        self.spinner.show()
        self.title = label("", "consoleName", wrap=True)
        self.title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title)
        layout.addWidget(label("正在打开控制台…", "muted"), alignment=Qt.AlignHCenter)
