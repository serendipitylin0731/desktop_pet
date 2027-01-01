import sys
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, QStandardPaths, Qt, QThread, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame, QLineEdit, QMainWindow, QPlainTextEdit, QScrollArea,
                               QSizeGrip, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from . import APP_NAME
from .catalog import ASSETS, MOTION_BY_KEY, generation_order
from .chrome import TitleBar
from .console import ConsoleLoadingPage, load_console_portrait, outfit_cover
from .credentials import encrypted_key, load_key
from .home import HomePage
from .imaging import load_photo, save_png
from .pages import DesktopPage, MotionPage
from .dialogs import StudioDialog, ask_name
from . import startup
from .seedream import DEFAULT_MODELS, DEFAULT_REVIEW_MODEL, Provider, environment_config
from .store import ORIGINAL_OUTFIT, read_json, write_json
from .theme import apply_theme
from .symbols import decorate
from .wardrobe import WardrobePage
from .widgets import Artboard, ElidedLabel, button, combo, horizontal, label
from .worker import Worker
from .workflow import (Stopped, audit_sitting_anchor, make_motion, make_portrait, make_transform,
                       transform_sync_plan)


STAGES = ("衣柜", "动作", "部署")
MAX_PARALLEL_MOTIONS = 3


class Studio(QMainWindow):
    motion_started = Signal(str, str)
    motion_progress = Signal(str, str, str)
    motion_saved = Signal(str)
    variant_ready = Signal(str, str)
    transform_saved = Signal(str, str)

    def __init__(self, library, pet):
        super().__init__()
        self.apply_taskbar_identity = None
        self.library = library
        self.dark = library.settings.get("theme") == "dark"
        apply_theme(self.dark)
        self.pet = pet
        self.thread = None
        self.worker = None
        self.job_button = None
        self.callback = None
        self.exit_pending = False
        self.project = None
        self.console = None
        self.console_build = None
        self.opening = None
        self.pending_pages = set()
        self.startup_boxes = []
        provider = environment_config()
        self.provider = Provider(load_key(library.settings.get("api_key")) or provider.key,
                                 library.settings.get("model") or provider.model,
                                 library.settings.get("review_model") or provider.review_model,
                                 load_key(library.settings.get("review_key")) or provider.review_key)
        self.photo_directory = QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(ASSETS / "app.ico")))
        self.setWindowFlag(Qt.FramelessWindowHint)
        screen = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(1020, screen.width()), min(690, screen.height()))
        self.resize(min(1320, screen.width()), min(910, screen.height()))
        self.build()
        self.pet.changed.connect(self.pet_changed)
        self.pet.save_failed.connect(lambda message: self.status(message, True))
        self.show_home()

    @property
    def busy(self):
        return self.thread is not None

    def build(self):
        wid = QWidget()
        wid.setObjectName("studio")
        self.setCentralWidget(wid)
        layout = QVBoxLayout(wid)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.chrome = TitleBar(self)
        layout.addWidget(self.chrome)
        self.views = QStackedWidget()
        self.home = HomePage(self)
        self.views.addWidget(self.home)
        self.loading_page = ConsoleLoadingPage()
        self.views.addWidget(self.loading_page)
        layout.addWidget(self.views, 1)
        footer = QFrame()
        footer.setObjectName("appFooter")
        footer_layout = horizontal(spacing=9)
        footer_layout.setContentsMargins(20, 5, 8, 5)
        self.status_text = label("", "footer", wrap=True)
        self.status_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status_text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        feedback = label("问题反馈：serendipity_lin@sjtu.edu.cn", "footer")
        feedback.setTextInteractionFlags(Qt.TextSelectableByMouse)
        footer_layout.addWidget(feedback)
        footer_layout.addStretch()
        self.notice = QWidget()
        self.notice.setObjectName("notice")
        self.notice.setAttribute(Qt.WA_StyledBackground)
        self.deploy_stop = button("停止生成", self.cancel_job, "primary")
        self.deploy_stop.hide()
        dismiss = button("关闭", self.notice.hide, "quiet")
        dismiss.setAccessibleName("关闭错误提示")
        self.details_button = button("展开详情", style="quiet")
        self.details_button.setCheckable(True)
        self.details_button.toggled.connect(self.toggle_error_details)
        self.error_details = QPlainTextEdit()
        self.error_details.setAccessibleName("错误详情")
        self.error_details.setReadOnly(True)
        self.error_details.setFixedHeight(108)
        self.error_details.hide()
        notice_layout = QVBoxLayout(self.notice)
        notice_layout.setContentsMargins(20, 3, 16, 3)
        row = horizontal(self.status_text, self.details_button, dismiss)
        row.setStretch(0, 1)
        notice_layout.addLayout(row)
        notice_layout.addWidget(self.error_details)
        layout.insertWidget(1, self.notice)
        self.notice.hide()
        self.grip = QSizeGrip(self)
        footer_layout.addWidget(self.grip, 0, Qt.AlignRight | Qt.AlignBottom)
        footer.setLayout(footer_layout)
        layout.addWidget(footer)

    def build_console(self):
        console = QWidget()
        shell = horizontal(spacing=0)
        shell.setContentsMargins(0, 0, 0, 0)
        console.setLayout(shell)
        rail = QWidget()
        rail.setObjectName("rail")
        rail.setFixedWidth(164)
        navigation = QVBoxLayout(rail)
        navigation.setContentsMargins(12, 12, 12, 14)
        navigation.setSpacing(7)
        self.back = decorate(button("所有桌宠", self.show_home, "nav"), "back")
        navigation.addWidget(self.back)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        navigation.addWidget(divider)
        navigation.addSpacing(5)
        self.pet_icon = label("", "railPet")
        self.pet_icon.setFixedHeight(100)
        self.pet_icon.setAlignment(Qt.AlignCenter)
        navigation.addWidget(self.pet_icon)
        self.pet_name = ElidedLabel("consoleName")
        rename = decorate(button("", lambda: self.rename_pet(self.project), "tool"), "edit", 16)
        rename.setAccessibleName("桌宠改名")
        rename.setToolTip("桌宠改名")
        navigation.addLayout(horizontal(self.pet_name, rename, spacing=3))
        self.on_desktop = ElidedLabel("small")
        navigation.addWidget(self.on_desktop)
        navigation.addSpacing(9)
        self.nav = QButtonGroup(self)
        for index, title in enumerate(STAGES):
            item = decorate(button(title, style="nav"), ("wardrobe", "motion", "desktop")[index], 20)
            item.setCheckable(True)
            self.nav.addButton(item, index)
            navigation.addWidget(item)
        self.nav.idClicked.connect(self.set_stage)
        navigation.addStretch(1)
        self.provider_status = label("", "small", wrap=True)
        self.config_button = decorate(button("生图设置", self.provider_dialog), "settings", 16)
        navigation.addWidget(self.provider_status)
        navigation.addWidget(self.config_button)
        shell.addWidget(rail)
        main = QWidget()
        content = QVBoxLayout(main)
        content.setContentsMargins(17, 10, 17, 8)
        content.setSpacing(12)
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        for attr, page_type in (("wardrobe_page", WardrobePage), ("motion_page", MotionPage),
                                ("desktop_page", DesktopPage)):
            yield  # Let Qt paint the transition between constructing each panel.
            stage = page_type(self)
            setattr(self, attr, stage)
            scroll = QScrollArea()
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            scroll.setWidget(stage)
            self.stack.addWidget(scroll)
        self.stage_name = label(STAGES[0], "title")
        wardrobe = self.wardrobe_page
        header = horizontal(self.stage_name, wardrobe.tabs, None, wardrobe.outfit_bar, self.deploy_stop, spacing=14)
        header.setStretch(2, 1)
        content.addLayout(header)
        content.addWidget(self.stack, 1)
        shell.addWidget(main, 1)
        self.portrait_page = self.wardrobe_page.portrait
        self.variant_ready.connect(self.motion_page.variant_saved)
        self.motion_started.connect(self.motion_page.motion_started)
        self.motion_progress.connect(self.motion_page.report_motion)
        self.motion_saved.connect(self.motion_page.motion_saved)
        self.transform_saved.connect(self.refresh_transform)
        self.views.addWidget(console)
        self.console = console
        self.update_provider_label()

    def refresh_identity(self):
        p = self.project
        active = self.pet.project is p
        outfit = p.outfit(self.pet.outfit_id) if active else p.desktop_outfit()
        sprite = self.pet.sprite if active else outfit_cover(p, outfit)
        tag = "桌面" if active else "待部署"
        self.on_desktop.setText(f"{tag} · {outfit.name}" if outfit.sprite else ("待选用立绘" if sprite else "待制作立绘"))
        asset = p.portrait(sprite) if sprite else ASSETS / "logo.png"
        if self.pet_icon.property("asset") != str(asset):
            self.pet_icon.setProperty("asset", str(asset))
            side = 96 if sprite else 52
            ratio = self.devicePixelRatioF()
            art = QPixmap(str(asset)).scaled(QSize(side, side) * ratio, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            art.setDevicePixelRatio(ratio)
            self.pet_icon.setPixmap(art)

    def show_home(self):
        if self.busy:
            return
        self.opening = None
        if self.console:
            self.motion_page.pause()
            self.wardrobe_page.pause()
        self.views.setCurrentWidget(self.home)
        self.chrome.set_location("")
        self.home.refresh()
        self.status("选择桌宠进入控制台。" if self.library.projects() else "添加桌宠后可以导入照片。")

    def new_project(self):
        name, accepted = ask_name(self, "添加桌宠", "桌宠名字", 42)
        if accepted and (name := name.strip()):
            self.enter_project(self.library.create(name[:42]))

    def rename_pet(self, project):
        name, accepted = ask_name(self, "桌宠改名", "桌宠名字", 42, project.name)
        if not accepted:
            return
        try:
            project.rename(name)
        except (ValueError, OSError) as error:
            self.status(str(error), True)
            return
        if self.pet.project is project:
            self.pet.tray.setToolTip(f"{APP_NAME} · {project.name}")
        if self.console and self.project is project:
            self.pet_name.setText(project.name)
            if self.views.currentWidget() is self.console:
                self.chrome.set_location(project.name)
        self.home.refresh()

    def rename_outfit(self):
        outfit = self.project.outfit(self.wardrobe_page.selected_id())
        if not outfit:
            return
        name, accepted = ask_name(self, "服装改名", "服装名称", 32, outfit.name)
        if not accepted:
            return
        try:
            self.project.rename(name, outfit_id=outfit.id)
        except (ValueError, OSError) as error:
            self.status(str(error), True)
            return
        self.wardrobe_page.rename_current()
        self.refresh_identity()
        self.home.refresh()

    def enter_project(self, project):
        if self.busy or self.opening is not None:
            return
        same_project = self.console is not None and self.project is project
        self.loading_page.title.setText(project.name)
        self.chrome.set_location(project.name)
        self.status_text.clear()
        self.views.setCurrentWidget(self.loading_page)

        def prepare(progress, cancelled):
            portrait = None if same_project else load_console_portrait(project)
            return project, portrait

        worker = Worker(prepare)
        self.opening = worker
        worker.succeeded.connect(self.console_loaded, Qt.QueuedConnection)
        worker.failed.connect(self.console_failed, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(worker.run)

    @Slot(object)
    def console_loaded(self, result):
        if self.sender() is not self.opening or self.opening is None:
            return
        self.finish_open(self.opening, result)

    def finish_open(self, worker, result):
        if worker is not self.opening:
            return
        if self.console is None:
            if self.console_build is None:
                self.console_build = self.build_console()
            try:
                next(self.console_build)
            except StopIteration:
                self.console_build = None
            else:
                QTimer.singleShot(0, self, lambda: self.finish_open(worker, result))
                return
        project, portrait = result
        self.project = project
        self.pet_name.setText(project.name)
        self.refresh_identity()
        if portrait is not None:
            self.pending_pages = {1}
            self.wardrobe_page.set_project(portrait)
            self.set_stage(0)
        elif self.stack.currentIndex() == 2:
            self.set_stage(2)
        elif self.stack.currentIndex() == 0:
            self.wardrobe_page.refresh_controls()
        self.opening = None
        self.views.setCurrentWidget(self.console)
        self.status("可以导入半身或全身照片。" if self.portrait_page.source.pixmap.isNull() else "已载入桌宠。")

    @Slot(str)
    def console_failed(self, message):
        if self.sender() is self.opening and self.opening is not None:
            self.show_home()
            self.status(f"无法打开控制台。{message}", True)

    def set_stage(self, index):
        if index in self.pending_pages:
            self.motion_page.set_project()
            self.pending_pages.remove(index)
        elif index == 1:
            self.motion_page.refresh_versions()
        self.nav.button(index).setChecked(True)
        self.stage_name.setText(STAGES[index])
        self.wardrobe_page.tabs.setVisible(index == 0)
        self.wardrobe_page.outfit_bar.setVisible(index != 2)
        self.stack.setCurrentIndex(index)
        self.deploy_stop.setVisible(index == 2 and self.busy)
        if index != 1:
            self.motion_page.pause()
        if index != 0:
            self.wardrobe_page.pause()
        if index == 2:
            self.desktop_page.sync_settings()
            self.desktop_page.refresh()

    def pet_changed(self):
        self.home.refresh()
        if self.console and self.views.currentWidget() is self.console:
            self.refresh_identity()
            if self.stack.currentIndex() == 2:
                if self.pet.project is None or self.pet.project is self.project:
                    self.desktop_page.sync_settings()
                self.desktop_page.refresh()
            self.wardrobe_page.refresh_controls()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, "chrome"):
            self.chrome.sync_state()
            self.grip.setVisible(not self.isMaximized())

    def toggle_error_details(self, expanded):
        self.details_button.setText("收起详情" if expanded else "展开详情")
        self.error_details.setVisible(expanded)

    def status(self, message, error=False):
        long_error = error and (len(message) > 64 or "\n" in message)
        self.details_button.setChecked(False)
        self.details_button.setVisible(long_error)
        if long_error:
            self.error_details.setPlainText(message)
            message = message.splitlines()[0][:62].rstrip() + "…"
        self.notice.setVisible(bool(message) and error)
        self.status_text.setObjectName("message" if error else "footer")
        self.status_text.setText(message)
        style = self.status_text.style()
        style.unpolish(self.status_text)
        style.polish(self.status_text)

    def startup_box(self):
        box = QCheckBox("开机自动启动")
        box.setEnabled(sys.platform == "win32")
        box.setToolTip("登录 Windows 时在后台恢复桌宠，工作台可从托盘打开")
        try:
            box.setChecked(startup.enabled())
        except OSError:
            box.setEnabled(False)
            box.setToolTip("无法读取当前 Windows 账户的启动设置")
        self.startup_boxes.append(box)
        box.toggled.connect(self.set_startup)
        return box

    def set_startup(self, checked):
        try:
            startup.configure(self.library.folder, checked)
        except OSError as error:
            checked = not checked
            self.status(f"无法保存开机启动设置。{error}", True)
        for box in self.startup_boxes:
            with QSignalBlocker(box):
                box.setChecked(checked)

    def update_provider_label(self):
        if not self.console:
            return
        names = dict(DEFAULT_MODELS)
        text = names.get(self.provider.model, self.provider.model)
        self.provider_status.setText(f"{text} · 密钥已配置" if self.provider.key else "尚未配置生图密钥")

    def provider_dialog(self):
        dlg = StudioDialog(self, "生图设置 · 火山方舟", width=520)
        layout = dlg.body
        layout.addWidget(label("火山方舟 API Key", "sectionTitle"))
        entry = QLineEdit(self.provider.key)
        entry.setEchoMode(QLineEdit.Password)
        entry.setAccessibleName("火山方舟 API Key")
        entry.setPlaceholderText("填写火山方舟 API Key")
        layout.addWidget(entry)
        remember = QCheckBox("用当前 Windows 账户加密保存密钥", dlg)
        remember.setChecked(bool(self.library.settings.get("api_key")))
        if sys.platform != "win32":
            remember.hide()
        layout.addWidget(remember)
        layout.addWidget(label("Seedream 模型或推理接入点", "cardTitle"))
        models = combo("Seedream 模型")
        models.setEditable(True)
        for model, _ in DEFAULT_MODELS:
            models.addItem(model)
        models.setCurrentText(self.provider.model)
        layout.addWidget(models)
        layout.addWidget(label("独立视觉审核模型或接入点", "cardTitle"))
        reviewer = combo("视觉审核模型")
        reviewer.setEditable(True)
        reviewer.addItems(["deepseek-flash", DEFAULT_REVIEW_MODEL])
        reviewer.setCurrentText(self.provider.review_model)
        layout.addWidget(reviewer)
        review_key = QLineEdit(self.provider.review_key)
        review_key.setEchoMode(QLineEdit.Password)
        review_key.setPlaceholderText("DeepSeek API Key（使用方舟审核时无需填写）")
        review_key.setAccessibleName("DeepSeek 审核密钥")
        layout.addWidget(review_key)
        layout.addWidget(label("生成时，参考图发送至火山方舟。所选审核服务会收到参考图和成品逐帧预览。审核未通过时最多自动重画两次。", "small", wrap=True))
        controls = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        controls.button(QDialogButtonBox.Save).setText("保存")
        controls.button(QDialogButtonBox.Cancel).setText("取消")
        controls.accepted.connect(dlg.accept)
        controls.rejected.connect(dlg.reject)
        layout.addWidget(controls)
        result = dlg.exec()
        dlg.deleteLater()
        if result != QDialog.Accepted:
            return
        model, key = models.currentText().strip(), entry.text().strip()
        review_model, review_token = reviewer.currentText().strip(), review_key.text().strip()
        if not review_model or (review_model == "deepseek-flash" and not review_token):
            self.status("请填写审核模型以及所需的审核密钥。", True)
            return
        if not (model.startswith("doubao-seedream-") or model.startswith("ep-")):
            self.status("请选择 Seedream 模型，或输入以 ep- 开头的推理接入点 ID。", True)
            return
        try:
            saved = encrypted_key(key) if sys.platform == "win32" and remember.isChecked() and key else ""
            self.library.set("api_key", saved)
            self.library.set("model", model)
            saved_review = encrypted_key(review_token) if sys.platform == "win32" and remember.isChecked() and review_token else ""
            self.library.set("review_key", saved_review)
            self.library.set("review_model", review_model)
        except OSError:
            self.status("无法保存密钥设置，请检查本机的账户和文件权限。", True)
            return
        self.provider = Provider(key, model, review_model, review_token)
        self.update_provider_label()
        self.status("生图设置已更新。")

    def zoom_image(self, pixmap, title):
        if pixmap.isNull():
            return
        self.motion_page.pause()
        self.wardrobe_page.pause()
        dialog = StudioDialog(self, title)
        side = min(690, self.screen().availableGeometry().height() - 92)
        dialog.resize(side, side)
        dialog.setSizeGripEnabled(True)
        layout = dialog.body
        preview = Artboard("")
        preview.set_pixmap(pixmap)
        layout.addWidget(preview, 1)
        dialog.exec()
        dialog.deleteLater()

    def choose_photo(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入半身或全身照片", self.photo_directory,
                                              "照片 (*.jpg *.jpeg *.png *.webp)")
        if path:
            self.photo_directory = str(Path(path).parent)
            self.load_photo(path)

    def load_photo(self, path):
        if self.busy:
            return
        try:
            source, mask = self.project.photo_paths(self.wardrobe_page.selected_id())
            save_png(load_photo(path), source)
            mask.unlink(missing_ok=True)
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
            _, path = self.project.photo_paths(self.wardrobe_page.selected_id())
            save_png(mask, path)
            self.portrait_page.mark.setChecked(False)
            self.portrait_page.show_mask.setChecked(False)
            self.status("已记录涂抹范围。生成前仍可继续涂抹或清除。")
        self.portrait_page.refresh_controls()

    def clear_mask(self):
        _, path = self.project.photo_paths(self.wardrobe_page.selected_id())
        path.unlink(missing_ok=True)
        self.portrait_page.show_mask.setChecked(False)
        self.portrait_page.source.clear_selection()
        self.portrait_page.refresh_controls()
        self.status("已清除涂抹。")

    def check_provider(self):
        if not self.provider.key or (self.provider.review_model == "deepseek-flash" and not self.provider.review_key):
            self.provider_dialog()
        return bool(self.provider.key and (self.provider.review_model != "deepseek-flash" or self.provider.review_key))

    def submit_portrait(self):
        p = self.project
        outfit_id = self.wardrobe_page.selected_id()
        source, _ = p.photo_paths(outfit_id)
        panel = self.portrait_page
        editing = panel.editing_preview()
        if self.busy or (not editing and not source.is_file()) or not self.check_provider():
            return
        note = panel.note.toPlainText().strip()
        if len(note) > 300:
            self.status("本次调整提示词请控制在 300 字以内。", True)
            return
        previous = panel.versions.currentData() if panel.revise.isChecked() else None
        provider = self.provider

        def task(progress, cancelled):
            progress("正在按要求修改预览立绘……" if editing else "正在根据这套服装的照片生成全身立绘……")
            return make_portrait(p, provider, note, previous, cancelled, outfit_id, progress)

        def done(version):
            p.add_portrait_candidate(outfit_id, version)
            if self.wardrobe_page.selected_id() == outfit_id:
                panel.refresh_versions(version)
                panel.revise.setChecked(True)
            if not p.outfit(outfit_id).sprite:
                self.wardrobe_page.populate_outfit_rows()
                self.refresh_identity()
            self.status("立绘已生成。可继续微调，满意后点击「选用此立绘」。")

        self.start_job(task, done, panel.submit)

    def outfit_updated(self, outfit_id):
        self.wardrobe_page.populate_outfit_rows()
        if self.wardrobe_page.selected_id() == outfit_id:
            self.portrait_page.refresh_versions()
            self.wardrobe_page.fill_pairs()
        if 1 not in self.pending_pages:
            self.motion_page.refresh_outfits()
        self.wardrobe_page.refresh_controls()
        if self.pet.project is self.project and self.pet.outfit_id == outfit_id:
            current = self.project.outfit(outfit_id)
            if current.sprite != self.pet.sprite:
                self.pet.use_outfit(current)
                self.pet.changed.emit()
        self.refresh_identity()
        self.home.refresh()

    def approve_portrait(self):
        version = self.portrait_page.versions.currentData()
        if self.busy or not version:
            return
        p = self.project
        outfit_id = self.wardrobe_page.selected_id()
        p.select_outfit_version(outfit_id, version)
        self.outfit_updated(outfit_id)
        if self.wardrobe_page.missing_pairs:
            self.wardrobe_page.tabs.setCurrentIndex(1)
        elif outfit_id == ORIGINAL_OUTFIT and not p.motion_notes():
            self.set_stage(1)
        self.status("已选用立绘。")

    def sync_outfit_motions(self):
        p = self.project
        outfit = p.outfit(self.wardrobe_page.selected_id())
        if self.busy or not outfit.sprite or outfit.sprite != self.portrait_page.versions.currentData():
            return
        notes = p.motion_notes()
        keys = p.motion_sync_plan(outfit.sprite, notes)
        if not keys or not self.check_provider():
            return
        provider = self.provider
        self.prepare_queue({key: {outfit.sprite} for key in keys})
        self.set_stage(1)
        self.motion_page.tree.setCurrentItem(self.motion_page.items[keys[0]])
        self.start_job(lambda progress, cancelled: self.generate_clips(
            p, provider, [outfit], keys, notes, set(), progress, cancelled, sync=True),
            lambda count: self.status(f"「{outfit.name}」已同步 {count} 个动作。"), self.portrait_page.sync)

    def prepare_queue(self, pending):
        if not pending:
            return
        if 1 in self.pending_pages:
            self.motion_page.set_project()
            self.pending_pages.remove(1)
        self.motion_page.queue_motions(pending)

    def generate_clips(self, project, provider, outfits, keys, notes, revise, progress, cancelled, *, sync=False):
        count = 0
        if any("idle_sit" in MOTION_BY_KEY[k].dependencies for k in keys) and "idle_sit" not in revise:
            for outfit in outfits:
                frames = project.motion_paths("idle_sit", outfit.sprite)
                if not frames:
                    continue
                info_path = frames[0].parent / "generation.json"
                info = read_json(info_path)
                if info.get("pose_standard") == "side-left":
                    continue
                verified = audit_sitting_anchor(project, outfit.sprite, frames, provider, progress, cancelled)
                if verified:
                    write_json(info_path, {**info, "pose_standard": "side-left", "review": verified})
                else:
                    self.motion_started.emit("idle_sit", outfit.sprite)
                    saved_note = project.motion_notes().get("idle_sit", "")
                    version = make_motion(project, outfit.sprite, MOTION_BY_KEY["idle_sit"], provider, saved_note, progress, cancelled)
                    project.select_motion("idle_sit", version, outfit.sprite)
                    self.variant_ready.emit("idle_sit", outfit.sprite)
                    self.motion_saved.emit("idle_sit")
                    if sync:
                        keys = project.motion_sync_plan(outfit.sprite, notes)

        def render(key, outfit):
            def report(message):
                self.motion_progress.emit(key, outfit.sprite, f"{outfit.name} · {message}")
            return make_motion(project, outfit.sprite, MOTION_BY_KEY[key], provider,
                               notes.get(key, ""), report, cancelled)

        def requests():
            for key in keys:
                for index, outfit in enumerate(outfits):
                    yield key, outfit, index == len(outfits) - 1

        # Launch in queue order. Keep uncommitted results bounded, even if
        # the first request is slow. Only this coordinator publishes versions.
        todo = iter(requests())
        upcoming = next(todo, None)
        pending = deque()
        revisions, generated = {}, set()
        failure = None
        with ThreadPoolExecutor(max_workers=MAX_PARALLEL_MOTIONS, thread_name_prefix="motion") as pool:
            while upcoming or pending:
                while upcoming and len(pending) < MAX_PARALLEL_MOTIONS and not failure and not cancelled.is_set():
                    key, outfit, last = upcoming
                    blocked = (key, *MOTION_BY_KEY[key].dependencies)
                    if any(job[0] in blocked for job in pending):
                        break
                    if any(job[-1] and job[-1].done() and job[-1].exception() for job in pending):
                        break
                    future = None
                    if key in revise or not project.motion_paths(key, outfit.sprite):
                        self.motion_started.emit(key, outfit.sprite)
                        future = pool.submit(render, key, outfit)
                    pending.append((key, outfit, last, future))
                    upcoming = next(todo, None)
                if not pending:
                    break
                key, outfit, last, future = pending.popleft()
                if future:
                    try:
                        version = future.result()
                    except (RuntimeError, ValueError, OSError, MemoryError) as error:
                        # Stop dispatching. Keep other successful requests already
                        # in flight, so retrying won't charge for them again.
                        failure = failure or error
                        generated, revisions = set(), {}
                        continue
                    if key in revise:
                        revisions[outfit.sprite] = version
                    else:
                        project.select_motion(key, version, outfit.sprite)
                        self.variant_ready.emit(key, outfit.sprite)
                    generated.add(outfit.sprite)
                    count += 1
                if not last:
                    continue
                if revisions:
                    project.select_motion_versions(key, revisions)
                    self.variant_ready.emit(key, outfit.sprite)
                self.motion_saved.emit(key)
                if key == "idle_stand" and generated and not cancelled.is_set():
                    plan = transform_sync_plan(project, generated)
                    self.sync_transforms(project, plan, progress, cancelled)
                generated, revisions = set(), {}
        if cancelled.is_set():
            raise Stopped("已停止。已完成的动作已保存。")
        if failure:
            raise failure
        return count

    def submit_motions(self, keys, *, batch=False, trigger=None):
        p, page = self.project, self.motion_page
        outfits = [outfit for outfit in p.outfits() if outfit.sprite]
        if self.busy or not outfits or not keys:
            return
        coverage = p.motion_coverage()
        completed = set.intersection(*coverage.values())
        revise = set(keys) & completed if not batch else set()
        try:
            plan = generation_order(keys, completed, set(page.selected_keys()) | set(p.motion_notes()), batch=batch)
        except ValueError as error:
            self.status(str(error), True)
            return
        if not plan or not self.check_provider():
            return
        drafts = {key: page.draft(key).strip() for key in plan}
        if any(len(note) > 300 for note in drafts.values()):
            self.status("每个动作的调整提示词请控制在 300 字以内。", True)
            return
        provider = self.provider
        self.prepare_queue({key: {sprite for sprite, ready in coverage.items() if key in revise or key not in ready}
                            for key in plan})
        self.start_job(lambda progress, cancelled: self.generate_clips(
            p, provider, outfits, plan, drafts, revise, progress, cancelled),
            lambda count: self.status(f"已完成 {count} 组服装动作。"), trigger or (page.batch if batch else page.submit))

    def add_outfit(self):
        if self.busy:
            return
        name, accepted = ask_name(self, "添加服装", "服装名称", 32)
        if accepted and name:
            outfit_id = self.project.create_outfit(name)
            self.wardrobe_page.tabs.setCurrentIndex(0)
            self.wardrobe_page.refresh(outfit_id)
            self.status("请导入这套服装的半身照或全身照。")

    def submit_transform(self, source, target, note):
        p = self.project
        ready = {outfit.sprite for outfit in p.outfits() if outfit.sprite}
        if self.busy or source == target or not {source, target} <= ready:
            return
        if len(note) > 300:
            self.status("换装提示词请控制在 300 字以内。", True)
            return

        def task(progress, cancelled):
            return make_transform(p, source, target, None, note, progress, cancelled)

        def done(_):
            self.wardrobe_page.change_pair()
            self.status("已生成双向换装帧，可并排预览。")

        self.start_job(task, done, self.wardrobe_page.submit_transform)

    def sync_transforms(self, project, plan, progress, cancelled):
        for index, (source, target, note) in enumerate(plan, 1):
            def report(message):
                progress(f"同步换装 {index}/{len(plan)} · {message}")
            make_transform(project, source, target, None, note, report, cancelled)
            self.transform_saved.emit(source, target)
        return len(plan)

    def standing_changed(self, changed=None):
        """Manual changes use the same cancellable local task as the wardrobe."""
        if self.busy:
            return
        project = self.project
        plan = transform_sync_plan(project, changed)
        if plan:
            self.start_job(lambda progress, cancelled: self.sync_transforms(project, plan, progress, cancelled),
                           lambda count: self.status(f"已按当前站姿更新 {count} 组换装。"),
                           self.wardrobe_page.submit_transform)

    @Slot(str, str)
    def refresh_transform(self, source, target):
        wardrobe = self.wardrobe_page
        if {source, target} == {wardrobe.source.currentData(), wardrobe.target_sprite()}:
            wardrobe.change_pair()

    def wear_outfit(self, outfit_id):
        if self.busy:
            return
        if self.pet.project is self.project:
            if self.pet.switch_outfit(outfit_id):
                self.wardrobe_page.refresh_controls()
                self.status("已发起桌面换装。")
        else:
            self.project.set_desktop_outfit(outfit_id)
            self.pet_changed()
            self.status("已设为桌宠下次部署时穿着的服装。")

    def start_job(self, task, after, trigger):
        self.thread = QThread(self)
        self.worker = Worker(task)
        self.job_button = trigger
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
        self.job_progress("正在准备生成……")
        self.refresh_busy()
        self.thread.start()

    def job_progress(self, text):
        if self.worker is not None and not self.worker.cancelled.is_set():
            self.status(text)
            self.show_progress(text)

    def show_progress(self, text):
        if self.job_button is self.portrait_page.submit:
            self.portrait_page.preview.set_loading(text)
        elif self.job_button is self.wardrobe_page.submit_transform:
            self.wardrobe_page.player.set_loading(text)
        else:
            self.motion_page.progress = text
            self.motion_page.update_badge()

    def job_done(self, value):
        try:
            self.callback(value)
        except (OSError, ValueError) as error:
            self.job_failed(f"无法保存生成结果。{error}")

    def job_failed(self, message):
        self.status(message, True)

    def job_cleanup(self):
        self.show_progress("")
        self.thread = self.worker = self.callback = self.job_button = None
        if self.pet.project is self.project:
            self.pet.refresh_assets()
        if 1 not in self.pending_pages:
            self.motion_page.clear_queue()
        if self.stack.currentIndex() == 2:
            self.desktop_page.refresh()
        self.refresh_busy()
        if self.exit_pending:
            QApplication.quit()

    def cancel_job(self):
        if self.worker:
            self.worker.cancelled.set()
            self.refresh_busy()
            local = self.job_button is self.wardrobe_page.submit_transform
            message = "正在停止本地合成…" if local else "已请求停止，等待当前生图请求返回。已送出的请求可能计费。"
            self.status(message)
            self.show_progress(message)

    def refresh_busy(self):
        self.deploy_stop.setVisible(self.busy and self.stack.currentIndex() == 2)
        stopping = bool(self.worker and self.worker.cancelled.is_set())
        self.deploy_stop.setText("正在停止…" if stopping else "停止生成")
        self.deploy_stop.setEnabled(not stopping)
        self.back.setEnabled(not self.busy)
        self.config_button.setEnabled(not self.busy)
        if 1 not in self.pending_pages:
            self.motion_page.refresh_catalog()
        self.wardrobe_page.refresh_controls()

    def is_stop_button(self, control):
        if not self.busy:
            return False
        if self.job_button is control:
            return True
        portrait, motion = self.portrait_page, self.motion_page
        if control is portrait.submit:
            return self.job_button is not portrait.sync
        if control is motion.submit:
            return self.job_button not in (motion.batch, motion.complete)
        return control is self.wardrobe_page.submit_transform

    def activate_project(self, project):
        if not self.busy and self.pet.start(project):
            self.library.set("active_project", project.id)
            self.status(f"{project.name} 已部署到桌面。")
            return True
        return False

    def activate_pet(self):
        page = self.desktop_page
        switching = self.pet.project is not None and self.pet.project is not self.project
        scale, opacity, through = page.scale.value(), page.opacity.value(), page.through.isChecked()
        # Only a different pet has unapplied preview controls. On restart
        # use the restored window settings, never a stale copy from the UI.
        if self.activate_project(self.project) and switching:
            self.pet.set_scale(scale)
            self.pet.set_opacity(opacity)
            self.pet.set_through(through)

    def stop_pet(self):
        self.pet.stop()
        self.library.set("active_project", None)
        self.status("桌宠已收起。")

    def save_pet_defaults(self):
        if self.pet.save_defaults():
            self.desktop_page.save.setText("设置已保存")
            self.desktop_page.saved_timer.start()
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
        if self.pet.project and self.pet.project.id == self.project.id:
            self.pet.refresh_icon()
        self.desktop_page.refresh()

    def toggle_theme(self):
        dark = not self.dark
        try:
            self.library.set("theme", "dark" if dark else "light")
        except OSError as error:
            self.status(f"无法保存显示模式。{error}", True)
            return
        self.dark = dark
        apply_theme(dark)
        self.chrome.update_theme()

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

    def showEvent(self, event):
        super().showEvent(event)
        if self.apply_taskbar_identity:
            self.apply_taskbar_identity(self)

    def closeEvent(self, event):
        self.pet.flush_defaults()
        if self.busy and self.pet.project is None:
            event.ignore()
            self.showMinimized()
            return
        event.accept()
        if self.pet.project is None:
            QApplication.quit()
