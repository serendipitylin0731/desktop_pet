"""Shared list, preview selection and generation controls for the studio."""
from PySide6.QtCore import QEvent, QSignalBlocker, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (QFrame, QHeaderView, QLineEdit, QPushButton, QSizePolicy, QTreeWidget,
                               QVBoxLayout)

from .symbols import symbol
from .theme import surface_color
from .widgets import button, combo, horizontal, label, textarea


class CatalogTree(QTreeWidget):
    """Only commit deliberate selection changes, never focus/hover from a desktop switch."""
    chosen = Signal(object)

    def __init__(self):
        super().__init__()
        self.setAutoScroll(False)
        self.setDragEnabled(False)
        self.setIndentation(9)
        self.setColumnCount(2)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setMinimumHeight(140)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTreeWidget.ScrollPerPixel)
        header = self.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 68)
        self.itemClicked.connect(self.commit_click)

    def commit_click(self, item, column):
        if column == 0 and item is self.currentItem() and item.data(0, Qt.UserRole):
            self.chosen.emit(item)

    def setCurrentItem(self, item, *args):
        super().setCurrentItem(item, *args)
        if item:
            self.commit_click(item, 0)

    def keyPressEvent(self, event):
        before = self.currentItem()
        super().keyPressEvent(event)
        if self.currentItem() is not before and self.currentItem():
            self.commit_click(self.currentItem(), 0)

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.NoButton:
            event.ignore()
            return
        super().mouseMoveEvent(event)

    def drawBranches(self, painter, rect, index):
        # Windows draws a selection bar for every indentation level.
        if self.model().hasChildren(index):
            super().drawBranches(painter, rect, index)

    def resizeEvent(self, event):
        current = self.currentItem()
        shrinking = event.size().height() < event.oldSize().height()
        visible = (shrinking and current and not current.isHidden()
                   and self.visualItemRect(current).intersects(self.viewport().rect()))
        super().resizeEvent(event)
        if visible:
            self.scrollToItem(current)


class DesktopSwitch(QPushButton):
    """A labeled switch or an availability message in the same table cell."""
    def __init__(self, name):
        super().__init__()
        self.setObjectName("playback")
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.available = False
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def show_state(self, available, editable, hint, unavailable="未生成"):
        self.available = bool(available)
        self.setEnabled(self.available and editable)
        self.setText(("开启" if self.isChecked() else "关闭") if available else unavailable)
        self.setToolTip(hint)
        self.setAccessibleDescription(f"{self.text()}。{hint}")

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            box = QRectF(self.rect())
            ink = surface_color("#706255", "#d1bdaf")
            if self.hasFocus() and self.isEnabled():
                painter.setPen(QPen(surface_color("#ad5a3c", "#ecaa82"), 1))
                painter.drawRoundedRect(box.adjusted(1, 2, -1, -2), 6, 6)
            if not self.available:
                painter.setPen(ink)
                painter.drawText(box, Qt.AlignCenter, self.text())
                return
            on = self.isChecked()
            center = box.center()
            track = QRectF(center.x() - 29, center.y() - 8, 27, 16)
            fill = surface_color("#49816c", "#74b99d") if on else surface_color("#a69b90", "#786e66")
            if self.underMouse() and self.isEnabled():
                fill = fill.darker(115)
            if not self.isEnabled():
                painter.setOpacity(.68)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(track, 8, 8)
            painter.setBrush(QColor("#ffffff"))
            painter.drawEllipse(track.adjusted(13, 2, -2, -2) if on else track.adjusted(2, 2, -13, -2))
            painter.setPen(surface_color("#30644f", "#a7d9be") if on else ink)
            painter.drawText(box.adjusted(32, 0, 0, 0), Qt.AlignCenter, self.text())


