import random
from functools import partial

from PySide6.QtCore import QPoint, QSize, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget, QWidgetAction

from . import APP_NAME
from .catalog import (ASSETS, BASE_SIZE, FRAME_MS, IDLE_BLINK_FRAMES, MOTIONS, MOTION_BY_KEY,
                      OPACITY_RANGE, SCALE_RANGE, percent_value, transform_interval)
from .player import FrameDecoder
from .store import ORIGINAL_OUTFIT
from .tray import pet_tray_icon
from .widgets import PercentSlider


class DesktopPet(QWidget):
    changed = Signal()
    appearance_changed = Signal()
    save_failed = Signal(str)

    def __init__(self, library, open_studio):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.library = library
        self.open_studio = open_studio
        self.exit_app = QApplication.quit
        self.paths = {}
        self.playing_frames = []
        self.project = None
        self.sprite = None
        self.outfit_id = ORIGINAL_OUTFIT
        self.outfit_change = None
        self.state = "stand"
        self.mode = "idle"
        self.current = "idle_stand"
        self.frame = 0
        self.scale = 100
        self.opacity = 100
        self.through = False
        self._pending_defaults = None
        self._save_timer = QTimer(self, interval=250, singleShot=True)
        self._save_timer.timeout.connect(self.flush_defaults)
        QApplication.instance().aboutToQuit.connect(self.flush_defaults)
        self.appearance_changed.connect(self.remember_appearance)
        self.pending = False
        self.action_due = False
        self.drag_origin = None
        self.system_drag = False
        self.moved = False
        self.pixmaps = {}
        self.frame_job = None
        self.last_sprite = QPixmap()
        self.default_icon = QIcon(str(ASSETS / "app.ico"))
        self.setWindowIcon(self.default_icon)
        self.tray = QSystemTrayIcon(self.default_icon, self)
        self.tray_menu = QMenu()
        self.tray_menu.aboutToShow.connect(lambda: self.populate_menu(self.tray_menu))
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.setToolTip(APP_NAME)
        self.frame_timer = QTimer(self)
        self.frame_timer.setInterval(FRAME_MS)
        self.frame_timer.setTimerType(Qt.PreciseTimer)
        self.frame_timer.timeout.connect(self.advance)
        self.action_timer = QTimer(self, singleShot=True)
        self.action_timer.timeout.connect(self.auto_action)
        self.switch_timer = QTimer(self, singleShot=True)
        self.switch_timer.timeout.connect(self.auto_switch)
        self.outfit_timer = QTimer(self, singleShot=True)
        self.outfit_timer.timeout.connect(self.random_outfit)
        self.timers = {"action": self.action_timer, "posture": self.switch_timer, "outfit": self.outfit_timer}
        for timer in self.timers.values():
            timer.setTimerType(Qt.PreciseTimer)
        self.resize(BASE_SIZE, BASE_SIZE)

    def start(self, project):
        outfit = project.desktop_outfit()
        if not outfit.sprite:
            return False
        if self.project is None:
            # Restore the complete snapshot before enabling live saves. A
            # partial restore must never overwrite the remaining settings.
            settings = self.defaults()
            self.set_scale(settings.get("scale", 100))
            self.set_opacity(settings.get("opacity", 100))
            self.set_through(settings.get("through") is True)
            available = QApplication.primaryScreen().availableGeometry()
            fallback = QPoint(available.right() - self.width() - 32, available.bottom() - self.height() - 26)
            x, y = settings.get("x"), settings.get("y")
            valid = all(type(n) is int and abs(n) < 2**30 for n in (x, y))
            saved = QPoint(x, y) if valid else fallback
            visible = any(screen.availableGeometry().contains(saved + QPoint(self.width() // 2, self.height() // 2))
                          for screen in QApplication.screens())
            self.move(saved if visible else fallback)
        self.project = project
        for timer in self.timers.values():
            timer.stop()
        self.pending = self.action_due = False
        self.use_outfit(outfit)
        self.tray.show()
        self.tray.setToolTip(f"{APP_NAME} · {project.name}")
        self.show()
        self.changed.emit()
        return True

    def use_outfit(self, outfit):
        # The change already ended on the target portrait. Keep it visible
        # while the new outfit's idle drawings load.
        if self.mode != "outfit" or self.outfit_change is not outfit:
            self.last_sprite = QPixmap()
        self.outfit_id = outfit.id
        self.sprite = outfit.sprite
        self.load_motion_paths()
        self.state = "stand"
        self.outfit_change = None
        self.pixmaps.clear()
        self.refresh_icon()
        self.resume_idle()

    def switch_outfit(self, outfit_id):
        if self.project is None or self.outfit_change is not None:
            return False
        outfit = self.project.outfit(outfit_id)
        if not outfit or not outfit.sprite or outfit.sprite == self.sprite:
            return False
        self.outfit_timer.stop()
        self.outfit_change = outfit
        if self.mode == "idle":
            if self.frame in IDLE_BLINK_FRAMES and self.frame_timer.isActive():
                # Finish only the current blink, never wait for a breath cycle.
                self.action_timer.stop()
                self.switch_timer.stop()
            else:
                self.start_outfit_change()
        return True

    def start_outfit_change(self):
        if self.state == "sit" and self.paths["sit2stand"]:
            self.switch_posture()
            return
        outfit = self.outfit_change
        frames = self.project.transform_paths(self.sprite, outfit.sprite, allow_reverse=True)
        if not frames:
            self.finish_outfit_change()
            return
        self.paths["outfit_change"] = frames
        self.set_sequence("outfit_change", "outfit")

    def finish_outfit_change(self):
        outfit = self.outfit_change
        try:
            self.project.set_desktop_outfit(outfit.id)
        except (OSError, ValueError):
            self.use_outfit(self.project.desktop_outfit())
        else:
            self.use_outfit(outfit)
        self.changed.emit()

    def refresh_icon(self):
        if self.project is None:
            return
        self.tray.setIcon(pet_tray_icon(self.project, self.paths["idle_stand"][0]))

    def stop(self):
        self.flush_defaults()
        self.hide()
        self.tray.hide()
        self.project = None
        self.sprite = None
        self.outfit_change = None
        self.frame_timer.stop()
        self.stop_decoder()
        self.playing_frames = []
        self.paths.clear()
        self.pending = self.action_due = False
        for timer in self.timers.values():
            timer.stop()
        self.pixmaps.clear()
        self.last_sprite = QPixmap()
        self.changed.emit()

    def stop_decoder(self):
        if self.frame_job:
            self.frame_job.cancelled.set()
            self.frame_job = None

    def prefetch_frames(self):
        self.stop_decoder()
        # Start at the current frame after a resize. Keep already cached
        # anchors ahead of older clips in the bounded eviction order.
        frames = self.playing_frames
        missing = []
        for path in dict.fromkeys(frames[self.frame:] + frames[:self.frame]):
            if path in self.pixmaps:
                self.pixmaps[path] = self.pixmaps.pop(path)
            else:
                missing.append(path)
        if not missing:
            return
        side = round(self.width() * self.devicePixelRatioF())
        job = FrameDecoder(missing, target_size=QSize(side, side))
        self.frame_job = job
        job.decoded.connect(self.cache_frame, Qt.QueuedConnection)
        job.finished.connect(self.decoder_finished, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(job.run)

    @Slot()
    def decoder_finished(self):
        if self.sender() is self.frame_job:
            self.frame_job = None

    @Slot(int, QImage)
    def cache_frame(self, index, image):
        job = self.frame_job
        if job is None or self.sender() is not job:
            return
        frame = job.paths[index]
        sprite = QPixmap.fromImage(image)
        if not sprite.isNull():
            sprite.setDevicePixelRatio(self.devicePixelRatioF())
        self.pixmaps[frame] = sprite
        if len(self.pixmaps) > 72:
            self.pixmaps.pop(next(iter(self.pixmaps)))
        if frame == self.playing_frames[self.frame % len(self.playing_frames)]:
            self.update()

    def paintEvent(self, event):
        frames = self.playing_frames
        if not frames:
            return
        frame = frames[self.frame % len(frames)]
        # A late read should neither block the GUI nor flash a blank frame.
        sprite = self.pixmaps.get(frame)
        if sprite is not None and not sprite.isNull():
            self.last_sprite = sprite
        if self.last_sprite.isNull():
            return
        with QPainter(self) as painter:
            if QApplication.platformName().startswith("wayland"):
                painter.setOpacity(self.opacity / 100)
            painter.drawPixmap(self.rect(), self.last_sprite)

    def event(self, event):
        if event.type() == event.Type.DevicePixelRatioChange:
            self.pixmaps.clear()
            self.prefetch_frames()
        return super().event(event)

    def advance(self):
        if self.project is None:
            return
        if self.mode == "idle" and self.outfit_change:
            self.start_outfit_change()
            return
        if self.sender() is self.frame_timer and self.frame_job:
            # Do not skip drawings while a slow disk is still reading them.
            if any(path not in self.pixmaps for path in self.playing_frames[self.frame:self.frame+2]):
                return
        self.frame += 1
        if self.frame >= len(self.playing_frames):
            if self.mode == "outfit":
                self.finish_outfit_change()
            elif self.mode == "transition":
                self.state = "sit" if self.current == "stand2sit" else "stand"
                self.resume_idle()
            elif self.mode == "action":
                self.resume_idle()
            else:
                self.frame = 0
        self.update()

    def actions(self):
        group = "站立动作" if self.state == "stand" else "坐姿动作"
        return [motion for motion in MOTIONS if motion.group == group and self.paths.get(motion.key)]

    def schedule(self, kind, *, restart=True):
        timer = self.timers[kind]
        if self.project is None:
            timer.stop()
            return
        if kind == "action":
            available = self.mode != "action" and not self.action_due and self.actions()
        elif kind == "posture":
            available = self.mode != "transition" and not self.pending and self.paths["idle_sit"]
        else:
            available = self.outfit_change is None and self.project.other_outfits(self.outfit_id, self.sprite)
        if not available:
            timer.stop()
        elif restart or not timer.isActive():
            mean_ms = self.project.mean_interval(kind) * 1000
            spread = mean_ms // 5
            timer.start(random.randint(mean_ms - spread, mean_ms + spread))

    def auto_action(self):
        if self.mode == "idle":
            self.random_action()
        else:
            self.action_due = True

    def random_outfit(self):
        if self.project:
            choices = self.project.other_outfits(self.outfit_id, self.sprite)
            if choices:
                self.switch_outfit(random.choice(choices).id)

    def load_motion_paths(self):
        clips = {m.key: self.project.motion_paths(m.key, self.sprite) for m in MOTIONS}
        self.paths = {key: self.project.playback_frames(key, self.sprite, frames, idle_frames=clips)
                      if self.project.playback_enabled(self.sprite, key) else [] for key, frames in clips.items()}
        if not self.paths["idle_stand"]:
            self.paths["idle_stand"] = [self.project.portrait(self.sprite)]

    def refresh_assets(self):
        if self.project is None:
            return
        previous = self.paths["idle_stand"][0]
        self.load_motion_paths()
        if self.paths["idle_stand"][0] != previous:
            self.refresh_icon()
        if self.mode == "idle":
            if not self.paths[self.current]:
                self.state = "stand"
                self.resume_idle()
                return
            if self.playing_frames != self.paths[self.current]:
                self.playing_frames = self.paths[self.current]
                self.prefetch_frames()
                self.update()
        elif self.mode in ("action", "transition"):
            posture = self.state
            if self.mode == "transition":
                posture = "sit" if self.current == "stand2sit" else "stand"
            if not self.paths[self.current] or (posture == "sit" and not self.paths["idle_sit"]):
                self.state = posture
                self.resume_idle()
                return
        for kind in self.timers:
            self.schedule(kind, restart=False)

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
        self.playing_frames = self.paths[key]
        self.prefetch_frames()
        count = len(self.playing_frames)
        interval = transform_interval(count) if mode == "outfit" else MOTION_BY_KEY[key].interval_for(count)
        self.frame_timer.start(interval)
        self.update()

    def auto_switch(self):
        if self.mode == "idle":
            self.switch_posture()
        else:
            self.pending = True

    def switch_posture(self):
        if self.mode != "idle" or not self.paths.get("idle_sit"):
            return
        self.pending = False
        self.switch_timer.stop()
        transition = "stand2sit" if self.state == "stand" else "sit2stand"
        if self.paths[transition]:
            self.set_sequence(transition, "transition")
        else:
            self.state = "sit" if self.state == "stand" else "stand"
            self.resume_idle()

    def resume_idle(self):
        if not self.paths["idle_sit"]:
            self.state = "stand"
            self.pending = False
        self.set_sequence(f"idle_{self.state}", "idle")
        if not self.actions():
            self.action_due = False
        for kind in self.timers:
            self.schedule(kind, restart=False)
        if self.outfit_change:
            self.start_outfit_change()
        elif self.pending:
            self.switch_posture()
        elif self.action_due:
            self.action_due = False
            self.random_action()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_origin = event.globalPosition().toPoint() - self.pos()
            self.moved = False
            self.system_drag = False

    def moveEvent(self, event):
        super().moveEvent(event)
        if self.isVisible() and event.pos() != event.oldPos():
            self.remember_appearance()

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None and event.buttons() & Qt.LeftButton:
            position = event.globalPosition().toPoint() - self.drag_origin
            if self.moved or (position - self.pos()).manhattanLength() > 4:
                if not self.moved and QApplication.platformName().startswith("wayland"):
                    self.system_drag = self.windowHandle().startSystemMove()
                self.moved = True
                if not self.system_drag:
                    self.move(position)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.moved:
                self.save_defaults()
            elif self.drag_origin is not None:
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
        if self.project is None:
            menu.addAction("打开工作台", self.open_studio)
            menu.addAction("退出工坊和桌宠", self.exit_app)
            return
        action_menu = menu.addMenu("动作")
        for motion in self.actions():
            action_menu.addAction(motion.label, partial(self.play_action, motion.key))
        action_menu.setEnabled(bool(action_menu.actions()))
        ready = [outfit for outfit in self.project.outfits() if outfit.sprite] if self.project else []
        if len(ready) > 1:
            wardrobe = menu.addMenu("切换服装")
            for outfit in ready:
                option = wardrobe.addAction(outfit.name, partial(self.switch_outfit, outfit.id))
                option.setCheckable(True)
                option.setChecked(outfit.sprite == self.sprite)
                option.setEnabled(self.outfit_change is None)
        switch = menu.addAction("坐下" if self.state == "stand" else "站起来", self.switch_posture)
        switch.setEnabled(bool(self.paths.get("idle_sit")))
        for title, limits, current, setter in (("大小", SCALE_RANGE, self.scale, self.set_scale),
                                               ("透明度", OPACITY_RANGE, self.opacity, self.set_opacity)):
            submenu = menu.addMenu(title)
            slider = PercentSlider(title, limits, current)
            slider.setContentsMargins(10, 7, 10, 7)
            slider.setMinimumWidth(190)
            slider.valueChanged.connect(setter)
            action = QWidgetAction(submenu)
            action.setDefaultWidget(slider)
            submenu.addAction(action)
        through = menu.addAction("窗口穿透")
        through.setCheckable(True)
        through.setChecked(self.through)
        through.triggered.connect(self.set_through)
        menu.addAction("设为默认启动项", self.save_defaults)
        if self.defaults():
            menu.addAction("清除默认启动项", self.clear_defaults)
        menu.addSeparator()
        menu.addAction("打开工作台", self.open_studio)
        menu.addAction("退出工坊和桌宠", self.exit_app)

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            if self.through:
                self.set_through(False)
            else:
                self.open_studio()

    def set_scale(self, value):
        value = percent_value(value, SCALE_RANGE)
        if self.scale == value:
            return
        self.scale = value
        size = BASE_SIZE * self.scale // 100
        self.resize(size, size)
        self.pixmaps.clear()
        self.prefetch_frames()
        self.update()
        self.appearance_changed.emit()

    def set_opacity(self, value):
        value = percent_value(value, OPACITY_RANGE)
        if self.opacity == value:
            return
        self.opacity = value
        if QApplication.platformName().startswith("wayland"):
            self.update()
        else:
            self.setWindowOpacity(self.opacity / 100)
        self.appearance_changed.emit()

    def set_through(self, checked):
        if self.through == checked:
            return
        visible, position = self.isVisible(), self.pos()
        self.through = checked
        self.setWindowFlag(Qt.WindowTransparentForInput, checked)
        self.move(position)
        if not QApplication.platformName().startswith("wayland"):
            self.setWindowOpacity(self.opacity / 100)
        if visible:
            self.show()
        self.appearance_changed.emit()

    def defaults(self):
        if self._pending_defaults is not None:
            return self._pending_defaults
        saved = self.library.settings.get("pet_defaults")
        return saved if isinstance(saved, dict) else {}

    def queue_defaults(self, settings):
        # Share the latest values with the deployment page immediately, but
        # coalesce a slider drag into a single atomic settings file update.
        self._pending_defaults = settings
        self._save_timer.start()

    def remember_appearance(self):
        if self.project is not None:
            self.queue_defaults({"x": self.x(), "y": self.y(), "scale": self.scale,
                                 "opacity": self.opacity, "through": self.through})

    @Slot()
    def flush_defaults(self):
        self._save_timer.stop()
        if self._pending_defaults is None:
            return True
        try:
            if self._pending_defaults != self.library.settings.get("pet_defaults"):
                self.library.set("pet_defaults", self._pending_defaults)
        except OSError as error:
            self.save_failed.emit(f"无法保存桌宠运行设置。{error}")
            return False
        self._pending_defaults = None
        return True

    def save_defaults(self):
        self.remember_appearance()
        return self.flush_defaults()

    def clear_defaults(self):
        self._pending_defaults = {}
        self.flush_defaults()
