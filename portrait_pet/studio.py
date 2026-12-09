import sys
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker, QThread
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QInputDialog, QLabel, QLineEdit, QMainWindow, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .catalog import ASSETS, MOTION_BY_KEY
from .credentials import encrypted_key, load_key
from .imaging import load_photo, save_png
from .pages import DesktopPage, MotionPage, PortraitPage
from .seedream import DEFAULT_MODELS, Provider, environment_config
from .store import read_json
from .widgets import Artboard, button, horizontal, label
from .worker import Worker
from .workflow import make_motion, make_portrait


class Studio(QMainWindow):
    def __init__(self, library, pet):
        super().__init__()
        self.library = library
        self.pet = pet
        self.thread = None
        self.worker = None
        self.callback = None
        self.exit_pending = False
        self.project = library.lookup(library.settings.get("selected_project"))
        if self.project is None:
            projects = library.projects()
            self.project = projects[0] if projects else library.create("我的桌宠")
            library.set("selected_project", self.project.id)
        provider = environment_config()
        self.provider = Provider(load_key(library.settings.get("api_key")) or provider.key,
                                 library.settings.get("model") or provider.model)
        self.setWindowTitle("映宠工坊")
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.resize(1280, 875)
        self.setMinimumSize(1000, 690)
        self.build()
        self.refresh_projects()
        self.set_project(self.project)
        self.set_stage(0)

    @property
    def busy(self):
        return self.thread is not None

    def build(self):
        wid = QWidget()
        wid.setObjectName("studio")
        self.setCentralWidget(wid)
        shell = horizontal(spacing=0)
        shell.setContentsMargins(0, 0, 0, 0)
        wid.setLayout(shell)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(204)
        navigation = QVBoxLayout(rail)
        navigation.setContentsMargins(16, 24, 16, 16)
        navigation.setSpacing(12)
        mark = QLabel()
        mark.setPixmap(QPixmap(str(ASSETS / "logo.png")).scaled(43, 43, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        name = QWidget()
        name_layout = QVBoxLayout(name)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.setSpacing(0)
        name_layout.addWidget(label("映宠工坊", "brand"))
        name_layout.addWidget(label("桌宠制作工作台", "brandSub"))
        navigation.addLayout(horizontal(mark, name, None, spacing=8))
        navigation.addSpacing(9)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        navigation.addWidget(divider)
        navigation.addWidget(label("制作流程", "section"))
        self.nav = QButtonGroup(self)
        for index, title in enumerate(("照片与立绘", "动作帧", "放到桌面")):
            item = button(f"{index + 1:02}   {title}", style="nav")
            item.setCheckable(True)
            self.nav.addButton(item, index)
            navigation.addWidget(item)
        self.nav.idClicked.connect(self.set_stage)
        navigation.addStretch(1)
        self.provider_status = label("", "small", wrap=True)
        self.config_button = button("生图设置", self.provider_dialog)
        navigation.addWidget(self.provider_status)
        navigation.addWidget(self.config_button)
        shell.addWidget(rail)
        main = QWidget()
        content = QVBoxLayout(main)
        content.setContentsMargins(26, 15, 26, 14)
        content.setSpacing(11)
        self.projects = QComboBox()
        self.projects.setAccessibleName("当前项目")
        self.projects.setMinimumWidth(190)
        self.projects.currentIndexChanged.connect(self.swap_project)
        self.new = button("新建项目", self.new_project)
        content.addLayout(horizontal(label("项目", "section"), self.projects, self.new, None))
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.portrait_page = PortraitPage(self)
        self.motion_page = MotionPage(self)
        self.desktop_page = DesktopPage(self)
        for stage in (self.portrait_page, self.motion_page, self.desktop_page):
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(stage)
            self.stack.addWidget(scroll)
        content.addWidget(self.stack, 1)
        footer = QFrame()
        footer.setObjectName("statusBar")
        footer_layout = horizontal(spacing=8)
        footer_layout.setContentsMargins(10, 4, 5, 4)
        self.status_text = label("", "footer", wrap=True)
        self.status_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.cancel = button("停止生成", self.cancel_job, "quiet")
        self.cancel.hide()
        footer_layout.addWidget(self.status_text, 1)
        footer_layout.addWidget(self.cancel)
        footer.setLayout(footer_layout)
        content.addWidget(footer)
        shell.addWidget(main, 1)
        self.update_provider_label()

    def refresh_projects(self):
        with QSignalBlocker(self.projects):
            self.projects.clear()
            for p in self.library.projects():
                self.projects.addItem(p.name, p.id)
            self.projects.setCurrentIndex(self.projects.findData(self.project.id))

    def new_project(self):
        name, accepted = QInputDialog.getText(self, "新建项目", "项目名称")
        if accepted and (name := name.strip()):
            self.set_project(self.library.create(name[:42]))
            self.refresh_projects()
            self.set_stage(0)

    def swap_project(self):
        project = self.library.lookup(self.projects.currentData())
        if project is not None:
            self.set_project(project)

    def set_project(self, project):
        self.project = project
        self.library.set("selected_project", project.id)
        self.portrait_page.set_project()
        self.motion_page.set_project()
        self.desktop_page.sync_settings()
        self.desktop_page.refresh()
        self.status("可以导入半身或全身照片。" if not project.source.is_file() else "已载入项目。")

    def set_stage(self, index):
        self.nav.button(index).setChecked(True)
        self.stack.setCurrentIndex(index)
        if index != 1:
            self.motion_page.pause()
        if index == 2:
            self.desktop_page.sync_settings()
            self.desktop_page.refresh()

    def status(self, message, error=False):
        self.status_text.setObjectName("message" if error else "footer")
        self.status_text.setText(message)
        style = self.status_text.style()
        style.unpolish(self.status_text)
        style.polish(self.status_text)

    def update_provider_label(self):
        names = dict(DEFAULT_MODELS)
        text = names.get(self.provider.model, self.provider.model)
        self.provider_status.setText(f"{text} · 密钥已配置" if self.provider.key else "尚未配置生图密钥")

    def provider_dialog(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("火山方舟 · 生图设置")
        dlg.setMinimumWidth(440)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(19, 18, 19, 18)
        layout.addWidget(label("火山方舟 API Key", "sectionTitle"))
        entry = QLineEdit(self.provider.key)
        entry.setEchoMode(QLineEdit.Password)
        entry.setAccessibleName("火山方舟 API Key")
        entry.setPlaceholderText("填写火山方舟 API Key")
        layout.addWidget(entry)
        remember = QCheckBox("用当前 Windows 账户加密保存密钥")
        remember.setChecked(bool(self.library.settings.get("api_key")))
        remember.setVisible(sys.platform == "win32")
        layout.addWidget(remember)
        layout.addWidget(label("Seedream 模型或推理接入点", "cardTitle"))
        models = QComboBox()
        models.setEditable(True)
        for model, _ in DEFAULT_MODELS:
            models.addItem(model)
        models.setCurrentText(self.provider.model)
        layout.addWidget(models)
        layout.addWidget(label("只有点击生成时，所需参考图和提示词才会发送到火山方舟。", "small", wrap=True))
        controls = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        controls.button(QDialogButtonBox.Save).setText("保存")
        controls.button(QDialogButtonBox.Cancel).setText("取消")
        controls.accepted.connect(dlg.accept)
        controls.rejected.connect(dlg.reject)
        layout.addWidget(controls)
        if dlg.exec() != QDialog.Accepted:
            return
        model, key = models.currentText().strip(), entry.text().strip()
        if not (model.startswith("doubao-seedream-") or model.startswith("ep-")):
            self.status("请选择 Seedream 模型，或输入以 ep- 开头的推理接入点 ID。", True)
            return
        try:
            saved = encrypted_key(key) if sys.platform == "win32" and remember.isChecked() and key else ""
            self.library.set("api_key", saved)
            self.library.set("model", model)
        except OSError:
            self.status("无法保存密钥设置，请检查本机的账户和文件权限。", True)
            return
        self.provider = Provider(key, model)
        self.update_provider_label()
        self.status("生图设置已更新。")

    def zoom_image(self, pixmap, title):
        if pixmap.isNull():
            return
        self.motion_page.pause()
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        side = min(690, self.screen().availableGeometry().height() - 92)
        dialog.resize(side, side)
        layout = QVBoxLayout(dialog)
        preview = Artboard("")
        preview.set_pixmap(pixmap)
        layout.addWidget(preview, 1)
        dialog.exec()

    def choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入半身或全身照片", "", "照片 (*.jpg *.jpeg *.png *.webp)")
        if path:
            self.load_photo(path)

    def load_photo(self, path):
        if self.busy:
            return
        try:
            save_png(load_photo(path), self.project.source)
            self.project.selection.unlink(missing_ok=True)
        except (ValueError, OSError) as error:
            self.status(str(error), True)
            return
        self.portrait_page.mark.setChecked(False)
        self.portrait_page.revise.setChecked(False)
        self.portrait_page.refresh_photo()
        self.status(f"已导入 {Path(path).name}。多人照片可以使用涂抹选人。")

    def save_mask(self):
        mask = self.portrait_page.source.mask()
        if mask is not None and mask.getbbox():
            save_png(mask, self.project.selection)
            self.status("已记录涂抹范围。生成前仍可继续涂抹或清除。")
        self.portrait_page.refresh_controls()

    def clear_mask(self):
        self.project.selection.unlink(missing_ok=True)
        self.portrait_page.source.clear_selection()
        self.portrait_page.refresh_controls()
        self.status("已清除涂抹。")

    def check_provider(self):
        if not self.provider.key:
            self.provider_dialog()
        return bool(self.provider.key)

    def submit_portrait(self):
        p = self.project
        if self.busy or not p.source.is_file() or not self.check_provider():
            return
        panel = self.portrait_page
        note = panel.note.toPlainText().strip()
        if len(note) > 300:
            self.status("本次调整提示词请控制在 300 字以内。", True)
            return
        previous = panel.versions.currentData() if panel.revise.isChecked() else None
        provider = self.provider
        def task(progress, cancelled):
            progress("正在生成 Q 版立绘并处理透明边缘……")
            return make_portrait(p, provider, note, previous, cancelled)
        self.start_job(task, self.portrait_generated)

    def portrait_generated(self, version):
        self.project.data.setdefault("portraits", []).append(version)
        self.project.save()
        self.portrait_page.refresh_versions(version)
        self.portrait_page.revise.setChecked(True)
        self.status("立绘已生成。可以选用此版本，或调整提示词再生成。")

    def approve_portrait(self):
        version = self.portrait_page.versions.currentData()
        if self.busy or not version:
            return
        self.project.data["approved"] = version
        self.project.save()
        self.portrait_page.refresh_versions(version)
        self.motion_page.set_project()
        self.desktop_page.refresh()
        self.set_stage(1)
        self.status("已选用立绘。选择一个动作开始生成，或直接到第三步启动桌宠。")

    def submit_motions(self, keys):
        p, portrait = self.project, self.project.approved
        if self.busy or not portrait or not keys or not self.check_provider():
            return
        drafts = {}
        for key in keys:
            note = self.motion_page.drafts.get(key)
            if note is None:
                frames = p.motion_paths(key)
                note = read_json(frames[0].parent / "generation.json").get("note", "") if frames else ""
            drafts[key] = note.strip()
        if any(len(note) > 300 for note in drafts.values()):
            self.status("每个动作的调整提示词请控制在 300 字以内。", True)
            return
        provider = self.provider
        def task(progress, cancelled):
            completed = 0
            for key in keys:
                if cancelled.is_set():
                    break
                version = make_motion(p, portrait, MOTION_BY_KEY[key], provider, drafts[key], progress, cancelled)
                p.select_motion(key, version)
                completed += 1
            return completed
        self.start_job(task, lambda count: self.status(f"已生成 {count} 个动作。可播放预览，或选回之前的版本。"))

    def start_job(self, task, after):
        self.thread = QThread(self)
        self.worker = Worker(task)
        self.worker.moveToThread(self.thread)
        self.callback = after
        self.thread.started.connect(self.worker.run)
        self.worker.succeeded.connect(self.job_done)
        self.worker.failed.connect(self.job_failed)
        self.worker.progress.connect(self.job_progress)
        self.worker.finished.connect(self.thread.quit)
        self.worker.finished.connect(self.worker.deleteLater)
        self.thread.finished.connect(self.job_cleanup)
        self.thread.finished.connect(self.thread.deleteLater)
        self.refresh_busy()
        self.thread.start()

    def job_progress(self, text):
        if self.worker is not None and not self.worker.cancelled.is_set():
            self.status(text)

    def job_done(self, value):
        try:
            self.callback(value)
        except (OSError, ValueError) as error:
            self.job_failed(f"无法保存生成结果。{error}")

    def job_failed(self, message):
        self.status(message, True)

    def job_cleanup(self):
        self.thread = self.worker = self.callback = None
        self.motion_page.refresh_versions()
        self.desktop_page.refresh()
        self.refresh_busy()
        if self.exit_pending:
            QApplication.quit()

    def cancel_job(self):
        if self.worker:
            self.worker.cancelled.set()
            self.cancel.setEnabled(False)
            self.status("已请求停止，等待当前生图请求返回。已送出的请求可能计费。")

    def refresh_busy(self):
        self.cancel.setVisible(self.busy)
        self.cancel.setEnabled(self.busy)
        self.projects.setEnabled(not self.busy)
        self.new.setEnabled(not self.busy)
        self.config_button.setEnabled(not self.busy)
        self.portrait_page.refresh_controls()
        self.motion_page.refresh_catalog()

    def activate_pet(self):
        if self.pet.start(self.project):
            self.desktop_page.apply_live()
            self.library.set("active_project", self.project.id)
            self.desktop_page.refresh()
            self.status("桌宠已启动，可通过任务栏通知区域的图标控制。")

    def stop_pet(self):
        self.pet.stop()
        self.library.set("active_project", None)
        self.desktop_page.refresh()
        self.status("桌宠已收起。")

    def save_pet_defaults(self):
        self.pet.save_defaults()
        self.status("已保存桌宠的位置、大小、透明度和窗口穿透设置。")

    def choose_icon(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择托盘图标", "", "图片 (*.png *.jpg *.jpeg *.webp)")
        if path:
            try:
                # Preserve the transparency of user-supplied PNG icons.
                from PIL import Image, ImageOps
                if Path(path).stat().st_size > 20 * 1024 * 1024:
                    raise ValueError("图标大小上限为 20 MB。")
                with Image.open(path) as opened:
                    if opened.width * opened.height > 36_000_000:
                        raise ValueError("图标总像素不能超过 3600 万。")
                    icon = ImageOps.exif_transpose(opened).convert("RGBA")
                icon.thumbnail((256, 256), Image.Resampling.LANCZOS)
                save_png(icon, self.project.custom_icon)
                self.refresh_icon()
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                self.status(f"无法载入图标。{error}", True)

    def reset_icon(self):
        self.project.custom_icon.unlink(missing_ok=True)
        self.refresh_icon()

    def refresh_icon(self):
        self.desktop_page.refresh()
        if self.pet.project and self.pet.project.id == self.project.id:
            self.pet.refresh_icon()

    def open(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def safe_quit(self):
        if self.busy:
            self.exit_pending = True
            self.cancel_job()
        else:
            QApplication.quit()

    def closeEvent(self, event):
        if self.pet.project:
            event.accept()
        elif self.busy:
            event.ignore()
            self.safe_quit()
        else:
            QApplication.quit()
