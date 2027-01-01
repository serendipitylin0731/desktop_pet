"""Line icons for the workbench. Draw at double density for scaled Windows displays."""
from functools import lru_cache

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication


_PATHS = {
    "wardrobe": "M8 4 3 6 1.7 11l4 1.5L7 10v10h10V10l1.3 2.5 4-1.5L21 6l-5-2a4.2 4.2 0 0 1-8 0Z",
    "motion": "M3 9h18v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9Zm0 0-.6-3 18-3 .6 3L3 9Zm4-3.6L9.6 8m3-3.6L15.3 7M10.5 12.3l4 2.3-4 2.2Z",
    "desktop": "M5 4h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM12 17v3m-4 0h8",
    "back": "M20 12H4m6-6-6 6 6 6",
    "settings": "M3 7h3m6 0h9M3 17h9m6 0h3M6 7a3 3 0 1 0 6 0 3 3 0 1 0-6 0Zm6 10a3 3 0 1 0 6 0 3 3 0 1 0-6 0Z",
    "zoom": "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM16 16l5 5M10.5 7.5v6m-3-3h6",
    "edit": "m15 5 4 4M4 20l1-5L16.5 3.5a2 2 0 0 1 3 0l1 1a2 2 0 0 1 0 3L9 19Z",
    "play": "M6 4.5a1 1 0 0 1 1.6-.8l12 7.5a1 1 0 0 1 0 1.6l-12 7.5a1 1 0 0 1-1.6-.8Z",
    "next": "M18 5v14M6 5l10 7-10 7Z",
    "previous": "M6 5v14m12-14L8 12l10 7Z",
    "search": "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM16 16l5 5",
    "add": "M12 4v16M4 12h16",
    "photo": "M6 4h12a3 3 0 0 1 3 3v10a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3V7a3 3 0 0 1 3-3Zm-3 13 5-5 4 4 4-4 5 5M16.5 8.5a1.5 1.5 0 1 1-3 0 1.5 1.5 0 1 1 3 0Z",
    "sun": "M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 0 1 9 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5",
    "moon": "M20.5 14a8.6 8.6 0 0 1-10.6-11A9 9 0 1 0 20.5 14Z",
}


@lru_cache(maxsize=96)
def _symbol(name, side, dark, light_ink):
    icon = QIcon()
    colors = ("#e5d4c4", "#ffbf9d") if dark else ("#654e40", "#9b4227")
    if light_ink:
        colors = ("#fff9f2", "#fff9f2")
    for state, color in zip((QIcon.Off, QIcon.On), colors):
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
               f'<path d="{_PATHS[name]}" fill="none" stroke="{color}" stroke-width="1.8" '
               'stroke-linecap="round" stroke-linejoin="round"/></svg>')
        image = QPixmap(side * 2, side * 2)
        image.fill(Qt.transparent)
        with QPainter(image) as painter:
            QSvgRenderer(svg.encode()).render(painter)
        image.setDevicePixelRatio(2)
        icon.addPixmap(image, QIcon.Normal, state)
    return icon


def symbol(name, side=18, *, light_ink=False):
    return _symbol(name, side, bool(QApplication.instance().property("darkTheme")), light_ink)


def decorate(widget, name, side=18):
    widget.setProperty("symbol", name)
    widget.setIconSize(QSize(side, side))
    widget.setIcon(symbol(name, side, light_ink=widget.objectName() == "primary"))
    return widget
