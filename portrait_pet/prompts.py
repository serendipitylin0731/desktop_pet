from .catalog import IDLE_BREATH_FRAMES, TRANSFORM_COUNT, TRANSFORM_FRAME_MS, TRANSFORM_KEYS


PORTRAIT_PROMPT = (
    "只描绘图1的目标人物，图2的不同角色仅展示线条、眼睛高光和上色方式。"
    "图3的灰模确定三头身比例和站姿，头顶到下巴占全高三分之一，躯干和双腿占三分之二。"
    "保持适中的头部大小和清晰腿长。"
    "准确保留图1的脸型、发型发色、肤色、服装配色和神态。眼镜、胡须和饰品仅在原照可见时保留。"
    "保留眼睛的可见数量、睁闭状态和遮挡。闭眼保留眼睑弧线；刘海、眼罩或侧脸遮住的眼睛保持不可见。"
    "保留全身照的裤裙与鞋；半身照按上衣风格合理补全。"
    "采用图2细而柔和的深棕线稿、精细发丝、暖调肤色和克制的柔和阴影，二维手绘贴纸风。"
    "仅对睁开且可见的眼睛描绘玻璃感高光。身体正面自然站立，保留图1头部朝向，双臂放松，人物居中，头顶到鞋底全部入画，四周留白。"
    "背景为无渐变的荧光洋红色 #FF00FF，蓝红同样鲜亮，禁止地面、地影、道具、文字、边框。"
    "除背景外避免使用荧光洋红，贴近原服装色但降低其饱和度。"
)


def portrait_prompt(note, selected, previous):
    prompt = PORTRAIT_PROMPT
    if selected:
        prompt += " 仅绘制图1中清晰的选中人物，忽略周围虚化的人物和背景。"
    if previous:
        prompt += " 图4是上一版立绘，仅参考其画法。脸部细节、发型、表情、服装和配饰始终以本次图1为准。"
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt


def playback_timing(frame_ms, count):
    return (f"成品每帧停留 {frame_ms} 毫秒（约 {1000 / frame_ms:.1f} 帧/秒），"
            f"全段 {count} 帧，播放时长 {count * frame_ms / 1000:.2f} 秒。")


def motion_prompt(motion, note):
    if motion.is_idle:
        pose = "正面自然站立，双脚着地" if motion.key == "idle_stand" else "正面坐在地面，双手轻抱弯曲的膝盖"
        return (
            f"绘制图1角色的待机关键帧，人物{pose}。图2灰模只参考姿态和排版。"
            "正方形纯洋红 #FF00FF 画布，严格左右两栏，每栏一个完整人物，头脚留白，无字、无格线、无投影。"
            "左栏自然睁开双眼。把左栏原样复制到右栏，只将双眼轻闭成自然细弧。"
            "头部、发丝、视线朝向、嘴形、胡须、眼镜、衣服、手脚位置、尺寸和颜色都要逐像素对齐。"
            f"播放器每帧 {motion.frame_ms} 毫秒（约 {1000 / motion.frame_ms:.1f} 帧/秒），"
            f"全段 {motion.count} 帧，播放时长 {motion.count * motion.frame_ms / 1000:.2f} 秒，"
            f"每次呼吸 {IDLE_BREATH_FRAMES * motion.frame_ms / 1000:.2f} 秒。"
            f"{motion.timing_hint} 工坊会在同一姿态上合成呼吸；两栏维持相同呼吸相位。"
            + (f" 本次调整：{note.strip()}" if note.strip() else "")
        )
    start, end = motion.postures
    layout = "2列2行的四张关键姿势" if motion.keyframes else "4列4行的16帧连续动作"
    if motion.key == "stretch":
        layout = "3列3行的九张连续抬臂原画"
    prompt = (
        f"绘制同一角色的透明贴纸动作原画，严格{layout}，从左至右逐行排列。"
        "图1是当前服装的起始待机全身原图。图2只规定各格的动作轨迹。"
        "每格沿用图1的镜头距离、头宽、四肢长度、脸、发型和衣着，头顶到双鞋完整入画，"
        "不裁腿、不画半身，不因伸手而缩小人物或水平移位。"
        "各格同样大小、无边框与文字，纯洋红 #FF00FF 背景，格间留白。"
        f"{playback_timing(motion.frame_ms, motion.count)}动作：{motion.direction} 节奏：{motion.timing_hint}"
    )
    if motion.keyframes:
        numbers = "、".join(str(i + 1) for i in motion.keyframes)
        prompt += f" 各格依次对应最终第{numbers}帧；第一格复制图1。其余间隔由播放器素材制作程序补出。"
    else:
        prompt += f" 画第 1–{motion.count} 帧。首末两格均复制图1。"
    if start != end:
        prompt += (" 图3是最终的待机全身原图，第四格复制图3。第二格完成约三分之一的屈伸，"
                   "第三格完成约三分之二。沿同一竖直路径逐渐移动髋部，双脚始终接地，禁止提前坐稳或提前站直。")
    if motion.key in ("wave", "sit_wave"):
        prompt += (" 图2赭色手是唯一挥动的手。四格分别画自然放下、抬起经过胸侧、耳侧举起张开的手掌、"
                   "同一只手向外轻摆。掌心朝观众，五指自然分开，禁止握拳或双手交叠。肘和手始终在同侧。"
                   "另一臂、头部、双脚和身体中轴与图1重合，只有这一臂发生变化。")
    elif motion.key == "surprised":
        prompt += " 四格画连续上行的半程：放松、略微抬手、双手接近脸颊、双手停稳且嘴呈小圆形。嘴的中心始终对齐，眼睛全程睁开，不插入闭眼、微笑或第二次张嘴。回程由程序生成。"
    elif motion.key == "stretch":
        prompt += " 九格只画抬臂上行的半程，逐步从双臂垂下、向外展开、屈肘、经过肩侧到向头顶上方舒展。第八和第九格在顶点轻停，回程由程序逆序播放。脚尖朝向、两鞋间距和裙裤下摆保持图1原样，全程不踮脚。"
    elif motion.key in ("sit_pout", "sit_doze"):
        prompt += " 逐格复制图1坐姿、双膝、鞋尖和坐地接触点。四格仅逐渐改变嘴型或眼睑、头部轻点，全程不得切为站姿或近景。"
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt


def transform_prompt(note):
    numbers = "、".join(str(index + 1) for index in TRANSFORM_KEYS)
    prompt = (
        "制作供逐帧叠加的换装绸带特效素材。图1和图2是完整的起始与目标形象，只用于参考手绘线条、"
        "光影和配色。人物已在另外的图层，画布中只绘制独立的绸带，不画人物、头发、衣服或支架。"
        "严格照图3的九宫格排版：正方形纯亮洋红 #FF00FF 画布，三列三行，每格中央仅一条横向舒展的"
        "浅金色丝绸。两端向后轻卷，中段有窄细的布边，正反面有细腻的色差和缎面高光。"
        "九格为同一条带子的连续微小变化，第一格到第九格柔和地翻折一次，避免突然打结、绕圈或更换装饰。"
        "每条绸带均横向占格宽的约75%，弯曲后的总高度为格高的8%至18%，形态细长、边缘清楚，"
        "端点完整并留足空白。无格线、文字、阴影、人物或整幅场景。"
        f"{playback_timing(TRANSFORM_FRAME_MS, TRANSFORM_COUNT)}"
        f"九格对应成品第{numbers}帧，程序会让绸带从脚边移至头顶，首末画面由两张原立绘提供。"
    )
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt
