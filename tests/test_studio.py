import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QThreadPool, QTimer
from PySide6.QtGui import QColor, QHelpEvent, QIcon, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QMenu, QPushButton, QStyle, QStyleOptionViewItem, QSystemTrayIcon, QToolTip, QWidget

from portrait_pet.catalog import FRAME_MS, IDLE_FRAME_MS, MOTION_BY_KEY, TRANSFORM_COUNT
from portrait_pet.console import load_console_portrait
from portrait_pet.dialogs import StudioDialog, ask_name
from portrait_pet.credentials import encrypted_key, load_key
from portrait_pet.pet import DesktopPet
from portrait_pet.seedream import Provider
from portrait_pet.store import Library, ORIGINAL_OUTFIT, write_json
from portrait_pet.studio import Studio
from portrait_pet.workflow import Stopped
from test_pipeline import pose_grid_fixture, idle_pair_fixture, render_fixture


class StudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        # Mock.call_args_list would retain every full-resolution animation.
        reviewer = patch("portrait_pet.workflow.inspect_art", new=lambda *_: [])
        reviewer.start()
        self.addCleanup(reviewer.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base = Path(self.directory.name)
        self.library = Library(self.base)
        self.pet = DesktopPet(self.library, lambda: None)
        with patch("portrait_pet.studio.environment_config", return_value=Provider("unit-test", "test-model")):
            self.ui = Studio(self.library, self.pet)
        self.ui.show()
        self.addCleanup(self.close_ui)
        self.app.processEvents()

    def close_ui(self):
        self.pet.stop()
        self.ui.hide()
        self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
        for widget in (self.ui, self.pet):
            widget.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_worker_signals_memory_failure_and_finishes(self):
        from portrait_pet.worker import Worker

        def fail(*_):
            raise MemoryError

        events = []
        worker = Worker(fail)
        worker.failed.connect(events.append)
        worker.finished.connect(lambda: events.append("finished"))
        worker.run()
        self.assertIn("内存不足", events[0])
        self.assertEqual(events[1:], ["finished"])

    def add_pet(self, name="云朵"):
        self.ui.show_home()
        self.app.processEvents()
        add = self.ui.home.content.itemAt(self.ui.home.content.count() - 2).widget().findChild(QPushButton, "addPet")
        with patch("portrait_pet.studio.ask_name", return_value=(name, True)):
            add.click()
        self.wait_open()
        self.assertEqual(self.ui.project.name, name)
        return self.ui.project

    def wait_open(self):
        if self.ui.opening:
            loop = QEventLoop()
            self.ui.views.currentChanged.connect(loop.quit)
            QTimer.singleShot(5000, loop, loop.quit)
            loop.exec()
            self.ui.views.currentChanged.disconnect(loop.quit)
        self.assertIsNone(self.ui.opening)

    def wait_job(self):
        if self.ui.busy:
            loop = QEventLoop()
            self.ui.thread.finished.connect(loop.quit)
            # A batch can rebuild several wardrobe pairs. Observe progress
            # on the GUI thread, since a fast worker may already be deleted.
            watchdog = QTimer(loop, singleShot=True)
            watchdog.timeout.connect(loop.quit)
            for _ in range(6):
                before = self.ui.status_text.text()
                watchdog.start(15_000)
                loop.exec()
                if not self.ui.busy or self.ui.status_text.text() == before:
                    break
            if self.ui.busy:
                self.ui.cancel_job()
                watchdog.start(10_000)
                loop.exec()
                self.fail("generation thread stopped making progress")
        self.assertFalse(self.ui.busy, "generation thread did not finish")

    def test_startup_popup_retires_after_the_first_visible_paint(self):
        from unittest.mock import Mock
        from PySide6.QtWidgets import QWidget
        from portrait_pet.application import FirstPaint

        popup = Mock()
        watcher = FirstPaint(popup)
        target = QWidget()
        target.installEventFilter(watcher)
        self.assertFalse(watcher.eventFilter(target, QEvent(QEvent.Paint)))
        self.app.processEvents()
        popup.close.assert_not_called()
        target.show()
        QTest.qWaitForWindowExposed(target)
        QTest.qWait(30)
        target.repaint()
        self.app.processEvents()
        popup.close.assert_called_once_with()
        target.close()

    def test_page_changes_never_show_standalone_controls(self):
        # A transient window can disappear within a single event-loop turn.
        # Observe every Show event instead of checking only the final screen.
        shown = []

        class Watcher(QObject):
            def eventFilter(self, widget, event):
                if event.type() == QEvent.Show and isinstance(widget, QWidget) and widget.isWindow():
                    shown.append((type(widget).__name__, widget.windowTitle()))
                return False

        watcher = Watcher()
        self.app.installEventFilter(watcher)
        self.addCleanup(self.app.removeEventFilter, watcher)
        p = self.desktop_project()
        ui = self.ui
        for _ in range(2):
            ui.set_stage(0)
            ui.wardrobe_page.tabs.setCurrentIndex(1)
            self.assertTrue(ui.wardrobe_page.player.isVisible())
            self.assertFalse(ui.wardrobe_page.player.controls.isVisible())
            ui.wardrobe_page.tabs.setCurrentIndex(0)
            ui.set_stage(1)
            self.assertTrue(ui.motion_page.player.isVisible())
            self.assertFalse(ui.motion_page.player.controls.isVisible())
            ui.set_stage(2)
            ui.show_home()
            ui.enter_project(p)
            self.wait_open()
        self.assertEqual(shown, [])
        QTimer.singleShot(0, lambda: self.app.activeModalWidget().reject())
        ui.provider_dialog()
        self.assertEqual(shown, [("StudioDialog", "生图设置 · 火山方舟")])

    def test_open_console_animates_while_reading_and_preserves_the_selected_pet(self):
        ui = self.ui
        first = self.library.create("云朵")
        first.source.write_bytes(render_fixture())
        ui.show_home()
        self.app.processEvents()
        open_button = next(b for b in ui.home.findChildren(QPushButton)
                           if b.isVisible() and b.text() == "打开控制台")
        release = threading.Event()
        def slow_read(project):
            if not release.wait(5):
                raise RuntimeError("read timed out")
            return load_console_portrait(project)

        with patch("portrait_pet.studio.load_console_portrait", side_effect=slow_read) as read:
            open_button.click()
            try:
                self.assertIs(ui.views.currentWidget(), ui.loading_page)
                self.assertEqual(ui.loading_page.title.text(), first.name)
                indicator = ui.loading_page.spinner
                self.assertTrue(indicator.isVisible())
                start = indicator.grab().toImage()
                ui.enter_project(first)
                loop = QEventLoop()
                indicator.timer.timeout.connect(loop.quit)
                QTimer.singleShot(2000, loop, loop.quit)
                loop.exec()
                self.assertNotEqual(start, indicator.grab().toImage())
            finally:
                release.set()
                self.wait_open()
            read.assert_called_once_with(first)
        self.assertIs(ui.views.currentWidget(), ui.console)
        self.assertFalse(indicator.timer.isActive())
        self.assertIs(ui.project, first)
        self.assertFalse(ui.portrait_page.source.pixmap.isNull())

        ui.set_stage(1)
        ui.motion_page.note.setPlainText("保留待办提示")
        ui.show_home()
        ui.enter_project(first)
        self.wait_open()
        self.assertEqual(ui.stack.currentIndex(), 1)
        self.assertEqual(ui.motion_page.note.toPlainText(), "保留待办提示")
        other = self.add_pet("阿远")
        self.assertIs(ui.project, other)
        self.assertTrue(ui.portrait_page.source.pixmap.isNull())
        ui.set_stage(1)
        self.assertEqual(ui.motion_page.note.toPlainText(), "")

    def test_theme_switch_is_persistent_and_preserves_the_open_view(self):
        ui = self.ui
        ui.chrome.theme.click()
        self.assertTrue(self.app.property("darkTheme"))
        self.assertEqual(Library(self.base).settings["theme"], "dark")
        self.add_pet()
        current = ui.stack.currentWidget()
        ui.chrome.theme.click()
        self.assertFalse(self.app.property("darkTheme"))
        self.assertIs(ui.stack.currentWidget(), current)
        self.assertEqual(self.library.settings["theme"], "light")

    def test_thumbnail_jobs_cannot_overwrite_a_new_timeline(self):
        self.add_pet()
        self.ui.set_stage(1)
        player = self.ui.motion_page.player
        for color in ("red", "blue"):
            image = QImage(100, 100, QImage.Format_RGB32)
            image.fill(QColor(color))
            path = self.base / f"{color}.png"
            self.assertTrue(image.save(str(path)))
            player.set_frames([path])
        self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
        self.app.processEvents()
        self.assertIsNone(player.thumbnail_job)
        thumb = player.timeline.item(0).icon().pixmap(32, 32).toImage()
        self.assertEqual(thumb.pixelColor(16, 16), QColor("blue"))

    def test_queued_decode_results_cannot_finish_the_replacement_clip(self):
        self.add_pet()
        self.ui.set_stage(1)
        player = self.ui.motion_page.player
        pet = self.pet
        pool = QThreadPool.globalInstance()

        def clips(color, count):
            image = QImage(32, 32, QImage.Format_RGB32)
            image.fill(QColor(color))
            paths = [self.base / f"{color}-{i}.png" for i in range(count)]
            for path in paths:
                self.assertTrue(image.save(str(path)))
            return paths

        old = clips("red", 3)
        new = clips("blue", 8)
        # Leave the first clip's completed signals queued until the second
        # decoder is installed. The OS allocator can recycle the sender address.
        player.set_frames(old)
        pet.playing_frames = old
        pet.prefetch_frames()
        self.assertTrue(pool.waitForDone(5000))
        player.set_frames(new)
        pet.playing_frames = new
        pet.prefetch_frames()
        self.assertTrue(pool.waitForDone(5000))
        with patch.object(pet, "sender", return_value=pet.frame_job), \
                patch.object(player, "sender", return_value=player.thumbnail_job):
            self.app.processEvents()
        self.assertIsNone(pet.frame_job)
        self.assertIsNone(player.thumbnail_job)
        self.assertEqual(set(pet.pixmaps), set(new))
        self.assertEqual(set(player.pixmaps), set(range(len(new))))
        for index, path in enumerate(new):
            thumb = player.timeline.item(index).icon().pixmap(32, 32)
            for image in (thumb, player.pixmaps[index], pet.pixmaps[path]):
                self.assertEqual(image.toImage().pixelColor(16, 16), QColor("blue"))

    def test_console_read_failure_returns_to_shelf_and_allows_retry(self):
        ui = self.ui
        pet = self.library.create("云朵")
        with patch("portrait_pet.studio.load_console_portrait", side_effect=OSError("无法读取素材")):
            ui.enter_project(pet)
            self.wait_open()
        self.assertIs(ui.views.currentWidget(), ui.home)
        self.assertIn("无法读取素材", ui.status_text.text())
        self.assertFalse(ui.loading_page.spinner.timer.isActive())
        ui.enter_project(pet)
        self.wait_open()
        self.assertIs(ui.project, pet)
        self.assertIs(ui.views.currentWidget(), ui.console)

    def test_spinner_tracks_worker_through_success_failure_and_cancel(self):
        self.add_pet()
        ui = self.ui
        preview = ui.portrait_page.preview
        spinner = preview.spinner
        self.assertFalse(spinner.isVisible())
        for outcome in ("完成", "失败", "取消"):
            with self.subTest(outcome=outcome):
                release = threading.Event()

                def task(progress, cancelled):
                    if not release.wait(10):
                        raise RuntimeError("worker timed out")
                    if cancelled.is_set():
                        raise Stopped("取消")
                    if outcome == "失败":
                        raise RuntimeError("失败")
                    return "完成"

                trigger = ui.portrait_page.submit
                ui.start_job(task, ui.status, trigger)
                try:
                    self.assertTrue(spinner.isVisible())
                    self.assertFalse(ui.notice.isVisible())
                    self.assertLessEqual((spinner.geometry().center() - preview.rect().center()).manhattanLength(), 2)
                    self.assertEqual(trigger.text(), "停止生成")
                    self.assertTrue(trigger.isEnabled())
                    self.assertEqual([b for b in ui.findChildren(QPushButton) if b.isVisible() and b.text() == "停止生成"], [trigger])
                    first = spinner.grab().toImage()
                    loop = QEventLoop()
                    spinner.timer.timeout.connect(loop.quit)
                    QTimer.singleShot(2500, loop, loop.quit)
                    loop.exec()
                    self.assertNotEqual(first, spinner.grab().toImage())
                    if outcome == "取消":
                        ui.set_stage(1)
                        self.assertEqual(ui.motion_page.submit.text(), "停止生成")
                        ui.set_stage(2)
                        self.assertTrue(ui.deploy_stop.isVisible())
                        ui.deploy_stop.click()
                        self.assertFalse(spinner.timer.isActive())
                        ui.set_stage(0)
                        self.assertTrue(spinner.isVisible())
                        self.assertIn("停止", preview.loading)
                        self.assertFalse(trigger.isEnabled())
                        self.assertEqual(trigger.text(), "正在停止…")
                finally:
                    release.set()
                    self.wait_job()
                self.assertEqual(ui.status_text.text(), outcome)
                self.assertEqual(trigger.text(), "生成立绘")
                self.assertFalse(spinner.isVisible())
                self.assertFalse(spinner.timer.isActive())
                self.assertFalse(preview.loading)
                self.assertEqual(ui.notice.isVisible(), outcome != "完成")

    def test_user_flow_with_mocked_images(self):
        p, ui = self.add_pet(), self.ui
        path = self.base / "source.png"
        path.write_bytes(render_fixture())
        ui.load_photo(str(path))
        board = ui.portrait_page.source
        ui.portrait_page.mark.setChecked(True)
        self.app.processEvents()
        point = board.target.center().toPoint()
        QTest.mouseClick(board, Qt.LeftButton, Qt.NoModifier, point)
        self.assertTrue(p.selection.is_file())
        ui.portrait_page.note.setPlainText("保留眼镜")
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            ui.portrait_page.submit.click()
            self.wait_job()
        self.assertEqual(len(p.portraits()), 1)
        self.assertIsNone(p.approved)
        self.assertEqual(ui.on_desktop.full_text, "待选用立绘")
        self.assertEqual(ui.wardrobe_page.outfit_buttons[ORIGINAL_OUTFIT].text(), "待选用")
        self.assertFalse(ui.wardrobe_page.outfit_rows[ORIGINAL_OUTFIT].icon(0).isNull())
        self.assertFalse(ui.wardrobe_page.wear.isEnabled())
        ui.portrait_page.approve.click()
        self.assertTrue(p.approved)
        self.assertEqual(ui.stack.currentIndex(), 1)
        page = ui.motion_page
        jump, nod = page.items["jump"], page.items["nod"]
        page.tree.setCurrentItem(jump)
        self.assertTrue(jump.icon(0).isNull())
        QTest.keyClick(page.tree, Qt.Key_Space)
        self.assertEqual(page.selected_keys(), [])
        self.assertFalse(page.submit.isEnabled())
        page.items["idle_stand"].setCheckState(0, Qt.Checked)
        self.assertTrue(page.submit.isEnabled())
        QTest.keyClick(page.tree, Qt.Key_Space)
        nod.setCheckState(0, Qt.Checked)
        self.assertEqual(page.selected_keys(), ["idle_stand", "jump", "nod"])
        # Both gestures can reach the provider first once standing is ready.
        def generate(_provider, prompt, *_):
            if MOTION_BY_KEY["nod"].direction in prompt:
                raise RuntimeError("模拟失败")
            if MOTION_BY_KEY["jump"].direction in prompt:
                return pose_grid_fixture(3)
            return idle_pair_fixture()

        with patch("portrait_pet.workflow.generate", side_effect=generate):
            page.batch.click()
            self.wait_job()
        self.assertEqual(page.selected_keys(), ["nod"])
        ring = jump.icon(0)
        self.assertFalse(ring.pixmap(20, 20).isNull())
        self.assertEqual(ring.pixmap(20, 20, QIcon.Selected).toImage(), ring.pixmap(20, 20).toImage())
        self.assertTrue(nod.icon(0).isNull())
        QTest.keyClick(page.tree, Qt.Key_Space)
        self.assertNotIn("jump", page.selected_keys())
        self.assertIsNone(jump.data(0, Qt.CheckStateRole))
        self.assertFalse(jump.flags() & Qt.ItemIsUserCheckable)
        self.assertTrue(page.submit.isEnabled())
        with patch("portrait_pet.studio.make_motion") as make:
            ui.submit_motions(["jump"], batch=True)
            make.assert_not_called()
        self.assertEqual(jump.data(0, Qt.AccessibleDescriptionRole), "已生成")
        self.assertEqual(page.player.timeline.count(), 16)
        self.assertEqual(page.player.timer.interval(), 90)
        page.player.next.click()
        self.assertEqual(page.player.timeline.currentRow(), 1)
        page.player.play.click()
        self.assertTrue(page.player.timer.isActive())
        playback = QEventLoop()
        page.player.timer.timeout.connect(playback.quit)
        QTimer.singleShot(2500, playback, playback.quit)
        playback.exec()
        self.assertEqual(page.player.timeline.currentRow(), 1)
        for _ in range(15):
            page.player.tick()
        self.assertEqual(page.player.timeline.currentRow(), 0)
        self.assertFalse(page.player.timer.isActive())
        ui.set_stage(2)
        self.assertFalse(page.player.timer.isActive())
        ui.desktop_page.start.click()
        self.assertTrue(self.pet.isVisible())
        self.assertTrue(self.pet.tray.isVisible())
        self.assertTrue(self.pet.windowFlags() & Qt.Tool)
        self.assertTrue(self.pet.windowFlags() & Qt.WindowStaysOnTopHint)
        ui.desktop_page.scale.setValue(147)
        ui.desktop_page.opacity.setValue(73)
        ui.desktop_page.through.setChecked(True)
        self.assertEqual(self.pet.width(), 352)
        self.assertEqual(self.pet.opacity, 73)
        if not self.app.platformName().startswith("wayland"):
            self.assertAlmostEqual(self.pet.windowOpacity(), 0.73, delta=0.02)
        self.assertTrue(self.pet.windowFlags() & Qt.WindowTransparentForInput)
        self.pet.tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        self.assertFalse(self.pet.windowFlags() & Qt.WindowTransparentForInput)
        ui.desktop_page.save.click()
        self.assertEqual(self.library.settings["pet_defaults"]["scale"], 147)
        self.pet.play_action("jump")
        self.assertEqual(self.pet.mode, "action")
        self.assertEqual(page.player.timer.interval(), self.pet.frame_timer.interval())
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.mode, "idle")
        self.pet.play_action("jump")
        page.play_buttons["jump"].click()
        self.assertEqual(self.pet.mode, "idle")
        self.assertFalse(self.pet.actions())
        self.assertFalse(Library(self.base).lookup(p.id).playback_enabled(p.approved, "jump"))
        self.assertEqual(len(page.player.frames), 16)
        self.pet.play_action("jump")
        self.assertEqual(self.pet.mode, "idle")
        page.play_buttons["jump"].click()
        self.assertTrue(self.pet.actions())
        ui.desktop_page.stop.click()
        self.assertFalse(self.pet.isVisible())
        self.assertFalse(self.pet.tray.isVisible())
        self.assertIsNone(self.library.settings["active_project"])

    def test_keypad_hold_single_play_and_zoom(self):
        self.add_pet()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        player = page.player
        path = self.base / "art.png"
        path.write_bytes(render_fixture())
        player.set_frames([path] * 5)
        player.timer.setInterval(90)
        QTest.keyClick(page.tree, Qt.Key_4, Qt.KeypadModifier)
        self.assertEqual(player.timeline.currentRow(), 4)
        QTest.keyPress(page.tree, Qt.Key_6, Qt.KeypadModifier)
        self.assertEqual(player.timeline.currentRow(), 0)
        loop = QEventLoop()
        player.timer.timeout.connect(loop.quit)
        QTimer.singleShot(1500, loop, loop.quit)
        loop.exec()
        self.assertEqual(player.timeline.currentRow(), 1)
        QTest.keyRelease(page.tree, Qt.Key_6, Qt.KeypadModifier)
        self.assertFalse(player.timer.isActive())
        page.note.setEnabled(True)
        page.note.setFocus()
        page.note.setPlainText("测试提示词")
        QTest.keyClick(page.note, Qt.Key_Left)
        self.assertEqual(player.timeline.currentRow(), 1)
        state = []

        def in_zoom():
            large = player.enlarged
            try:
                state.append((large.timeline.currentRow(), large.timer.interval()))
                QTest.keyClick(large.timeline, Qt.Key_Right)
                state.append(large.timeline.currentRow())
                large.play.click()
                state.append(large.timeline.currentRow())
                for _ in range(5):
                    large.tick()
                state.append((large.timeline.currentRow(), large.timer.isActive()))
                large.previous.click()
            finally:
                large.window().accept()

        QTimer.singleShot(0, in_zoom)
        player.zoom.click()
        self.assertEqual(state, [(1, 90), 2, 0, (0, False)])
        self.assertEqual(player.timeline.currentRow(), 4)

    def test_motion_queue_shows_active_row_and_previews_completed_action_during_next_job(self):
        p = self.add_pet()
        v = uuid4().hex
        path = p.portrait(v)
        path.parent.mkdir(parents=True)
        path.write_bytes(render_fixture())
        p.data.update(approved=v, portraits=[v])
        p.save()
        variant, second = uuid4().hex, p.create_outfit("另一套")
        p.portrait(variant).parent.mkdir(parents=True)
        shutil.copyfile(path, p.portrait(variant))
        p.add_portrait_candidate(second, variant)
        p.select_outfit_version(second, variant)
        self.ui.wardrobe_page.refresh()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        second_idle = threading.Event()
        gates = {key: threading.Event() for key in ("idle_stand", "jump")}
        for key in gates:
            page.items[key].setCheckState(0, Qt.Checked)

        def wait_until(predicate):
            if not predicate():
                loop = QEventLoop()
                poll = QTimer(loop, interval=20)
                poll.timeout.connect(lambda: loop.quit() if predicate() else None)
                poll.start()
                QTimer.singleShot(5000, loop, loop.quit)
                loop.exec()
            self.assertTrue(predicate(), self.ui.status_text.text())

        def make(proj, sprite, motion, provider, note, progress, cancelled):
            gate = second_idle if sprite == variant and motion.key == "idle_stand" else gates[motion.key]
            if not gate.wait(8):
                raise RuntimeError("Timed out waiting for the test")
            version = uuid4().hex
            folder = proj.assets_for(sprite, motion.key) / version
            folder.mkdir(parents=True)
            for number in range(1, motion.count + 1):
                shutil.copyfile(path, folder / f"f{number:02}.png")
            write_json(folder / "generation.json", {})
            return version

        with patch("portrait_pet.studio.make_motion", side_effect=make):
            page.batch.click()
            try:
                wait_until(lambda: page.running == "idle_stand")
                page.tree.setCurrentItem(page.items["jump"])
                self.assertIn("等待生成", page.motion_badge.text())
                self.assertIn("等待生成", page.player.preview.loading)
                self.assertFalse(page.player.preview.spinner.isVisible())
                page.tree.setCurrentItem(page.items["idle_stand"])
                self.assertIn("正在生成", page.motion_badge.text())
                self.assertTrue(page.player.preview.spinner.isVisible())
                self.assertFalse(self.ui.notice.isVisible())
                option = QStyleOptionViewItem()
                delegate = page.tree.itemDelegateForColumn(0)
                delegate.initStyleOption(option, page.tree.currentIndex())
                self.assertFalse(option.features & QStyleOptionViewItem.HasCheckIndicator)
                self.assertFalse(option.icon.isNull())
                page.outfits.setCurrentIndex(page.outfits.findData(second))
                self.assertIn("等待生成", page.player.preview.loading)
                gates["idle_stand"].set()
                wait_until(lambda: page.running_sprite == variant)
                self.assertTrue(page.player.preview.spinner.isVisible())
                page.outfits.setCurrentIndex(page.outfits.findData(ORIGINAL_OUTFIT))
                self.assertFalse(page.player.preview.loading)
                self.assertEqual(len(page.player.frames), 48)
                second_idle.set()
                wait_until(lambda: page.running == "jump")
                self.assertTrue(self.ui.busy)
                self.assertEqual(len(page.player.frames), 48)
                self.assertIn("48 帧", page.motion_badge.text())
                self.assertFalse(page.player.preview.loading)
                self.assertTrue(page.player.play.isEnabled())
                self.assertIsNone(page.items["idle_stand"].data(0, Qt.CheckStateRole))
            finally:
                second_idle.set()
                for gate in gates.values():
                    gate.set()
                self.wait_job()
        self.assertFalse(page.queued)
        self.assertFalse(page.spinner_timer.isActive())

    def test_new_portrait_prioritizes_desktop_pair_and_reuses_historical_reverse_frames(self):
        p = self.add_pet()
        w = self.ui.wardrobe_page
        outfits = [ORIGINAL_OUTFIT, p.create_outfit("常服"), p.create_outfit("新装")]
        old, desktop, new = [uuid4().hex for _ in outfits]
        image = render_fixture()
        for outfit, version in zip(outfits, (old, desktop, new)):
            p.portrait(version).parent.mkdir(parents=True)
            p.portrait(version).write_bytes(image)
            p.add_portrait_candidate(outfit, version)
            if version != new:
                p.select_outfit_version(outfit, version)
        p.set_desktop_outfit(outfits[1])
        p.data["motion_notes"] = {"idle_stand": ""}
        p.save()
        w.refresh(outfits[-1])
        w.portrait.approve.click()
        self.assertEqual(w.tabs.currentIndex(), 1)
        self.assertEqual((w.source.currentData(), w.target_sprite()), (desktop, new))
        self.assertEqual(w.source.findData(new), -1)
        self.assertIn("2 组待生成", w.tabs.tabText(1))
        self.assertFalse(self.ui.busy)
        for partner in (desktop, old):
            self.assertEqual((w.source.currentData(), w.target_sprite()), (partner, new))
            root = p.transform_dir(new, partner)
            version = uuid4().hex
            (root / version).mkdir(parents=True)
            for index in range(1, 17):
                (root / version / f"f{index:02}.png").write_bytes(image)
            write_json(root / "active.json", {"version": version})
            w.change_pair()
            self.assertIn("逆向播放", w.transform_status.text())
            self.assertEqual(w.player.frames[0].name, "f16.png")
            if partner == desktop:
                self.assertTrue(w.next_pair.isVisible())
                self.assertFalse(w.next_motion.isVisible())
                w.next_pair.click()
        w.refresh(outfits[-1])
        self.assertFalse(w.missing_pairs)
        self.assertTrue(w.next_motion.isVisible())
        self.assertEqual(w.next_motion.text(), "同步动作（1）")
        with patch.object(self.ui, "sync_outfit_motions") as sync:
            w.next_motion.click()
            sync.assert_called_once()

    def test_renames_persist_without_changing_assets_or_queued_choices(self):
        p = self.add_pet()
        v = uuid4().hex
        path = p.portrait(v)
        path.parent.mkdir(parents=True)
        path.write_bytes(render_fixture())
        p.data.update(approved=v, portraits=[v])
        suit = p.create_outfit("春装")
        self.ui.set_stage(1)
        self.ui.motion_page.items["idle_stand"].setCheckState(0, Qt.Checked)
        self.ui.set_stage(0)
        w = self.ui.wardrobe_page
        for outfit, name in ((ORIGINAL_OUTFIT, "白裙"), (suit, "新春")):
            w.refresh(outfit)
            with patch("portrait_pet.studio.ask_name", return_value=(name, True)):
                w.rename.click()
            self.assertEqual(w.outfits.currentText(), name)
        self.assertEqual(p.outfit(ORIGINAL_OUTFIT).name, "白裙")
        self.assertEqual(self.ui.motion_page.selected_keys(), ["idle_stand"])
        with patch("portrait_pet.studio.ask_name", return_value=(" 云雀 ", True)):
            self.ui.rename_pet(p)
        self.assertEqual(self.ui.pet_name.text(), "云雀")
        saved = Library(self.base).lookup(p.id)
        self.assertEqual((saved.name, saved.outfit(suit).name, saved.desktop_outfit().name), ("云雀", "新春", "白裙"))
        self.assertEqual(saved.approved, v)
        with self.assertRaises(ValueError):
            saved.rename("  ")

    def test_name_dialog_has_themed_header_and_keyboard_accept(self):
        observed = []
        def enter_name():
            dialog = QApplication.activeModalWidget()
            if not isinstance(dialog, StudioDialog):
                return
            observed.append((bool(dialog.windowFlags() & Qt.FramelessWindowHint), dialog.width(),
                             bool(dialog.findChild(QPushButton, "windowClose"))))
            entry = dialog.findChild(QLineEdit)
            entry.setText("秋季套装")
            QTest.keyClick(entry, Qt.Key_Return)
        QTimer.singleShot(50, enter_name)
        result = ask_name(self.ui, "服装改名", "服装名称", 32, "旧名")
        self.assertEqual(result, ("秋季套装", True))
        self.assertEqual(len(observed), 1)
        frameless, width, close = observed[0]
        self.assertTrue(frameless and close)
        self.assertGreaterEqual(width, 460)

    def test_hover_only_never_opens_another_action(self):
        self.add_pet()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        tree = page.tree
        tree.setCurrentItem(page.items["idle_stand"])
        target = page.items["idle_sit"]
        tree.scrollToItem(target)
        point = tree.visualItemRect(target).center()
        point.setX(90)
        QTest.mouseMove(tree.viewport(), point)
        self.app.processEvents()
        self.assertEqual(page.key, "idle_stand")
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, point)
        self.assertEqual(page.key, "idle_sit")
        QTest.keyClick(tree, Qt.Key_Down)
        self.assertEqual(page.key, "stand2sit")

    def test_photo_mask_is_hidden_after_edit_and_scoped_to_outfit(self):
        p = self.add_pet()
        ui = self.ui
        panel = ui.portrait_page
        source = self.base / "input.png"
        source.write_bytes(render_fixture())
        ui.load_photo(str(source))
        panel.mark.click()
        QTest.mouseClick(panel.source, Qt.LeftButton, Qt.NoModifier, panel.source.rect().center())
        self.assertTrue(p.selection.is_file())
        self.assertFalse(panel.mark.isChecked())
        self.assertFalse(panel.source.overlay_visible)
        panel.show_mask.click()
        self.assertTrue(panel.source.overlay_visible)
        oid = p.create_outfit("衣服二")
        ui.wardrobe_page.refresh(oid)
        self.assertTrue(panel.source.pixmap.isNull())
        self.assertFalse(panel.show_mask.isEnabled())
        ui.load_photo(str(source))
        outfit_photo, mask = p.photo_paths(oid)
        self.assertTrue(outfit_photo.exists())
        self.assertFalse(mask.exists())
        ui.wardrobe_page.refresh(ORIGINAL_OUTFIT)
        self.assertTrue(panel.show_mask.isEnabled())
        self.assertFalse(panel.source.overlay_visible)

    def test_outfit_portrait_is_refined_before_explicit_resumable_motion_sync(self):
        p = self.add_pet()
        ui = self.ui
        photo = self.base / "input.png"
        photo.write_bytes(render_fixture())
        ui.load_photo(str(photo))
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            ui.portrait_page.submit.click()
            self.wait_job()
        ui.portrait_page.approve.click()
        motion = ui.motion_page
        motion.tree.setCurrentItem(motion.items["jump"])
        motion.items["idle_stand"].setCheckState(0, Qt.Checked)
        with patch("portrait_pet.workflow.generate", side_effect=[idle_pair_fixture(), pose_grid_fixture(3)]):
            motion.submit.click()
            self.wait_job()
        old = {k: p.motion_paths(k)[0] for k in ("idle_stand", "jump")}
        ui.set_stage(0)
        oid = p.create_outfit("新装")
        ui.wardrobe_page.refresh(oid)
        ui.load_photo(str(photo))
        panel = ui.portrait_page
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            panel.submit.click()
            self.wait_job()
            self.assertEqual(len(api.call_args_list[0].args[2]), 3)
            first = panel.versions.currentData()
            self.assertIsNone(p.outfit(oid).sprite)
            self.assertFalse(panel.sync.isEnabled())
            panel.approve.click()
            self.assertEqual(ui.stack.currentIndex(), 0)
            self.assertTrue(panel.sync.isEnabled())
            self.assertEqual(ui.wardrobe_page.tabs.currentIndex(), 1)
            self.assertEqual(ui.wardrobe_page.target_sprite(), first)
            self.assertTrue(ui.wardrobe_page.submit_transform.isEnabled())
            ui.wardrobe_page.tabs.setCurrentIndex(0)
            panel.note.setPlainText("袖口再宽一点")
            self.assertEqual(panel.submit.text(), "按预览修改")
            panel.revise.setChecked(False)
            self.assertEqual(panel.submit.text(), "生成立绘")
            panel.revise.setChecked(True)
            panel.submit.click()
            self.wait_job()
            new = panel.versions.currentData()
            self.assertIn("袖口再宽一点", api.call_args.args[1])
            self.assertEqual(len(api.call_args.args[2]), 1)
            self.assertNotEqual(first, new)
            self.assertEqual(p.outfit(oid).sprite, first)
            self.assertEqual(p.portrait_info(new)["base"], first)
            self.assertFalse(panel.sync.isEnabled())
            self.assertEqual(api.call_count, 2)
            panel.approve.click()
            self.assertFalse(ui.busy)
            self.assertEqual(Library(self.base).lookup(p.id).outfit(oid).sprite, new)
        self.assertEqual(panel.sync.text(), "同步动作（2）")
        ui.set_stage(1)
        motion.tree.setCurrentItem(motion.items["jump"])
        self.assertFalse(motion.player.frames)
        self.assertEqual(motion.actions.count(), 0)
        self.assertEqual(motion.outfits.currentText(), "新装")
        ui.set_stage(0)
        with patch("portrait_pet.workflow.generate", side_effect=[idle_pair_fixture(), RuntimeError("中断")]):
            panel.sync.click()
            self.assertEqual(ui.stack.currentIndex(), 1)
            self.assertEqual(motion.submit.text(), "停止生成")
            self.assertEqual(panel.sync.text(), "停止生成")
            self.assertFalse(panel.submit.isEnabled())
            self.wait_job()
        self.assertTrue(p.motion_paths("idle_stand", new))
        self.assertFalse(p.motion_paths("jump", new))
        self.assertEqual(panel.sync.text(), "同步动作（1）")
        with patch("portrait_pet.workflow.generate", return_value=pose_grid_fixture(3)) as api:
            panel.sync.click()
            self.wait_job()
            self.assertEqual(api.call_count, 1)
        self.assertFalse(panel.sync.isEnabled())
        self.assertFalse(p.completed_motions(first))
        ui.set_stage(1)
        self.assertFalse(motion.complete.isVisible())
        motion.tree.setCurrentItem(motion.items["jump"])
        self.assertEqual(old, {k: p.motion_paths(k)[0] for k in old})
        for oid, sprite in ((oid, new), (ORIGINAL_OUTFIT, p.approved)):
            motion.outfits.setCurrentIndex(motion.outfits.findData(oid))
            self.assertEqual(ui.wardrobe_page.selected_id(), oid)
            self.assertEqual(p.desktop_outfit().sprite, p.approved)
            expected = p.motion_paths("jump", sprite)
            self.assertEqual(motion.player.frames, p.playback_frames("jump", sprite, expected))
            self.assertEqual(motion.actions.count(), 1)
            self.assertEqual(motion.actions.currentData(), expected[0].parent.name)
            motion.variant_saved("jump", new if sprite == p.approved else p.approved)
            self.assertEqual(motion.sprite, sprite)
            self.assertEqual(motion.player.frames[1], expected[1])
        ui.set_stage(0)
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()) as api:
            panel.submit.click()
            self.wait_job()
            self.assertIn("选用此版本后，2 个动作需重新同步", panel.sync_status.text())
            candidate = panel.versions.currentData()
            reopened = load_console_portrait(Library(self.base).lookup(p.id))
            self.assertEqual(reopened.selected, candidate)
            self.assertNotEqual(reopened.approved, candidate)
            ui.set_stage(1)
            self.assertIn("候选需重新同步", motion.motion_badge.text())
            self.assertTrue(motion.player.frames)
            ui.set_stage(0)
            panel.approve.click()
            self.assertFalse(ui.busy)
            self.assertEqual(api.call_count, 1)
            self.assertEqual(panel.sync.text(), "重新同步动作（2）")
        ui.set_stage(1)
        self.assertIn("需重新同步", motion.motion_badge.text())
        self.assertEqual(motion.play_buttons["idle_stand"].text(), "需重新同步")
        self.assertFalse(motion.player.frames)
        self.assertFalse(motion.candidate_hint.isVisible())
        ui.set_stage(0)
        with patch("portrait_pet.workflow.generate", side_effect=[idle_pair_fixture(), RuntimeError("暂停")]):
            panel.sync.click()
            self.wait_job()
        self.assertEqual(panel.sync_status.text(), "1 个动作需重新同步")
        ui.set_stage(1)
        self.assertNotIn("同步", motion.play_buttons["idle_stand"].text())
        self.assertEqual(motion.play_buttons["jump"].text(), "需重新同步")

    def test_motion_group_selection_and_prerequisite_tooltips(self):
        p = self.add_pet()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        transition = page.items["stand2sit"]
        self.assertIn("先选用这套服装的立绘", transition.toolTip(0))
        self.assertFalse(any(b.isEnabled() for b in page.group_buttons.values()))

        sprite = uuid4().hex
        portrait = p.portrait(sprite)
        portrait.parent.mkdir(parents=True)
        portrait.write_bytes(render_fixture())
        p.data.update(approved=sprite, portraits=[sprite])
        p.save()
        page.set_project()
        self.assertNotIn("\n", transition.text(0))
        tree = page.tree
        tree.scrollToItem(transition)
        index = tree.indexFromItem(transition)
        option = QStyleOptionViewItem()
        tree.initViewItemOption(option)
        option.rect = tree.visualRect(index)
        tree.itemDelegateForColumn(0).initStyleOption(option, index)
        self.assertFalse(option.state & QStyle.State_Enabled)
        indicator = tree.style().subElementRect(QStyle.SE_ItemViewItemCheckIndicator, option, tree).center()
        self.assertEqual(tree.itemAt(indicator), transition)
        self.addCleanup(QToolTip.hideText)
        hover = QHelpEvent(QEvent.ToolTip, indicator, tree.viewport().mapToGlobal(indicator))
        QApplication.sendEvent(tree.viewport(), hover)
        for _ in range(40):
            if QToolTip.isVisible():
                break
            QTest.qWait(25)
        self.assertTrue(QToolTip.isVisible())
        self.assertEqual(QToolTip.text(), "请先勾选或完成「站立待机」、「坐姿待机」")
        previous = tree.currentItem()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, indicator)
        self.assertIs(tree.currentItem(), previous)
        self.assertEqual(page.selected_keys(), [])
        tree.setCurrentItem(transition)
        QTest.keyClick(tree, Qt.Key_Space)
        self.assertEqual(page.selected_keys(), [])
        page.items["idle_stand"].setCheckState(0, Qt.Checked)
        QApplication.sendEvent(tree.viewport(), hover)
        self.assertEqual(QToolTip.text(), "请先勾选或完成「坐姿待机」")
        self.assertEqual(page.items["wave"].toolTip(0), "")
        page.items["wave"].setCheckState(0, Qt.Checked)
        page.group_buttons["坐姿动作"].click()
        sitting = {key for key, m in MOTION_BY_KEY.items() if m.group == "坐姿动作"}
        self.assertEqual(set(page.selected_keys()), sitting | {"wave", "idle_stand", "idle_sit"})
        self.assertEqual(transition.toolTip(0), "")
        self.assertTrue(transition.flags() & Qt.ItemIsUserCheckable)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, indicator)
        self.assertIn("stand2sit", page.selected_keys())
        self.assertEqual(page.group_buttons["坐姿动作"].text(), "已全选")
        page.items["idle_sit"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(set(page.selected_keys()), {"wave", "idle_stand"})
        self.assertEqual(page.items["sit_wave"].toolTip(0), "请先勾选或完成「坐姿待机」")
        self.assertTrue(page.group_buttons["坐姿动作"].isEnabled())

        # An existing animation stays available for individual editing after a group selection.
        version = uuid4().hex
        clip = p.assets_for(sprite, "wave") / version
        clip.mkdir(parents=True)
        for i in range(MOTION_BY_KEY["wave"].count):
            shutil.copyfile(portrait, clip / f"f{i + 1:02}.png")
        write_json(clip / "generation.json", {})
        p.select_motion("wave", version)
        page.motion_saved("wave")
        page.group_buttons["待机与切换"].click()
        page.group_buttons["站立动作"].click()
        self.assertEqual(set(page.selected_keys()), set(MOTION_BY_KEY) - sitting - {"wave"})
        self.assertIsNone(page.items["wave"].data(0, Qt.CheckStateRole))
        self.assertTrue(page.play_buttons["wave"].isChecked())
        self.assertFalse(self.ui.busy)

    def test_wardrobe_clip_timing_reverse_and_blink_handoff(self):
        p, pet = self.add_pet(), self.pet
        a, b, other = uuid4().hex, uuid4().hex, p.create_outfit("外套")
        png = render_fixture()
        for outfit, sprite in ((ORIGINAL_OUTFIT, a), (other, b)):
            p.portrait(sprite).parent.mkdir(parents=True)
            p.portrait(sprite).write_bytes(png)
            p.add_portrait_candidate(outfit, sprite)
            p.select_outfit_version(outfit, sprite)
        idle = p.assets_for(a, "idle_stand") / uuid4().hex
        idle.mkdir(parents=True)
        for i in range(1, 49):
            (idle / f"f{i:02}.png").write_bytes(png)
        write_json(idle / "generation.json", {"count": 48})
        p.select_motion("idle_stand", idle.name, a)
        self.assertTrue(pet.start(p))
        wardrobe = self.ui.wardrobe_page
        wardrobe.refresh(other)
        wardrobe.tabs.setCurrentIndex(1)
        player = wardrobe.player
        root = p.transform_dir(a, b)

        for count, interval in ((16, 70), (25, 70), (35, 50)):
            folder = root / uuid4().hex
            folder.mkdir(parents=True)
            paths = [folder / f"f{i:02}.png" for i in range(1, count+1)]
            for path in paths:
                path.write_bytes(png)
            write_json(root / "active.json", {"version": folder.name})
            self.assertEqual(p.transform_paths(a, b), paths)
            write_json(folder / "generation.json", {"count": count})
            for source, target, outfit, expected in ((a, b, other, paths), (b, a, ORIGINAL_OUTFIT, paths[::-1])):
                wardrobe.outfits.setCurrentIndex(wardrobe.outfits.findData(outfit))
                self.assertEqual(wardrobe.target_sprite(), target)
                self.assertEqual(wardrobe.source.findData(target), -1)
                wardrobe.source.setCurrentIndex(wardrobe.source.findData(source))
                wardrobe.change_pair()
                self.assertEqual(player.frames, expected)
                self.assertEqual(player.timer.interval(), interval)
                self.assertIn(f"{count} 帧 · {interval} 毫秒", wardrobe.transform_timing.text())
                player.play.click()
                for _ in range(count):
                    player.tick()
                self.assertFalse(player.timer.isActive())
                self.assertEqual(player.timeline.currentRow(), count-1)
                state = []

                def in_zoom():
                    large = player.enlarged
                    try:
                        large.play.click()
                        state.append((large.timeline.currentRow(), large.timer.interval()))
                        for _ in range(count):
                            large.tick()
                        state.append((large.timeline.currentRow(), large.timer.isActive()))
                    finally:
                        large.window().accept()

                QTimer.singleShot(0, in_zoom)
                player.zoom.click()
                self.assertEqual(state, [(0, interval), (count-1, False)])
                if source == a:
                    pet.frame = 10 if count == 16 else 32
                self.assertTrue(pet.switch_outfit(outfit))
                if source == a:
                    self.assertEqual(pet.mode, "idle")
                    pet.advance()
                self.assertEqual(pet.playing_frames, expected)
                self.assertEqual(pet.frame_timer.interval(), interval)
                for _ in range(count):
                    pet.advance()
                self.assertEqual(pet.sprite, target)
            if count == 25:
                write_json(folder / "generation.json", {"frame_ms": 50})
                self.assertFalse(p.transform_paths(a, b))
            if count == 35:
                write_json(folder / "generation.json", {})
                paths[-1].unlink()
                self.assertFalse(p.transform_paths(a, b))

    def test_home_switch_and_wardrobe_playback(self):
        ui = self.ui
        self.assertIsNone(ui.project)
        self.assertIsNone(ui.console)
        self.assertEqual(self.library.projects(), [])
        self.assertFalse(ui.windowIcon().isNull())
        self.assertTrue(ui.windowFlags() & Qt.FramelessWindowHint)
        a = self.add_pet("小岚")
        path = self.base / "source.png"
        path.write_bytes(render_fixture())
        ui.load_photo(str(path))
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            ui.portrait_page.submit.click()
            self.wait_job()
        ui.portrait_page.approve.click()
        ui.set_stage(0)
        wardrobe = ui.wardrobe_page
        with patch("portrait_pet.studio.ask_name", return_value=("春装", True)):
            wardrobe.add.click()
        self.assertFalse(wardrobe.portrait.submit.isEnabled())
        ui.load_photo(str(path))
        wardrobe.portrait.note.setPlainText("蓝色外套")
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            wardrobe.portrait.submit.click()
            self.wait_job()
        wardrobe.portrait.approve.click()
        outfit = a.outfit(wardrobe.selected_id())
        self.assertTrue(outfit.sprite)
        self.assertEqual(wardrobe.tabs.currentIndex(), 1)
        self.assertIn("先生成换装帧", wardrobe.pair_hint.text())
        self.assertFalse(wardrobe.next_motion.isVisible())
        wardrobe.transform_note.setPlainText("银白 轻柔")
        with patch("portrait_pet.workflow.generate") as generate, patch.object(ui, "check_provider") as provider:
            wardrobe.submit_transform.click()
            try:
                self.assertTrue(wardrobe.player.preview.spinner.isVisible())
                self.assertTrue(wardrobe.player.reverse_preview.spinner.isVisible())
                self.assertFalse(ui.notice.isVisible())
            finally:
                self.wait_job()
            provider.assert_not_called()
            generate.assert_not_called()
        self.assertFalse(wardrobe.player.preview.loading)
        self.assertTrue(wardrobe.next_motion.isVisible())
        frames = wardrobe.player.frames
        self.assertEqual(len(frames), TRANSFORM_COUNT)
        player = wardrobe.player
        self.assertEqual(player.reverse_frames, frames[::-1])
        self.assertEqual(len(player.decode_paths), len(frames))
        self.assertEqual(player.timer.interval(), 50)
        self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
        self.app.processEvents()
        player.play.click()
        for index in range(len(frames)):
            if index:
                player.tick()
            self.assertEqual(player.preview.pixmap.cacheKey(), player.pixmaps[index].cacheKey())
            self.assertEqual(player.reverse_preview.pixmap.cacheKey(), player.pixmaps[len(frames)-1-index].cacheKey())
        self.assertFalse(player.timer.isActive())
        player.timeline.setCurrentRow(5)
        self.assertEqual(player.reverse_preview.pixmap.cacheKey(), player.pixmaps[len(frames)-6].cacheKey())
        self.assertIn(f"{TRANSFORM_COUNT} 帧", wardrobe.transform_status.text())
        self.assertEqual(frames[0].read_bytes(), a.portrait(a.approved).read_bytes())
        self.assertEqual(frames[-1].read_bytes(), a.portrait(outfit.sprite).read_bytes())
        self.assertEqual(a.transform_paths(outfit.sprite, a.approved, allow_reverse=True), frames[::-1])
        wardrobe.next_motion.click()
        self.assertEqual(ui.stack.currentIndex(), 1)
        motion = ui.motion_page
        motion.tree.setCurrentItem(motion.items["wave"])
        motion.items["idle_stand"].setCheckState(0, Qt.Checked)
        with patch("portrait_pet.workflow.generate", side_effect=[idle_pair_fixture(), idle_pair_fixture(),
                                                                   pose_grid_fixture(3), pose_grid_fixture(3)]):
            motion.submit.click()
            self.wait_job()
        self.assertEqual(len(a.motion_paths("wave", outfit.sprite)), 16)
        self.assertEqual(len(a.motion_paths("wave", a.approved)), 16)
        self.assertNotEqual(wardrobe.player.frames, frames)
        frames = wardrobe.player.frames
        self.assertEqual(frames, a.transform_paths(a.approved, outfit.sprite, allow_reverse=True))
        self.assertEqual(frames[0].read_bytes(), a.motion_paths("idle_stand", a.approved)[0].read_bytes())
        self.assertEqual(frames[-1].read_bytes(), a.motion_paths("idle_stand", outfit.sprite)[0].read_bytes())

        ui.show_home()
        self.app.processEvents()
        def home_button(text):
            return next(b for b in ui.home.findChildren(QPushButton) if b.isVisible() and b.text() == text)
        home_button("部署到桌面").click()
        self.assertIs(ui.pet.project, a)
        self.assertEqual(ui.home.content.itemAt(0).widget().objectName(), "pinnedPet")
        self.assertTrue(ui.pet.switch_outfit(outfit.id))
        self.assertEqual(ui.pet.current, "outfit_change")
        self.assertEqual(ui.pet.playing_frames, frames)
        self.assertEqual(wardrobe.player.timer.interval(), ui.pet.frame_timer.interval())
        for _ in frames:
            ui.pet.advance()
        self.assertEqual(ui.pet.sprite, outfit.sprite)
        self.assertEqual(len(ui.pet.paths["wave"]), 16)
        ui.pet.set_scale(150)
        b = self.add_pet("阿森")
        ui.set_stage(2)
        self.assertFalse(ui.desktop_page.stop.isEnabled())
        ui.desktop_page.scale.setValue(77)
        self.assertEqual(ui.pet.scale, 150)
        # A pre-wardrobe project on disk contains only the approved portrait.
        legacy = b.portrait(a.approved)
        legacy.parent.mkdir(parents=True)
        shutil.copyfile(a.portrait(a.approved), legacy)
        b.data.update(approved=a.approved, portraits=[a.approved])
        b.save()
        self.assertEqual(Library(self.base).lookup(b.id).desktop_outfit().sprite, a.approved)
        ui.show_home()
        self.app.processEvents()
        home_button("切换到桌面").click()
        self.assertIs(ui.pet.project, b)
        self.assertEqual(ui.pet.scale, 150)
        self.assertEqual(self.library.settings["active_project"], b.id)
        ui.chrome.maximize.click()
        self.assertTrue(ui.isMaximized())
        ui.chrome.maximize.click()
        self.assertFalse(ui.isMaximized())
        self.assertFalse(ui.console.findChildren(QComboBox, "projectChooser"))
        self.assertFalse(ui.portrait_page.mark.testAttribute(Qt.WA_SetCursor))

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_windows_key_storage(self):
        ciphertext = encrypted_key("synthetic-key")
        self.assertNotIn("synthetic-key", ciphertext)
        self.assertEqual(load_key(ciphertext), "synthetic-key")

    def desktop_project(self):
        p = self.add_pet()
        sprite = uuid4().hex
        src = p.portrait(sprite)
        src.parent.mkdir(parents=True)
        src.write_bytes(render_fixture())
        p.data.update(approved=sprite, portraits=[sprite])
        p.save()
        self.ui.set_stage(2)
        return p

    def ready_wardrobe(self, count):
        project = self.library.create("小满")
        png = render_fixture()
        for index in range(count):
            outfit = ORIGINAL_OUTFIT if not index else project.create_outfit(f"春装 {index}")
            key = uuid4().hex
            path = project.portrait(key)
            path.parent.mkdir(parents=True)
            path.write_bytes(png)
            project.add_portrait_candidate(outfit, key)
            project.select_outfit_version(outfit, key)
        project.set_desktop_outfit(project.outfits()[-1].id)
        self.ui.enter_project(project)
        self.wait_open()
        return project

    def test_workspace_has_one_outfit_selection_and_separate_desktop_controls(self):
        ui = self.ui
        p = self.ready_wardrobe(3)
        first, middle, worn = p.outfits()
        w, page = ui.wardrobe_page, ui.motion_page
        self.assertIs(w.outfits, page.outfits)
        self.assertEqual(w.selected_id(), worn.id)
        self.assertEqual(ui.portrait_page.versions.currentData(), worn.sprite)
        self.assertTrue(w.outfit_tree.isVisible())
        self.assertTrue(self.pet.start(p))
        w.portrait.note.setPlainText("只给第三套换上白鞋")
        w.portrait.revise.setChecked(False)
        tree = w.outfit_tree
        target = tree.visualItemRect(w.outfit_rows[first.id]).center()
        target.setX(55)
        QTest.mouseMove(tree.viewport(), target)
        self.assertEqual(w.selected_id(), worn.id)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, Qt.NoModifier, target)
        self.assertEqual(w.selected_id(), first.id)
        self.assertEqual(w.portrait.note.toPlainText(), "")
        self.assertTrue(w.wear.isEnabled())
        QTest.keyClick(tree, Qt.Key_Down)
        self.assertEqual(w.selected_id(), middle.id)
        w.tabs.setCurrentIndex(1)
        self.assertTrue(w.outfit_tree.isVisible())
        self.assertEqual(w.source.count(), 2)
        self.assertEqual(w.source.findData(middle.sprite), -1)
        self.assertEqual(w.source.currentData(), worn.sprite)
        self.assertFalse(w.player.reverse_preview.pixmap.isNull())
        self.assertEqual(w.target_sprite(), middle.sprite)
        w.transform_note.setPlainText("银白 轻柔")
        before = p.meta.read_bytes()
        ui.set_stage(1)
        self.assertEqual(page.sprite, middle.sprite)
        page.outfits.setCurrentIndex(page.outfits.findData(worn.id))
        self.assertEqual(p.meta.read_bytes(), before)
        self.assertEqual(self.pet.outfit_id, worn.id)
        self.assertEqual(page.sprite, worn.sprite)
        ui.set_stage(0)
        self.assertIs(tree.currentItem(), w.outfit_rows[worn.id])
        self.assertEqual(w.portrait.note.toPlainText(), "只给第三套换上白鞋")
        self.assertFalse(w.portrait.revise.isChecked())
        w.source.setCurrentIndex(w.source.findData(middle.sprite))
        self.assertEqual(w.transform_note.toPlainText(), "银白 轻柔")
        QTest.mouseClick(w.outfit_buttons[first.id], Qt.LeftButton)
        self.assertNotIn(first, p.enabled_outfits())
        self.assertEqual(w.selected_id(), worn.id)
        self.assertEqual(self.pet.outfit_id, worn.id)

    def test_search_limits_group_selection_but_keeps_necessary_idles_and_existing_choices(self):
        self.ready_wardrobe(2)
        self.ui.set_stage(1)
        page = self.ui.motion_page
        page.items["idle_sit"].setCheckState(0, Qt.Checked)
        page.items["sit_chin"].setCheckState(0, Qt.Checked)
        search = page.collection.search
        search.setText(" 点头 ")
        self.assertFalse(page.items["nod"].isHidden())
        self.assertFalse(page.items["sit_nod"].isHidden())
        self.assertTrue(page.items["wave"].isHidden())
        self.assertEqual(page.group_buttons["站立动作"].text(), "选中匹配")
        page.group_buttons["站立动作"].click()
        self.assertEqual(set(page.selected_keys()), {"idle_stand", "idle_sit", "nod", "sit_chin"})
        self.assertIn("3 个隐藏项", page.batch_hint.text())
        self.assertIn("8 组", page.batch_hint.text())
        search.setText("不存在的动作")
        self.assertTrue(page.collection.empty.isVisible())
        QTest.keyClick(search, Qt.Key_Escape)
        self.assertFalse(page.collection.empty.isVisible())
        self.assertTrue(page.tree.isVisible())
        self.assertTrue(page.batch.isEnabled())
        page.clear_batch.click()
        self.assertFalse(page.selected_keys())
        self.assertFalse(page.batch.isVisible())
        self.ui.set_stage(0)
        w = self.ui.wardrobe_page
        w.collection.search.setText("原始")
        self.assertTrue(w.outfit_rows[w.selected_id()].isHidden())
        self.assertFalse(w.outfit_rows[ORIGINAL_OUTFIT].isHidden())
        self.assertIsNotNone(w.selected_id())
        w.collection.search.clear()
        self.assertFalse(w.outfit_rows[w.selected_id()].isHidden())

    def test_find_shortcut_and_pose_search_stay_on_the_current_page(self):
        self.ready_wardrobe(2)
        ui, w, page = self.ui, self.ui.wardrobe_page, self.ui.motion_page
        ui.activateWindow()
        self.app.processEvents()
        for index, editor in ((0, w), (1, page)):
            ui.set_stage(index)
            self.app.processEvents()
            QTest.keyClick(ui, Qt.Key_F, Qt.ControlModifier)
            self.assertIs(self.app.focusWidget(), editor.collection.search)
        for query, key in (("坐姿比心", "sit_heart"), ("站姿 点头", "nod"), ("起立", "sit2stand")):
            page.collection.search.setText(query)
            self.assertEqual([k for k, item in page.items.items() if not item.isHidden()], [key])
            self.assertEqual(page.key, "idle_stand")
        QTest.keyClick(page.collection.search, Qt.Key_Return)
        self.assertEqual(page.key, "sit2stand")
        self.assertFalse(page.selected_keys())
        QTest.keyClick(page.tree, Qt.Key_Escape)
        self.assertTrue(all(not item.isHidden() for item in page.items.values()))
        self.assertEqual(w.collection.search.text(), "")

    def test_long_review_error_expands_in_place_and_can_be_dismissed(self):
        self.ready_wardrobe(1)
        ui = self.ui
        ui.resize(1020, 690)
        message = "本次动作审核未通过，已保留原版本。\n" + "逐帧检查意见。" * 120
        ui.status(message, True)
        self.app.processEvents()
        self.assertTrue(ui.details_button.isVisible())
        self.assertLess(ui.notice.height(), 90)
        self.assertFalse(ui.error_details.isVisible())
        ui.details_button.click()
        self.assertTrue(ui.error_details.isVisible())
        self.assertEqual(ui.error_details.toPlainText(), message)
        self.assertIs(ui.error_details.window(), ui)
        self.assertTrue(ui.error_details.isReadOnly())
        ui.status("已保存")
        self.assertFalse(ui.notice.isVisible())
        ui.status("发生错误", True)
        self.assertFalse(ui.error_details.isVisible())
        self.assertFalse(ui.details_button.isVisible())
        next(b for b in ui.notice.findChildren(QPushButton) if b.text() == "关闭").click()
        self.assertFalse(ui.notice.isVisible())

    def test_version_preview_keeps_unsubmitted_portrait_notes_local_to_each_version(self):
        p = self.ready_wardrobe(2)
        w = self.ui.wardrobe_page
        panel = w.portrait
        first, worn = p.outfits()
        alt = uuid4().hex
        p.portrait(alt).parent.mkdir(parents=True)
        shutil.copyfile(p.portrait(worn.sprite), p.portrait(alt))
        write_json(p.portrait(alt).with_name("generation.json"), {"note": "浅色外套"})
        p.add_portrait_candidate(worn.id, alt)
        panel.refresh_versions(alt)
        before = p.meta.read_bytes()
        self.assertEqual(panel.note.toPlainText(), "浅色外套")
        panel.note.setPlainText("改成米白色")
        panel.versions.setCurrentIndex(panel.versions.findData(worn.sprite))
        self.assertFalse(panel.approve.isVisible())
        self.assertEqual(panel.note.toPlainText(), "")
        panel.note.setPlainText("保留原色")
        w.outfits.setCurrentIndex(w.outfits.findData(first.id))
        self.assertEqual(panel.note.toPlainText(), "")
        w.outfits.setCurrentIndex(w.outfits.findData(worn.id))
        self.assertEqual(panel.note.toPlainText(), "保留原色")
        panel.versions.setCurrentIndex(panel.versions.findData(alt))
        self.assertTrue(panel.approve.isEnabled())
        self.assertEqual(panel.note.toPlainText(), "改成米白色")
        self.assertEqual(p.meta.read_bytes(), before)
        self.assertEqual(p.desktop_outfit(), worn)
        self.assertEqual(p.portrait_info(alt)["note"], "浅色外套")

    def test_browsing_actions_avoids_full_rescans_and_defers_reading_the_reference_photo(self):
        p = self.ready_wardrobe(3)
        ui, w, page = self.ui, self.ui.wardrobe_page, self.ui.motion_page
        shutil.copyfile(p.portrait(p.approved), p.photo_paths(ORIGINAL_OUTFIT)[0])
        ui.set_stage(1)
        with patch.object(p, "motion_counts", wraps=p.motion_counts) as scan:
            for key in ("nod", "sit_nod", "wave"):
                page.tree.setCurrentItem(page.items[key])
                self.assertEqual(page.key, key)
            scan.assert_not_called()
            page.outfits.setCurrentIndex(0)
            self.assertTrue(all(args.args[0] == p.approved for args in scan.call_args_list))
        self.assertTrue(w.portrait.source.pixmap.isNull())
        ui.set_stage(0)
        self.assertFalse(w.portrait.source.pixmap.isNull())
        self.assertEqual(w.portrait.upload.text(), "更换照片")
        self.assertEqual(w.portrait.versions.currentData(), p.approved)

    def test_sitting_version_previews_warn_before_dependent_actions_are_reset(self):
        p = self.ready_wardrobe(1)

        def clip(key):
            version = uuid4().hex
            directory = p.assets_for(p.approved, key) / version
            directory.mkdir(parents=True)
            for i in range(MOTION_BY_KEY[key].count):
                shutil.copyfile(p.portrait(p.approved), directory / f"f{i + 1:02}.png")
            write_json(directory / "generation.json", {"pose_standard": "side-left"})
            return version

        p.select_motion("idle_sit", clip("idle_sit"))
        p.select_motion("sit_nod", clip("sit_nod"))
        candidate = clip("idle_sit")
        before = p.meta.read_bytes()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        page.tree.setCurrentItem(page.items["idle_sit"])
        page.actions.setCurrentIndex(page.actions.findData(candidate))
        self.assertTrue(page.version_warning.isVisible())
        self.assertIn("1 个关联动作", page.version_warning.text())
        self.assertEqual(p.meta.read_bytes(), before)
        self.assertTrue(p.motion_paths("sit_nod"))
        page.approve.click()
        self.assertFalse(page.version_warning.isVisible())
        self.assertFalse(p.motion_paths("sit_nod"))
        self.assertEqual(page.play_buttons["sit_nod"].text(), "待同步")
        self.assertEqual(len(p.motion_versions("sit_nod")), 1)
        self.assertEqual(p.motion_paths("idle_sit")[0].parent.name, candidate)

    def test_workflow_pages_fit_small_windows_with_long_names_in_both_themes(self):
        ui = self.ui
        p = self.ready_wardrobe(7)
        p.rename("海边度假时穿的蓝色外套" * 2, outfit_id=p.desktop_outfit().id)
        ui.wardrobe_page.rename_current()
        ui.resize(1020, 690)
        for _ in range(2):
            for index, tab in ((0, 0), (0, 1), (1, None), (2, None)):
                ui.set_stage(index)
                if tab is not None:
                    ui.wardrobe_page.tabs.setCurrentIndex(tab)
                self.app.processEvents()
                area = ui.stack.currentWidget()
                self.assertEqual(area.horizontalScrollBar().maximum(), 0, (index, tab, ui.dark))
                self.assertEqual(area.verticalScrollBar().maximum(), 0, (index, tab, ui.dark))
                self.assertEqual(ui.width(), 1020)
                self.assertEqual(ui.height(), 690)
            ui.toggle_theme()

    def test_empty_pages_link_back_to_the_next_useful_step(self):
        p = self.add_pet()
        ui, w = self.ui, self.ui.wardrobe_page
        with patch("portrait_pet.studio.QFileDialog.getOpenFileName", return_value=("", "")) as opened:
            QTest.mouseClick(w.portrait.source, Qt.LeftButton)
            opened.assert_called_once()
        ui.set_stage(1)
        self.assertFalse(ui.motion_page.prompt.isVisible())
        ui.motion_page.go_wardrobe.click()
        self.assertEqual(ui.stack.currentIndex(), 0)
        self.assertEqual(w.tabs.currentIndex(), 0)
        w.tabs.setCurrentIndex(1)
        self.assertTrue(w.setup_pair.isVisible())
        self.assertFalse(w.prompt.isVisible())
        w.setup_pair.click()
        self.assertEqual(w.tabs.currentIndex(), 0)
        ui.set_stage(2)
        self.assertTrue(ui.desktop_page.go_wardrobe.isVisible())
        self.assertFalse(ui.desktop_page.start.isVisible())
        ui.desktop_page.go_wardrobe.click()
        self.assertEqual(ui.stack.currentIndex(), 0)
        self.assertFalse(p.approved)

    def test_prompt_limit_is_visible_and_blocks_requests_in_all_editors(self):
        p = self.ready_wardrobe(2)
        ui = self.ui
        for page, field, submit in (
                (0, ui.portrait_page.note, ui.portrait_page.submit),
                (0, ui.wardrobe_page.transform_note, ui.wardrobe_page.submit_transform),
                (1, ui.motion_page.note, ui.motion_page.submit)):
            ui.set_stage(page)
            if page == 0:
                ui.wardrobe_page.tabs.setCurrentIndex(int(field is ui.wardrobe_page.transform_note))
            field.setPlainText("轻" * 301)
            self.assertFalse(submit.isEnabled())
            self.assertIn("超出 1 字", field.parentWidget().count.text())
            with patch.object(ui, "start_job") as start:
                submit.click()
                start.assert_not_called()
            field.setPlainText("轻" * 300)
            self.assertTrue(submit.isEnabled())
            self.assertEqual(field.parentWidget().count.text(), "300 / 300")
        self.assertFalse(p.motion_notes())

    def test_deployment_preview_uses_live_appearance_and_links_to_the_deployed_outfit(self):
        p = self.ready_wardrobe(2)
        ui = self.ui
        ui.wardrobe_page.outfits.setCurrentIndex(0)
        ui.set_stage(2)
        d = ui.desktop_page
        d.start.click()
        self.assertTrue(d.stop.isVisible())
        d.scale.setValue(80)
        d.opacity.setValue(74)
        self.assertEqual(d.preview.art_opacity, .74)
        self.assertEqual(self.pet.opacity, 74)
        width = d.preview.target.width()
        d.scale.setValue(160)
        self.assertAlmostEqual(d.preview.target.width(), width * 2, delta=2)
        self.assertFalse(d.steps["posture"][1].isEnabled())
        self.assertTrue(d.steps["outfit"][1].isEnabled())
        before = d.intervals["outfit"].value()
        d.steps["outfit"][1].click()
        self.assertEqual(p.mean_interval("outfit"), before + 1)
        d.edit_motions.click()
        self.assertIs(ui.stack.currentWidget().widget(), ui.motion_page)
        self.assertEqual(ui.motion_page.sprite, self.pet.sprite)

    def test_wardrobe_deployment_filters_tray_timers_and_restored_choice(self):
        p = self.desktop_project()
        o = p.create_outfit("花裙")
        b = uuid4().hex
        p.portrait(b).parent.mkdir(parents=True)
        shutil.copyfile(p.portrait(p.approved), p.portrait(b))
        p.add_portrait_candidate(o, b)
        p.select_outfit_version(o, b)
        self.ui.desktop_page.start.click()
        self.ui.set_stage(0)
        w = self.ui.wardrobe_page
        w.refresh(o)
        w.tabs.setCurrentIndex(1)
        w.outfit_buttons[ORIGINAL_OUTFIT].click()
        self.assertEqual(self.pet.sprite, b)
        self.assertFalse(self.pet.outfit_timer.isActive())
        self.assertFalse(self.pet.switch_outfit(ORIGINAL_OUTFIT))
        self.assertFalse(w.outfit_buttons[o].isEnabled())
        with self.assertRaises(ValueError):
            p.set_outfit_enabled(o, False)
        with self.assertRaises(ValueError):
            p.set_desktop_outfit(ORIGINAL_OUTFIT)
        saved = Library(self.base).lookup(p.id)
        self.assertEqual(saved.desktop_outfit().id, o)
        self.assertEqual(saved.enabled_outfits(), [saved.outfit(o)])
        menu = QMenu()
        self.pet.populate_menu(menu)
        self.assertFalse(any(m.title() == "切换服装" for m in menu.findChildren(QMenu)))
        w.select_row(w.outfit_rows[ORIGINAL_OUTFIT], 0)
        self.assertEqual(w.selected_id(), ORIGINAL_OUTFIT)
        self.assertFalse(w.wear.isEnabled())
        self.assertEqual(w.source.count(), 1)
        self.assertEqual(w.source.currentData(), b)
        self.assertEqual(w.target_sprite(), p.approved)
        self.ui.set_stage(2)
        self.assertFalse(self.ui.desktop_page.intervals["outfit"].isEnabled())
        self.ui.set_stage(0)
        w.outfit_buttons[ORIGINAL_OUTFIT].click()
        self.assertTrue(w.wear.isEnabled())
        self.assertEqual(len(p.enabled_outfits()), 2)
        self.assertTrue(self.pet.outfit_timer.isActive())

    def test_motion_queue_preserves_parallel_progress_for_each_action(self):
        p = self.desktop_project()
        self.ui.set_stage(1)
        page = self.ui.motion_page
        keys = ["heart", "wave", "nod"]
        page.queue_motions({key: {p.approved} for key in keys})
        for key in keys:
            page.motion_started(key, p.approved)
        for key in keys:
            self.assertEqual(page.items[key].data(0, Qt.AccessibleDescriptionRole), "正在生成")
            self.assertFalse(page.items[key].icon(0).isNull())
            page.tree.setCurrentItem(page.items[key])
            self.assertTrue(page.player.preview.spinner.isVisible())
        page.motion_saved("heart")
        self.assertEqual(set(page.active_jobs), set(keys[1:]))
        self.assertTrue(page.spinner_timer.isActive())
        page.clear_queue()
        self.assertFalse(page.spinner_timer.isActive())

    def test_desktop_settings_survive_close_tray_changes_and_cold_start(self):
        p = self.desktop_project()
        page, pet = self.ui.desktop_page, self.pet
        page.start.click()
        pet.move(75, 83)
        page.scale.setValue(80)
        page.opacity.setValue(75)
        page.save.click()
        self.ui.close()
        self.assertFalse(self.ui.isVisible())

        menu = QMenu()
        pet.populate_menu(menu)
        for title, value in (("大小", 122), ("透明度", 64)):
            sub = next(m for m in menu.findChildren(QMenu) if m.title() == title)
            sub.actions()[0].defaultWidget().slider.setValue(value)
        next(a for a in menu.actions() if a.text() == "窗口穿透").trigger()
        self.ui.open()
        self.assertEqual((page.scale.value(), page.opacity.value(), page.through.isChecked()), (122, 64, True))
        page.start.click()
        self.ui.close()  # Leave before slider autosave has a chance to run.
        saved = Library(self.base)
        self.assertEqual(saved.settings["pet_defaults"], dict(scale=122, opacity=64, through=True, x=75, y=83))
        self.assertEqual(saved.settings["active_project"], p.id)
        pet.stop()
        restored = DesktopPet(saved, lambda: None)
        try:
            self.assertTrue(restored.start(saved.lookup(saved.settings["active_project"])))
            self.app.processEvents()
            self.assertEqual((restored.x(), restored.y(), restored.width(), restored.height()), (75, 83, 292, 292))
            self.assertEqual((restored.scale, restored.opacity, restored.through), (122, 64, True))
            self.assertTrue(restored.windowHandle().flags() & Qt.WindowTransparentForInput)
            if not self.app.platformName().startswith("wayland"):
                self.assertAlmostEqual(restored.windowOpacity(), .64, delta=.01)
            restored.tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        finally:
            restored.stop()
            restored.deleteLater()
        self.assertFalse(Library(self.base).settings["pet_defaults"]["through"])

    def test_desktop_autosave_before_deploy_stop_and_explicit_clear(self):
        self.library.set("pet_defaults", dict(scale=70, opacity=89, x=50, y=68, through=False))
        self.desktop_project()
        page, pet = self.ui.desktop_page, self.pet
        page.scale.setValue(105)
        page.opacity.setValue(57)
        page.through.setChecked(True)
        self.ui.set_stage(0)
        self.ui.set_stage(2)
        page.start.click()
        self.assertEqual((pet.scale, pet.opacity, pet.through, pet.x(), pet.y()), (105, 57, True, 50, 68))
        with patch.object(self.library, "set", wraps=self.library.set) as write:
            for value in range(110, 135):
                page.scale.setValue(value)
            write.assert_not_called()
            QTest.qWait(410)
            write.assert_called_once_with("pet_defaults", dict(scale=134, opacity=57, x=50, y=68, through=True))
        page.opacity.setValue(71)
        page.stop.click()
        self.assertIsNone(Library(self.base).settings["active_project"])
        self.assertEqual(Library(self.base).settings["pet_defaults"]["opacity"], 71)
        page.start.click()
        self.assertEqual((pet.scale, pet.opacity, pet.through), (134, 71, True))
        pet.set_opacity(61)
        menu = QMenu()
        pet.populate_menu(menu)
        next(a for a in menu.actions() if a.text() == "清除已保存的设置").trigger()
        page.stop.click()
        self.assertEqual(Library(self.base).settings["pet_defaults"], {})
        page.start.click()
        self.assertEqual((pet.scale, pet.opacity, pet.through), (100, 100, False))
        self.assertFalse(pet.windowFlags() & Qt.WindowTransparentForInput)

    def test_desktop_defaults_recover_from_invalid_state_and_write_failure(self):
        self.library.set("pet_defaults", {"scale": None, "opacity": 3, "through": "false", "x": 2**42, "y": 10})
        self.desktop_project()
        page, pet = self.ui.desktop_page, self.pet
        page.start.click()
        self.assertEqual((pet.scale, pet.opacity, pet.through), (100, 30, False))
        pet.set_opacity(64)
        with patch("portrait_pet.store.write_json", side_effect=OSError("disk full")):
            page.save.click()
        self.assertIn("无法保存", self.ui.status_text.text())
        self.assertEqual(self.library.settings["pet_defaults"]["opacity"], 3)
        page.save.click()
        self.assertEqual(Library(self.base).settings["pet_defaults"]["opacity"], 64)

    def test_desktop_intervals_sliders_and_tray_lifecycle(self):
        p, ui, pet = self.desktop_project(), self.ui, self.pet
        sprite, src = p.approved, p.portrait(p.approved)
        page = ui.desktop_page
        self.assertFalse(page.intervals["posture"].isEnabled())
        self.assertFalse(page.intervals["outfit"].isEnabled())
        self.assertTrue(page.intervals["action"].isEnabled())
        page.intervals["action"].setValue(17)
        page.scale.setValue(113)
        page.opacity.setValue(61)
        page.start.click()
        self.assertFalse(p.other_outfits(ORIGINAL_OUTFIT, uuid4().hex))
        self.assertEqual((pet.scale, pet.opacity), (113, 61))
        self.assertFalse(any(timer.isActive() for timer in pet.timers.values()))

        for key in ("jump", "idle_sit"):
            version = uuid4().hex
            folder = p.assets_for(sprite, key) / version
            folder.mkdir(parents=True)
            for index in range(1, MOTION_BY_KEY[key].count + 1):
                shutil.copyfile(src, folder / f"f{index:02}.png")
            write_json(folder / "generation.json", {"count": MOTION_BY_KEY[key].count})
            p.select_motion(key, version)
        other = p.create_outfit("外套")
        variant = uuid4().hex
        dest = p.portrait(variant)
        dest.parent.mkdir(parents=True)
        shutil.copyfile(src, dest)
        p.add_portrait_candidate(other, variant)
        p.select_outfit_version(other, variant)
        pet.refresh_assets()
        page.refresh()
        for field in page.intervals.values():
            self.assertTrue(field.isEnabled())
        with patch("portrait_pet.pet.random.randint", side_effect=lambda lo, hi: hi) as draw:
            page.intervals["posture"].setValue(6)
            draw.assert_called_with(4800, 7200)
            self.assertEqual(pet.switch_timer.interval(), 7200)
        with patch("portrait_pet.pet.random.randint", side_effect=lambda lo, hi: lo):
            page.intervals["outfit"].setValue(8)
            self.assertEqual(pet.outfit_timer.interval(), 6400)
        restored = Library(self.base).lookup(p.id)
        self.assertEqual([restored.mean_interval(k) for k in ("action", "posture", "outfit")], [17, 6, 8])

        # A due wardrobe change waits for the gesture even without a transform atlas.
        pet.play_action("jump")
        pet.random_outfit()
        self.assertEqual(pet.outfit_id, ORIGINAL_OUTFIT)
        for _ in range(16):
            pet.advance()
        self.assertEqual(pet.outfit_id, other)
        self.assertFalse(page.intervals["posture"].isEnabled())
        self.assertFalse(pet.switch_timer.isActive())
        self.assertTrue(pet.outfit_timer.isActive())
        pet.random_outfit()
        self.assertEqual(pet.outfit_id, ORIGINAL_OUTFIT)
        self.assertTrue(pet.switch_timer.isActive())

        menu = QMenu()
        pet.populate_menu(menu)
        for title, value in (("大小", 138), ("透明度", 82)):
            submenu = next(child for child in menu.findChildren(QMenu) if child.title() == title)
            submenu.actions()[0].defaultWidget().slider.setValue(value)
        self.assertEqual((pet.scale, pet.opacity), (138, 82))
        self.assertEqual((page.scale.value(), page.opacity.value()), (138, 82))

        ui.chrome.close_button.click()
        self.assertFalse(ui.isVisible())
        self.assertTrue(pet.isVisible() and pet.tray.isVisible())
        self.assertTrue(pet.frame_timer.isActive())
        pet.open_studio = ui.open
        pet.tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        self.assertTrue(ui.isVisible())
        self.assertFalse(ui.isMinimized())
        pet.stop()
        self.assertFalse(any(timer.isActive() for timer in pet.timers.values()))

    def test_missing_frame_count_does_not_truncate_longer_versions(self):
        p = self.add_pet()
        sprite, version = uuid4().hex, uuid4().hex
        for key, count, interval in (("wave", 32, 45), ("sit2stand", 40, 40)):
            folder = p.assets_for(sprite, key) / version
            folder.mkdir(parents=True)
            write_json(folder / "generation.json", {})
            p.select_motion(key, version, sprite)
            for i in range(1, count + 1):
                (folder / f"f{i:02}.png").touch()
            self.assertEqual(len(p.motion_paths(key, sprite)), count)
            (folder / f"f{count:02}.png").unlink()
            self.assertFalse(p.motion_paths(key, sprite))
            for i in range(17, count):
                (folder / f"f{i:02}.png").unlink()
            self.assertEqual(len(p.motion_paths(key, sprite)), 16)
            write_json(folder / "generation.json", {"frame_ms": interval})
            self.assertFalse(p.motion_paths(key, sprite))

    def test_switch_legacy_gesture_timing_in_preview_and_on_desktop(self):
        p, ui, pet = self.add_pet(), self.ui, self.pet
        sprite = uuid4().hex
        portrait = p.portrait(sprite)
        portrait.parent.mkdir(parents=True)
        png = render_fixture()
        portrait.write_bytes(png)
        p.data.update(approved=sprite, portraits=[sprite])
        p.save()

        def clip(key, count, *, missing_last=False):
            folder = p.assets_for(sprite, key) / uuid4().hex
            folder.mkdir(parents=True)
            for i in range(1, count + 1 - int(missing_last)):
                (folder / f"f{i:02}.png").write_bytes(png)
            write_json(folder / "generation.json", {"count": count, "note": f"{key} {count}"})
            return folder.name

        p.select_motion("idle_sit", clip("idle_sit", 48))
        timings = {"wave": 45, "stretch": 60, "sit_doze": 80, "sit_rock": 60}
        versions = {key: {count: clip(key, count) for count in (32, 16)} for key in timings}
        for key in timings:
            p.select_motion(key, versions[key][16])
        partial = clip("sit_rock", 32, missing_last=True)
        ui.set_stage(1)
        page = ui.motion_page
        self.assertTrue(pet.start(p))
        for key, old_interval in timings.items():
            if key.startswith("sit_") and pet.state == "stand":
                pet.switch_posture()
            page.tree.setCurrentItem(page.items[key])
            for count, interval in ((32, old_interval), (16, 90)):
                version = versions[key][count]
                before = p.meta.read_bytes()
                deployed = pet.paths[key]
                page.actions.setCurrentIndex(page.actions.findData(version))
                self.assertEqual(page.player.timeline.count(), count)
                self.assertEqual(page.player.timer.interval(), interval)
                self.assertIn(f"{count} 帧", page.motion_badge.text())
                self.assertEqual(before, p.meta.read_bytes())
                self.assertEqual(pet.paths[key], deployed)
                self.assertTrue(page.approve.isVisible() and page.approve.isEnabled())
                page.approve.click()
                self.assertFalse(page.approve.isVisible())
                self.assertEqual(page.counts[key], count)
                self.assertEqual(page.note.toPlainText(), f"{key} {count}")
                pet.play_action(key)
                self.assertEqual(pet.current, key)
                self.assertEqual(pet.frame_timer.interval(), interval)
                self.assertEqual(len(pet.playing_frames), count)
                for _ in range(count):
                    pet.advance()
                self.assertEqual(pet.mode, "idle")

        page.actions.setCurrentIndex(page.actions.findData(partial))
        self.assertIn("不完整", ui.status_text.text())
        self.assertEqual(page.actions.currentData(), versions["sit_rock"][16])
        self.assertEqual(len(pet.paths["sit_rock"]), 16)
        self.assertEqual(len(Library(self.base).lookup(p.id).motion_paths("sit_rock")), 16)

    def test_playback_waits_for_slow_reads_but_not_failed_reads(self):
        from portrait_pet.player import FrameDecoder
        pet = self.pet
        pet.project = self.add_pet()
        self.ui.set_stage(1)
        player = self.ui.motion_page.player
        valid = self.base / "first.png"
        valid.write_bytes(render_fixture())
        decode = FrameDecoder.decode
        for fail in (False, True):
            ready = threading.Event()

            def delayed(job, progress, cancelled):
                ready.wait(3)
                if fail:
                    raise RuntimeError("模拟解码失败")
                return decode(job, progress, cancelled)

            paths = [valid, self.base / f"missing-{fail}.png", valid]
            with patch.object(FrameDecoder, "decode", delayed):
                try:
                    player.set_frames(paths, hold_last=True)
                    player.timer.setInterval(10000)
                    player.toggle_play()
                    pet.paths["stand2sit"] = paths
                    pet.set_sequence("stand2sit", "transition")
                    pet.frame_timer.setInterval(10000)
                    player.timer.timeout.emit()
                    pet.frame_timer.timeout.emit()
                    self.assertEqual((player.timeline.currentRow(), pet.frame), (0, 0))
                finally:
                    ready.set()
                self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
                self.app.processEvents()
                self.assertIsNone(player.thumbnail_job)
                self.assertIsNone(pet.frame_job)
                player.timer.timeout.emit()
                pet.frame_timer.timeout.emit()
                self.assertEqual((player.timeline.currentRow(), pet.frame), (1, 1))

    def test_posture_preloads_and_plays_once_in_both_preview_sizes(self):
        p, pet = self.add_pet(), self.pet
        sprite = uuid4().hex
        png = render_fixture()
        portrait = p.portrait(sprite)
        portrait.parent.mkdir(parents=True)
        portrait.write_bytes(png)
        p.data.update(approved=sprite, portraits=[sprite])
        p.save()
        for key in ("idle_stand", "idle_sit", "stand2sit", "sit2stand"):
            clip = p.assets_for(sprite, key) / uuid4().hex
            clip.mkdir(parents=True)
            count = MOTION_BY_KEY[key].count
            for i in range(1, count + 1):
                (clip / f"f{i:02}.png").write_bytes(png)
            write_json(clip / "generation.json", {"count": count})
            p.select_motion(key, clip.name)
        self.ui.set_stage(1)
        page = self.ui.motion_page
        player = page.player
        self.assertTrue(pet.start(p))
        for key in ("stand2sit", "sit2stand"):
            page.tree.setCurrentItem(page.items[key])
            pet.switch_posture()
            self.assertEqual(pet.current, key)
            self.assertEqual(player.timer.interval(), 45)
            self.assertEqual(pet.frame_timer.interval(), 45)
            pet.frame_timer.stop()
            # Supersede an in-flight resize and ensure the old job cannot
            # repopulate the cache with a different device-pixel size.
            pet.set_scale(105)
            pet.set_scale(115)
            self.assertTrue(QThreadPool.globalInstance().waitForDone(5000))
            self.app.processEvents()
            self.assertEqual(set(player.pixmaps), set(range(32)))
            self.assertTrue(set(pet.playing_frames).issubset(pet.pixmaps))
            for pixmap in pet.pixmaps.values():
                self.assertEqual(pixmap.width(), round(pet.width() * pet.devicePixelRatioF()))
            self.assertIn("最后一帧", player.play.toolTip())
            player.play.click()
            for i in range(1, 32):
                player.tick()
                self.assertEqual(player.timeline.currentRow(), i)
            self.assertFalse(player.timer.isActive())
            result = []

            def in_zoom():
                large = player.enlarged
                try:
                    result.append((large.timeline.currentRow(), large.timer.interval()))
                    large.play.click()
                    result.append(large.timeline.currentRow())
                    for _ in range(32):
                        large.tick()
                    result.append((large.timeline.currentRow(), large.timer.isActive()))
                finally:
                    large.window().accept()

            QTimer.singleShot(0, in_zoom)
            player.zoom.click()
            self.assertEqual(result, [(31, 45), 0, (31, False)])
            self.assertEqual(player.timeline.currentRow(), 31)
            player.play.click()
            self.assertEqual(player.timeline.currentRow(), 0)
            player.pause()
            for _ in range(32):
                pet.advance()
            self.assertEqual(pet.mode, "idle")

    def test_sitting_and_queued_posture_transition(self):
        p, ui = self.add_pet(), self.ui
        path = self.base / "source.png"
        path.write_bytes(render_fixture())
        ui.load_photo(str(path))
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            ui.portrait_page.submit.click()
            self.wait_job()
        ui.portrait_page.approve.click()
        page = ui.motion_page
        page.tree.setCurrentItem(page.items["jump"])
        page.items["idle_sit"].setCheckState(0, Qt.Checked)
        page.items["idle_stand"].setCheckState(0, Qt.Checked)
        page.items["stand2sit"].setCheckState(0, Qt.Checked)
        page.items["idle_sit"].setCheckState(0, Qt.Unchecked)
        self.assertEqual(page.selected_keys(), ["idle_stand"])
        with patch("portrait_pet.workflow.generate", side_effect=[idle_pair_fixture(), pose_grid_fixture(3)]):
            page.submit.click()
            self.wait_job()
        clip = p.motion_paths("jump")[0].parent
        for key, count in (("idle_sit", 48), ("stand2sit", 40), ("sit2stand", 16)):
            path = p.assets_for(p.approved, key) / clip.name
            path.parent.mkdir(parents=True)
            shutil.copytree(clip, path)
            write_json(path / "generation.json", {"count": count})
            for index in range(17, count + 1):
                shutil.copyfile(path / "f01.png", path / f"f{index:02}.png")
            p.select_motion(key, clip.name)
        self.assertTrue(self.pet.start(p))
        self.assertEqual(self.pet.frame_timer.interval(), IDLE_FRAME_MS)
        self.assertEqual(page.player.timer.interval(), FRAME_MS)
        self.pet.play_action("jump")
        self.assertEqual(self.pet.frame_timer.interval(), FRAME_MS)
        self.pet.auto_switch()
        self.assertTrue(self.pet.pending)
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.current, "stand2sit")
        self.assertEqual(self.pet.frame_timer.interval(), 40)
        page.tree.setCurrentItem(page.items["stand2sit"])
        self.assertEqual(page.player.timer.interval(), 40)
        page.player.toggle_play()
        for i in range(1, 40):
            page.player.tick()
            self.assertEqual(page.player.timeline.currentRow(), i)
        self.assertFalse(page.player.timer.isActive())
        for _ in range(40):
            self.pet.advance()
        self.assertEqual(self.pet.current, "idle_sit")
        page.tree.setCurrentItem(page.items["idle_sit"])
        self.assertEqual(page.player.timer.interval(), IDLE_FRAME_MS)
        self.assertEqual(self.pet.frame_timer.interval(), page.player.timer.interval())
        self.assertEqual(len(self.pet.paths[self.pet.current]), 48)
        self.pet.switch_posture()
        self.assertEqual(self.pet.frame_timer.interval(), FRAME_MS)
        page.tree.setCurrentItem(page.items["sit2stand"])
        self.assertEqual(page.player.timer.interval(), FRAME_MS)
        self.assertEqual(page.player.timeline.count(), 16)
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.current, "idle_stand")
        self.assertEqual(self.pet.frame_timer.interval(), IDLE_FRAME_MS)
        page.play_buttons["stand2sit"].click()
        self.pet.switch_posture()
        self.assertEqual(self.pet.current, "idle_sit")
        page.play_buttons["idle_sit"].click()
        self.assertEqual(self.pet.current, "idle_stand")
        self.assertFalse(self.pet.switch_timer.isActive())
        page.play_buttons["idle_stand"].click()
        self.assertEqual(self.pet.playing_frames, [p.portrait(p.approved)])
        self.assertFalse(p.playback_enabled(uuid4().hex, "idle_stand"))


if __name__ == "__main__":
    unittest.main()
