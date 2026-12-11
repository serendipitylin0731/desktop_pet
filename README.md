# 宠映工坊

从真人半身或全身照片制作三头身 Q 版桌宠。工作台使用火山方舟 Seedream 生成立绘、动作和换装图片，桌宠逐帧播放透明 PNG。

[下载 Windows x64 安装包](https://github.com/serendipitylin0731/desktop_pet/releases/latest)

## 从照片到桌宠

### 1. 给桌宠起名

安装后打开工作台，在「添加桌宠」中输入名字。已经做好的角色都在首页，点击「打开控制台」继续编辑，或点击「切换到桌面」直接替换当前角色。正在运行的桌宠会置顶。

![首页中置顶的小岚、可以一键切换的阿远和添加桌宠卡片](docs/previews/home.png)

首次生图前，在「生图设置」中填写火山方舟 API Key。默认使用 Seedream 5.5，Windows 支持用当前账户加密保存密钥。以下示例的照片和角色都来自独立的合成测试素材。

### 2. 导入照片，选用立绘

点击「照片与立绘」里的「导入照片」，在 Windows 资源管理器的文件选择窗口中选择半身或全身照。支持 JPG、PNG、WebP，单张最多 20 MB，最短边至少 128 px，总像素不超过 3600 万。多人照可以开启「涂抹选人」，用鼠标涂亮目标的脸、衣服和可见的手脚。半身照会按人物的穿着补全下装。

![合成双人照片中选中的人物与生成的黄色外套 Q 版立绘](docs/previews/portrait.png)

想保留某个细节，可以勾选「参考预览中的版本」，输入诸如“保留短发弧度，外套袖口再宽一点”，再点「生成立绘」。点击「选用此立绘」后，就能制作动作、添加服装或直接部署。

生成期间，窗口底部的转圈动画旁会显示当前步骤。点击「停止生成」后，转圈会持续到当前请求结束。

### 3. 制作动作

在「动作帧」选择服装，再从站立、坐姿或姿势切换分类中挑选动作。用「生成当前动作」先试一个，或勾选多个一起生成。点时间轴缩略图查看单帧，点「播放」检查连续动作。每种服装、动作的提示词和生成版本分别保存。

<details>
<summary>查看全部 23 项动作预设</summary>

| 分类 | 动作 |
| --- | --- |
| 待机与切换 | 站立待机、坐姿待机、站立 → 坐下、坐姿 → 站起 |
| 站立动作 | 跳跃、点头、比心、飞吻、推眼镜、挥手、伸懒腰、转身回望、欢呼、惊讶 |
| 坐姿动作 | 点头、嘟嘴、比心、推眼镜、打瞌睡、抱膝摇晃、招手、鼓掌、托腮 |

</details>

预设右侧的青绿色圈表示这套服装已有该动作，左侧的陶土色勾表示待生成。已生成的动作也可以再次勾选。预览和桌宠使用相同的播放速度。站立和坐姿待机每帧 160 毫秒，每 3.84 秒轻轻呼吸一次，每 7.68 秒眨一次眼，闭眼持续一帧。挥手、跳跃等动作每帧 90 毫秒。预览会循环，桌宠做完一次挥手、跳跃等动作后会回到待机。

<img src="docs/previews/idle.webp" width="330" alt="卷发牛仔外套站立、薄荷夹克抱膝坐地，按桌面实际速度呼吸和眨眼">

生图时，工坊会将实际帧率、总时长和本张对应的帧号告诉模型，并附上所选动作的节奏提示。比如挥手时固定上臂，让手腕沿小弧线摆动。每种待机只生成一张睁眼、闭眼并排的关键帧图。工坊保留睁眼姿态，用闭眼图的眼部和上半身的微小起伏合成循环，脚底固定。其他设备上已有的旧版待机可以点击「生成当前动作」更新，旧版本仍可在下拉框选回。提示词框里可以进一步调整幅度或停顿。

![薄荷探险套装的挥手动作带有已生成圈标，伸懒腰已勾选待生成，右侧为挥手的逐帧预览](docs/previews/motions.png)

23 种动作共 432 帧。站立和坐姿待机各 48 帧，其余动作各 16 帧。每种动作请求一张图，最终保存为逐帧透明 PNG。下图是从实际生成帧导出的挥手预览。

<img src="docs/previews/wave.webp" width="220" alt="小岚穿薄荷色夹克抬手挥动的循环动画">

### 4. 添加服装，生成换装过程

在「衣柜」点击「添加服装」，为套装命名并输入上衣、下装、鞋子等描述。服装立绘满意后，切到「变装帧」，指定从哪套换到哪套。可以在提示词中调整换装表现，例如让绸带从鞋面扫到肩膀。

![衣柜中从原始服装换到薄荷探险套装的变装时间轴](docs/previews/wardrobe.png)

换装预览和桌面换装都按每帧 70 毫秒播放 16 帧，首尾分别使用两套服装的立绘。已有过渡也可倒放。尚未制作过渡的服装可以直接切换。

<img src="docs/previews/outfit-change.webp" width="220" alt="浅金绸带从下往上扫过，小岚从黄色外套换成薄荷色夹克">

### 5. 部署到桌面

在「放到桌面」预览并启动桌宠，也可以从首页部署。只有立绘时，桌宠先以静态形象出现。切换角色保留当前显示大小和位置，关闭工作台后仍可使用托盘菜单。

<details>
<summary>查看桌面运行设置</summary>

![放到桌面页面中的大小、透明度、窗口穿透、托盘图标和启动按钮](docs/previews/desktop.png)

</details>

照片在本机导入和涂抹。点击生成时，所需参考图和提示词会发送至火山方舟，生图可能按张计费。Windows 数据保存在 `%LOCALAPPDATA%\YingPetStudio`，升级可直接读取旧桌宠，卸载保留用户素材。

## 桌宠交互

- 左键拖动，单击播放随机动作，右键选择动作、服装、姿势、大小、透明度、窗口穿透或退出。
- 普通动作沿用原桌宠的每帧 90 毫秒，16 帧约 1.44 秒。随机动作间隔为 18–40 秒。生成坐姿待机后解锁站坐切换，自动切换间隔为 90–180 秒。[原桌宠的动画设置](https://github.com/serendipitylin0731/desktop_pet_ice/blob/7e39303fcacd00a2f0daae5899ff64c5ad8459ab/main.py#L21-L24)
- 默认画布为 240 px，支持 50%、75%、100%、125%、150%、200% 缩放。透明度可选 30%、50%、60%、70%、80%、90%、100%。
- 工作台使用应用 logo。通知区域默认使用桌宠的站立首帧，也可在「放到桌面」选择自己的图标。双击托盘图标可以恢复窗口穿透后的交互。[查看 Windows 任务栏效果](docs/previews/taskbar.png)
- 「保存为默认启动项」保存位置、大小、透明度和窗口穿透。Windows 安装向导可勾选「登录 Windows 后自动启动桌宠」。启用后登录 Windows 会恢复上次部署的桌宠，工作台最小化。

## 在当前工作区启动

在 WSL 中进入仓库根目录，运行：

```bash
python3 main.py
```

WSL 启动器会调用 Windows Python 加载当前工作区的代码。窗口使用 Windows 原生任务栏、系统箭头光标和资源管理器文件选择器。已有桌宠继续保存在 `~/.local/share/YingPetStudio`，也支持原来的 `YINGPET_DATA_DIR`。

首次配置时，需要 Windows 已安装 64 位 Python 3.10–3.13，并启用 WSL 的 Windows 程序互操作。以下以 Python 3.10 为例。在 WSL 的仓库根目录执行一次，可将 `-3.10` 换为已安装的支持版本。

```bash
py.exe -3.10 -m venv "$(wslpath -w "$PWD/.venv-win")"
.venv-win/Scripts/python.exe -m pip install --no-cache-dir -r "$(wslpath -w "$PWD/requirements.txt")"
```

直接从 Windows 运行源码需要 64 位 Windows 和 Python 3.10–3.13。构建安装包另需 Inno Setup 7。安装包用户无需另装 Python。

```powershell
python -m venv .venv-win
$python = ".\.venv-win\Scripts\python.exe"
& $python -m pip install --no-cache-dir -r requirements-build.txt
& $python main.py
powershell -NoProfile -ExecutionPolicy Bypass -File installer/build.ps1 -Python $python
```

项目内的 `.venv/`（Linux）、`.venv-win`（Windows）和 `dist/`（安装包）均由 Git 忽略。README 配图保存在 `docs/previews/`。

单独跑测试可使用 `& $python -B -m unittest discover -s tests -v`。构建脚本先执行测试，安装包默认写入 `dist/`，中间文件在系统临时目录中生成并在结束后清理。可用 `-WorkspaceDir` 指定其他仓库外目录，用 `-InnoCompiler` 指定 `ISCC.exe`。源码运行支持 `.env` 或环境变量中的 `ARK_API_KEY`、`DOUBAO_API` 和 `DOUBAO_MODEL`。安装包可在工作台配置密钥，或通过环境变量提供。`.env` 和 `images/` 均不参与构建。

测试和预览使用独立合成角色。自动化测试覆盖人物选择、透明边缘、帧数、版本切换、生成取消、换装首尾衔接、首页部署、旧桌宠兼容和桌面控制。[火山方舟图片生成 API](https://docs.volcengine.com/docs/ark/image-generation-api?lang=zh)
