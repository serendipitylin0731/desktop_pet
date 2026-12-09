import random
from functools import partial

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .catalog import (ACTION_INTERVAL, ASSETS, BASE_SIZE, FRAME_MS, MOTIONS,
                      OPACITY_OPTIONS, SCALE_OPTIONS, SWITCH_INTERVAL)


class DesktopPet(QWidget):
    def __init__(self, library, open_studio):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.library = library
        self.open_studio = open_studio
        self.exit_app = QApplication.quit
        self.paths = {}
        self.project = None
        self.state = "stand"
        self.mode = "idle"
        self.current = "idle_stand"
        self.frame = 0
        self.scale = 100
        self.opacity = 100
        self.through = False
        self.pending = False
        self.drag_origin = None
        self.moved = False
        self.pixmaps = {}
        self.default_icon = QIcon(str(ASSETS / "app.ico"))
        self.setWindowIcon(self.default_icon)
        self.tray = QSystemTrayIcon(self.default_icon, self)
        self.tray_menu = QMenu()
        self.tray_menu.aboutToShow.connect(lambda: self.populate_menu(self.tray_menu))
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.setToolTip("映宠工坊")
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_MS)
        self.frame_timer.timeout.connect(self.advance)
        self.action_timer = QTimer(self, singleShot=True)
        self.action_timer.timeout.connect(self.random_action)
        self.switch_timer = QTimer(self, singleShot=True)
        self.switch_timer.timeout.connect(self.auto_switch)

    def start(self, project):
        if not project.approved:
            return False
        self.project = project
        self.paths = {motion.key: project.motion_paths(motion.key) for motion in MOTIONS}
        if not self.paths["idle_stand"]:
            self.paths["idle_stand"] = [project.portrait(project.approved)]
        self.state, self.mode, self.current, self.frame = "stand", "idle", "idle_stand", 0
        self.pending = False
        self.pixmaps.clear()
        self.action_timer.stop()
        self.switch_timer.stop()
        settings = self.library.settings.get("pet_defaults", {})
        self.set_scale(settings.get("scale", 100))
        self.set_opacity(settings.get("opacity", 100))
        self.set_through(bool(settings.get("through", False)))
        self.refresh_icon()
        self.tray.show()
        self.tray.setToolTip(f"映宠 · {project.name}")
        available = QApplication.primaryScreen().availableGeometry()
        fallback = QPoint(available.right() - self.width() - 32, available.bottom() - self.height() - 26)
        x, y = settings.get("x"), settings.get("y")
        saved = QPoint(x, y) if isinstance(x, int) and isinstance(y, int) else fallback
        visible = any(screen.availableGeometry().contains(saved + QPoint(self.width() // 2, self.height() // 2))
                      for screen in QApplication.screens())
        self.move(saved if visible else fallback)
        self.show()
        self.frame_timer.start()
        self.rearm_action()
        self.rearm_switch()
        return True

    def refresh_icon(self):
        if self.project is None:
            return
        path = self.project.custom_icon
        if not path.is_file():
            path = self.paths["idle_stand"][0]
        icon = QIcon(str(path))
        self.tray.setIcon(icon if not icon.isNull() else self.default_icon)

    def stop(self):
        self.hide()
        self.tray.hide()
        self.project = None
        self.frame_timer.stop()
        self.action_timer.stop()
        self.switch_timer.stop()
        self.pixmaps.clear()

    def paintEvent(self, event):
        frames = self.paths.get(self.current, [])
        if not frames:
            return
        frame = frames[self.frame % len(frames)]
        if frame not in self.pixmaps:
            source = QPixmap(str(frame))
            dpi = self.devicePixelRatioF()
            side = round(self.width() * dpi)
            sprite = source.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            sprite.setDevicePixelRatio(dpi)
            self.pixmaps[frame] = sprite
            if len(self.pixmaps) > 72:
                self.pixmaps.pop(next(iter(self.pixmaps)))
        with QPainter(self) as painter:
            painter.drawPixmap(0, 0, self.pixmaps[frame])

    def event(self, event):
        if event.type() == event.Type.DevicePixelRatioChange:
            self.pixmaps.clear()
        return super().event(event)

    def advance(self):
        self.frame += 1
        if self.frame >= len(self.paths[self.current]):
            if self.mode == "transition":
                self.state = "sit" if self.current == "stand2sit" else "stand"
                self.finish_switch()
            elif self.mode == "action":
                self.set_sequence(f"idle_{self.state}", "idle")
                self.rearm_action()
                if self.pending:
                    self.switch_posture()
            else:
                self.frame = 0
        self.update()

    def actions(self):
        group = "站立动作" if self.state == "stand" else "坐姿动作"
        return [motion for motion in MOTIONS if motion.group == group and self.paths[motion.key]]

    def rearm_action(self):
        if self.actions():
            self.action_timer.start(random.randint(*ACTION_INTERVAL) * 1000)

    def rearm_switch(self):
        if self.paths["idle_sit"]:
            self.switch_timer.start(random.randint(*SWITCH_INTERVAL) * 1000)

    def random_action(self):
        options = self.actions()
        if options and self.mode == "idle":
            self.play_action(random.choice(options).key)

    def play_action(self, key):
        if self.mode != "idle" or not any(action.key == key for action in self.actions()):
            return
        self.action_timer.stop()
        self.set_sequence(key, "action")

    def set_sequence(self, key, mode):
        self.current, self.mode, self.frame = key, mode, 0
        self.frame_timer.start()
        self.update()

    def auto_switch(self):
        if self.mode == "idle":
            self.switch_posture()
        else:
            self.pending = True

    def switch_posture(self):
        if self.mode != "idle" or not self.paths["idle_sit"]:
            return
        self.pending = False
        self.switch_timer.stop()
        self.action_timer.stop()
        transition = "stand2sit" if self.state == "stand" else "sit2stand"
        if self.paths[transition]:
            self.set_sequence(transition, "transition")
        else:
            self.state = "sit" if self.state == "stand" else "stand"
            self.finish_switch()

    def finish_switch(self):
        self.set_sequence(f"idle_{self.state}", "idle")
        self.rearm_action()
        self.rearm_switch()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_origin = event.globalPosition().toPoint() - self.pos()
            self.moved = False

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None and event.buttons() & Qt.LeftButton:
            position = event.globalPosition().toPoint() - self.drag_origin
            if self.moved or (position - self.pos()).manhattanLength() > 4:
                self.moved = True
                self.move(position)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.drag_origin is not None and not self.moved:
                self.random_action()
            self.drag_origin = None
            self.moved = False

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        self.populate_menu(menu)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def populate_menu(self, menu):
        menu.clear()
        action_menu = menu.addMenu("动作")
        for motion in self.actions():
            action_menu.addAction(motion.label, partial(self.play_action, motion.key))
        action_menu.setEnabled(bool(action_menu.actions()))
        switch = menu.addAction("坐下" if self.state == "stand" else "站起来", self.switch_posture)
        switch.setEnabled(bool(self.paths.get("idle_sit")))
        for title, values, current, setter in (("大小", SCALE_OPTIONS, self.scale, self.set_scale),
                                                 ("透明度", OPACITY_OPTIONS, self.opacity, self.set_opacity)):
            submenu = menu.addMenu(title)
            for value in values:
                action = submenu.addAction(f"{value}%", partial(setter, value))
                action.setCheckable(True)
                action.setChecked(value == current)
        through = menu.addAction("窗口穿透")
        through.setCheckable(True)
        through.setChecked(self.through)
        through.triggered.connect(self.set_through)
        menu.addAction("设为默认启动项", self.save_defaults)
        if self.library.settings.get("pet_defaults"):
            menu.addAction("清除默认启动项", lambda: self.library.set("pet_defaults", {}))
        menu.addSeparator()
        menu.addAction("打开工作台", self.open_studio)
        menu.addAction("退出", self.exit_app)

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self.through:
                self.set_through(False)
            else:
                self.open_studio()

    def set_scale(self, value):
        self.scale = value if value in SCALE_OPTIONS else 100
        size = BASE_SIZE * self.scale // 100
        self.resize(size, size)
        self.pixmaps.clear()
        self.update()

    def set_opacity(self, value):
        self.opacity = value if value in OPACITY_OPTIONS else 100
        self.setWindowOpacity(self.opacity / 100)

    def set_through(self, checked):
        visible, position = self.isVisible(), self.pos()
        self.through = checked
        self.setWindowFlag(Qt.WindowTransparentForInput, checked)
        self.move(position)
        self.setWindowOpacity(self.opacity / 100)
        if visible:
            self.show()

    def save_defaults(self):
        self.library.set("pet_defaults", {"x": self.x(), "y": self.y(), "scale": self.scale,
                                          "opacity": self.opacity, "through": self.through})
