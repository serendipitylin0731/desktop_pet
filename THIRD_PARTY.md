# 第三方组件与参考素材

宠映工坊使用 Python、PySide6 Essentials（Qt for Python）、Shiboken、Pillow、NumPy、SciPy 和 OpenCV，并由 PyInstaller 构建。Windows 源码启动时使用 pywin32 配置任务栏名称、图标和固定快捷方式。Windows 安装目录的 `_internal/licenses` 保存随包分发的许可文本。

Qt 和 Shiboken 的运行库以独立文件随应用分发，可根据随附的 LGPL 条款替换相应的兼容库。获取对应版本的源代码及许可信息，请参阅 [Qt 6.10.2 源代码发行目录](https://download.qt.io/archive/qt/6.10/6.10.2/) 和 [Qt for Python 源代码仓库](https://code.qt.io/cgit/pyside/pyside-setup.git/)。

桌宠的动作分类、帧数和运行方式参考了项目所有者提供的桌宠。`assets/style.png` 是由合成照片生成的风格样图。`assets/poses/` 是由 `scripts/draw_pose_guides.py` 绘制的中性姿态模板。
