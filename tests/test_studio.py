import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from portrait_pet.credentials import encrypted_key, load_key
from portrait_pet.pet import DesktopPet
from portrait_pet.seedream import Provider
from portrait_pet.store import Library
from portrait_pet.studio import Studio
from test_pipeline import render_fixture


class StudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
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
        for widget in (self.ui, self.pet):
            widget.deleteLater()
        self.app.processEvents()

    def wait_job(self):
        if self.ui.busy:
            loop = QEventLoop()
            self.ui.thread.finished.connect(loop.quit)
            QTimer.singleShot(15_000, loop, loop.quit)
            loop.exec()
        self.assertFalse(self.ui.busy, "generation thread did not finish")

    def test_user_flow_with_mocked_images(self):
        p, ui = self.ui.project, self.ui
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
        ui.portrait_page.approve.click()
        self.assertTrue(p.approved)
        self.assertEqual(ui.stack.currentIndex(), 1)
        page = ui.motion_page
        page.tree.setCurrentItem(page.items["jump"])
        with patch("portrait_pet.workflow.generate", return_value=render_fixture(4)):
            page.submit.click()
            self.wait_job()
        self.assertEqual(page.timeline.count(), 16)
        page.next.click()
        self.assertEqual(page.timeline.currentRow(), 1)
        page.play.click()
        self.assertTrue(page.timer.isActive())
        playback = QEventLoop()
        page.timer.timeout.connect(playback.quit)
        QTimer.singleShot(2500, playback, playback.quit)
        playback.exec()
        self.assertEqual(page.timeline.currentRow(), 2)
        ui.set_stage(2)
        self.assertFalse(page.timer.isActive())
        ui.desktop_page.start.click()
        self.assertTrue(self.pet.isVisible())
        self.assertTrue(self.pet.tray.isVisible())
        self.assertTrue(self.pet.windowFlags() & Qt.Tool)
        self.assertTrue(self.pet.windowFlags() & Qt.WindowStaysOnTopHint)
        ui.desktop_page.scale.setCurrentIndex(ui.desktop_page.scale.findData(150))
        ui.desktop_page.opacity.setCurrentIndex(ui.desktop_page.opacity.findData(70))
        ui.desktop_page.through.setChecked(True)
        self.assertEqual(self.pet.width(), 360)
        self.assertAlmostEqual(self.pet.windowOpacity(), 0.70, delta=0.02)
        self.assertTrue(self.pet.windowFlags() & Qt.WindowTransparentForInput)
        self.pet.tray_activated(QSystemTrayIcon.ActivationReason.DoubleClick)
        self.assertFalse(self.pet.windowFlags() & Qt.WindowTransparentForInput)
        ui.desktop_page.save.click()
        self.assertEqual(self.library.settings["pet_defaults"]["scale"], 150)
        self.pet.play_action("jump")
        self.assertEqual(self.pet.mode, "action")
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.mode, "idle")
        ui.desktop_page.stop.click()
        self.assertFalse(self.pet.isVisible())
        self.assertFalse(self.pet.tray.isVisible())
        self.assertIsNone(self.library.settings["active_project"])

    @unittest.skipUnless(sys.platform == "win32", "Windows DPAPI")
    def test_windows_key_storage(self):
        ciphertext = encrypted_key("synthetic-key")
        self.assertNotIn("synthetic-key", ciphertext)
        self.assertEqual(load_key(ciphertext), "synthetic-key")

    def test_sitting_and_queued_posture_transition(self):
        p, ui = self.ui.project, self.ui
        path = self.base / "source.png"
        path.write_bytes(render_fixture())
        ui.load_photo(str(path))
        with patch("portrait_pet.workflow.generate", return_value=render_fixture()):
            ui.portrait_page.submit.click()
            self.wait_job()
        ui.portrait_page.approve.click()
        page = ui.motion_page
        page.tree.setCurrentItem(page.items["jump"])
        with patch("portrait_pet.workflow.generate", return_value=render_fixture(4)):
            page.submit.click()
            self.wait_job()
        clip = p.motion_paths("jump")[0].parent
        for key in ("idle_sit", "stand2sit", "sit2stand"):
            path = p.assets_for(p.approved, key) / clip.name
            path.parent.mkdir(parents=True)
            shutil.copytree(clip, path)
            if key == "idle_sit":
                for index in range(17, 49):
                    shutil.copyfile(path / "f01.png", path / f"f{index:02}.png")
            p.select_motion(key, clip.name)
        self.assertTrue(self.pet.start(p))
        self.pet.play_action("jump")
        self.pet.auto_switch()
        self.assertTrue(self.pet.pending)
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.current, "stand2sit")
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.current, "idle_sit")
        self.assertEqual(len(self.pet.paths[self.pet.current]), 48)
        self.pet.switch_posture()
        for _ in range(16):
            self.pet.advance()
        self.assertEqual(self.pet.current, "idle_stand")


if __name__ == "__main__":
    unittest.main()
