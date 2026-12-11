from PIL import Image, ImageOps
from PySide6.QtGui import QIcon, QImage, QPixmap

from .catalog import ASSETS


def pet_tray_icon(project, stand_frame):
    custom = project.custom_icon.is_file()
    path = project.custom_icon if custom else stand_frame
    if path:
        try:
            with Image.open(path) as source:
                art = source.convert("RGBA")
            bounds = art.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
            if bounds:
                art = art.crop(bounds)
                if not custom:
                    head = art.crop((0, 0, art.width, max(1, round(art.height * .43))))
                    art = head.crop(head.getbbox())
                icon = QIcon()
                for size in (16, 20, 24, 32, 40, 48, 64):
                    tile = ImageOps.pad(art, (size, size), Image.Resampling.LANCZOS, color=(0, 0, 0, 0))
                    image = QImage(tile.tobytes(), size, size, 4 * size, QImage.Format_RGBA8888)
                    icon.addPixmap(QPixmap.fromImage(image))
                return icon
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return QIcon(str(ASSETS / "app.ico"))