class Collection(QFrame):
    """One list pattern for wardrobe and actions, with local search and a desktop column."""
    def __init__(self, name):
        super().__init__()
        self.setObjectName("card")
        self.setMinimumWidth(262)
        self.setMaximumWidth(332)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(12, 12, 12, 12)
        self.body.setSpacing(9)
        self.search = QLineEdit()
        self.search.setObjectName("catalogSearch")
        self.search.setPlaceholderText(f"搜索{name}")
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setToolTip(f"搜索{name}  Ctrl+F  ·  查看首项  Enter  ·  清除搜索  Esc")
        self.search.setClearButtonEnabled(True)
        self.lens = self.search.addAction(symbol("search", 16), QLineEdit.LeadingPosition)
        self.lens.triggered.connect(self.search.setFocus)
        self.search.textChanged.connect(self.filter_rows)
        self.search.returnPressed.connect(self.open_result)
        self.search.installEventFilter(self)
        self.shortcut = QShortcut(QKeySequence.Find, self, activated=self.focus_search)
        self.body.addWidget(self.search)
        self.tree = CatalogTree()
        self.tree.installEventFilter(self)
        self.tree.setAccessibleName(name + "列表")
        self.tree.setHeaderLabels([name, "桌面"])
        self.tree.headerItem().setTextAlignment(1, Qt.AlignCenter)
        self.body.addWidget(self.tree, 1)
        self.empty = label(f"找不到匹配的{name}", "small")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.hide()
        self.body.addWidget(self.empty, 1)

    def focus_search(self):
        self.search.setFocus()
        self.search.selectAll()

    def open_result(self):
        if not self.tree.isEnabled():
            return
        for index in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(index)
            if row.isHidden():
                continue
            if row.childCount():
                row.setExpanded(True)
                row = next(row.child(i) for i in range(row.childCount()) if not row.child(i).isHidden())
            self.tree.setCurrentItem(row)
            self.tree.scrollToItem(row)
            self.tree.setFocus()
            break

    def eventFilter(self, target, event):
        if (event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape
                and (self.search.text() or target is self.search)):
            self.search.clear()
            self.tree.setFocus()
            return True
        return super().eventFilter(target, event)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and hasattr(self, "lens"):
            self.lens.setIcon(symbol("search", 16))

    def filter_rows(self):
        query = self.search.text().strip().casefold()
        words = query.replace("站姿", "站立").split()
        tree = self.tree
        matches = 0
        for i in range(tree.topLevelItemCount()):
            row = tree.topLevelItem(i)
            children = row.childCount()
            contained = 0
            group = row.text(0).removesuffix("动作")
            for j in range(children):
                item = row.child(j)
                keys = item.data(0, Qt.UserRole + 2) or ""
                terms = f"{row.text(0)} {group}{item.text(0)} {keys}".casefold()
                show = all(word in terms for word in words)
                item.setHidden(not show)
                contained += show
            show = bool(contained) if children else query in row.text(0).casefold()
            if query and contained:
                row.setExpanded(True)
            row.setHidden(not show)
            matches += show
        self.empty.setVisible(not matches)
        tree.setVisible(bool(matches))
        if not query and tree.currentItem():
            tree.scrollToItem(tree.currentItem())


class PromptBox(QFrame):
    """Common editable instruction field with a consistent limit and command row."""
    def __init__(self, title, hint, placeholder, name):
        super().__init__()
        self.setObjectName("card")
        body = QVBoxLayout(self)
        body.setContentsMargins(14, 10, 14, 11)
        body.setSpacing(7)
        self.count = label("0 / 300", "small")
        self.hint = hint
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        caption = horizontal(label(title, "cardTitle"), hint, self.count, spacing=10)
        caption.setStretch(1, 1)
        body.addLayout(caption)
        self.note = textarea(placeholder)
        self.note.setFixedHeight(60)
        self.note.setAccessibleName(name)
        self.note.textChanged.connect(self.update_count)
        body.addWidget(self.note)
        self.controls = horizontal()
        body.addLayout(self.controls)

    def update_count(self):
        size = len(self.note.toPlainText().strip())
        self.count.setText(f"{size} / 300" if size <= 300 else f"超出 {size - 300} 字")
        style = "message" if size > 300 else "small"
        if self.count.objectName() != style:
            self.count.setObjectName(style)
            self.count.style().polish(self.count)


class Versions(QFrame):
    """Changing a version previews it. Only the explicit confirmation publishes it."""
    def __init__(self, kind, on_preview, on_apply):
        super().__init__()
        layout = horizontal(spacing=6)
        layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(layout)
        self.menu = combo(f"{kind}版本")
        self.menu.setMinimumWidth(122)
        self.menu.setMaximumWidth(150)
        self.menu.setMinimumContentsLength(7)
        self.menu.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.menu.setToolTip(f"切换版本只影响预览。点「选用此{kind}」后生效。")
        self.menu.currentIndexChanged.connect(on_preview)
        self.apply = button(f"选用此{kind}", on_apply, "confirmVersion")
        self.apply.setToolTip(f"将此版本设为这套服装的{kind}")
        layout.addWidget(self.menu, 1)
        layout.addWidget(self.apply)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        self.active = None

    def populate(self, versions, active, selected):
        self.active = active
        with QSignalBlocker(self.menu):
            self.menu.clear()
            for number, version in zip(range(len(versions), 0, -1), versions):
                caption = f"版本 {number:02}"
                self.menu.addItem(caption, version)
                if active == version:
                    self.menu.setItemData(self.menu.count() - 1, "已选用", Qt.ToolTipRole)
                    if len(versions) > 1:
                        self.menu.setItemText(self.menu.count() - 1, caption + "  ✓")
            self.menu.setCurrentIndex(self.menu.findData(selected))
            self.menu.setPlaceholderText("选择版本")
        self.setVisible(bool(versions) and (len(versions) > 1 or not active))
        self.menu.setVisible(len(versions) > 1 or not selected)

    def refresh(self, busy):
        other = bool(self.menu.currentData() and self.menu.currentData() != self.active)
        self.menu.setEnabled(not busy and (self.menu.count() > 1 or not self.menu.currentData()))
        self.apply.setVisible(other)
        self.apply.setEnabled(other and not busy)
