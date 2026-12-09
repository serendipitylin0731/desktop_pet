# 映宠工坊

从半身或全身照片制作三头身 Q 版桌宠的 Windows 工作台。生图由火山方舟 Seedream 完成，桌宠播放带透明通道的逐帧 PNG。

## 安装与使用

1. 下载并运行 Windows x64 安装包。安装向导中可勾选「登录 Windows 后自动启动桌宠」。[下载安装包](https://github.com/serendipitylin0731/desktop_pet/releases/latest)
2. 打开工作台左下角的「生图设置」，填写火山方舟 API Key，默认使用 Seedream 5.5。Windows 可用当前账户的加密保护保存该密钥。
3. 导入静态 JPG、PNG 或 WebP。每张不超过 20 MB，最短边至少 128 px，总像素不超过 3600 万。若有多人，点「涂抹选人」，覆盖目标的脸、上衣和可见手脚，再生成立绘。可追加提示词，也可参考上一版重新生成。选用满意的立绘以解锁动作。
4. 选择一个动作预览或勾选多个动作生成。每种动作的提示词和生成版本独立保存。可逐帧查看、播放、放大和切回历史版本。
5. 到「放到桌面」启动桌宠。没有站立待机时可先使用立绘，生成坐姿待机后解锁站坐切换。桌宠启动后关闭工作台，桌宠仍驻留在通知区域。

照片在本机导入和涂抹。点击生成时，所需参考图和提示词会发送至火山方舟，生图可能按张计费。15 种动作共 304 帧，待机各 48 帧，其他动作各 16 帧。每 16 帧请求一张图，处理后逐帧保存。工作台不自动重试付费请求。项目和素材保存于 `%LOCALAPPDATA%\YingPetStudio`，卸载保留项目文件。

## 桌宠交互

- 左键拖动，单击随机动作。右键选择动作、姿势、大小、透明度、窗口穿透和退出。
- 站立与坐姿保持 90 ms 帧间隔，姿势内随机动作间隔为 18–40 秒，自动坐下或起立间隔为 90–180 秒。生成相应过渡图片后会播放平滑切换。
- 大小为 50%、75%、100%、125%、150%、200%，默认画布 240 px。透明度为 30%、50%、60%、70%、80%、90%、100%。
- 托盘右键菜单可控制桌宠，双击托盘可关闭窗口穿透。托盘默认使用站立第 1 帧，可选择自己的静态图标。
- 「设为默认启动项」保存桌宠的位置、大小、透明度和窗口穿透。安装时启用自动启动后，登录 Windows 会恢复上次正在使用的桌宠。

## 开发和打包

需要 64 位 Windows、Python 3.10–3.13 和 Inno Setup 7。运行时无需另外安装 Python。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe main.py
powershell -NoProfile -ExecutionPolicy Bypass -File installer/build.ps1 -Python .\.venv\Scripts\python.exe
```

构建脚本先执行测试，再生成 `dist/YingPetStudio-Setup-1.0.0-x64.exe`。可通过 `-InnoCompiler` 指定 `ISCC.exe` 的路径。源码运行支持 `.env` 或环境变量中的 `ARK_API_KEY`、`DOUBAO_API` 和 `DOUBAO_MODEL`。安装包需在工作台中配置密钥，或通过系统环境变量提供。项目的 `.env` 与 `images/` 不参与构建。

自动化测试通过合成图像覆盖选人、透明边缘、动作精确帧数、版本切换、生成取消和本机桌宠控制。联网验证使用的照片为独立合成图像。Seedream 参数见 [火山方舟图片生成 API](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)。
