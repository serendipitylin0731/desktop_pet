from .catalog import IDLE_BREATH_FRAMES, TRANSFORM_COUNT, TRANSFORM_FRAME_MS


PORTRAIT_PROMPT = (
    "只描绘图1的目标人物，图2的不同角色仅展示线条、眼睛高光和上色方式。"
    "图3的灰模确定三头身比例和站姿，头顶到下巴占全高三分之一，躯干和双腿占三分之二。"
    "保持适中的头部大小和清晰腿长。"
    "准确保留图1的脸型、发型发色、肤色、服装配色和神态。眼镜、胡须和饰品仅在原照可见时保留。"
    "保留全身照的裤裙与鞋；半身照按上衣风格合理补全。"
    "采用图2细而柔和的深棕线稿、精细发丝、暖调肤色、玻璃感大眼、克制的柔和阴影，二维手绘贴纸风。"
    "正面自然站立，双臂放松，人物居中，头顶到鞋底全部入画，四周留白。"
    "背景为无渐变的荧光洋红色 #FF00FF，蓝红同样鲜亮，禁止地面、地影、道具、文字、边框。"
    "除背景外避免使用荧光洋红，贴近原服装色但降低其饱和度。"
)


def portrait_prompt(note, selected, previous):
    prompt = PORTRAIT_PROMPT
    if selected:
        prompt += " 仅绘制图1中清晰的选中人物，忽略周围虚化的人物和背景。"
    if previous:
        prompt += " 图4是上一版立绘，沿用其中未要求修改的细节和配色。"
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt


def playback_timing(frame_ms, count):
    return (f"播放器按行连续播放，每格停留 {frame_ms} 毫秒（约 {1000 / frame_ms:.1f} 帧/秒），"
            f"全段 {count} 帧，播放时长 {count * frame_ms / 1000:.2f} 秒。"
            "一格只推进一个帧间隔，行末到下一行首格也沿同一轨迹衔接。")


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
    prompt = (
        "生成一张游戏动画精灵表，严格4列4行16格，行优先。图1是人物设定：每格必须是图1同一个人，"
        "锁定三头身比例、发型、五官、衣服、鞋、描线和颜色。图2是精确的4×4动作模板："
        "图2的灰模只标示姿态、动作幅度、脚底高度和时间顺序。逐格用图1的人物替换灰模，"
        "保留图1的自然神态和细节，图2的人体线条和颜色不描入成品。"
        "满画面清一色亮洋红 #FF00FF，均匀正方形网格无边线、无间隔、无编号，"
        "每格一位完整人物，与相邻格分开，保留充足内边距，无边框、台面、影子、文字。"
        f"{playback_timing(motion.frame_ms, motion.count)}"
        f"本张画全段的第 1–{motion.count} 帧。"
        "固定镜头、人物比例和视角。用连续的小步位移画出动作路径，起动、转向和收势时减小步幅，"
        "只有参与动作的关节和衣摆随之移动。"
        f"动作：{motion.direction} 节奏参考：{motion.timing_hint}"
    )
    for number, key in enumerate(motion.dependencies, 3):
        pose = "抱膝坐姿" if key == "idle_sit" else "自然站姿"
        prompt += f" 图{number}是当前服装已完成的{pose}，对应姿势沿用它的人物比例、着地点和轮廓。"

    if motion.key in ("wave", "sit_wave"):
        resting = "膝上" if motion.key == "sit_wave" else "身侧"
        prompt += (f" 图2赭色前臂标识整套动作唯一挥动的手，它在每格都在画面同一侧。另一只手全程放在{resting}。"
                   "第1至4格从原位经腰、胸逐渐抬手，第5至12格手肘停稳、手腕小幅往返，"
                   "第13至16格沿同侧收手。逐格跟随该格标记的位置，发缝和衣襟朝向全程相同，成图保留原衣色。")
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt


def outfit_prompt(name, note):
    return (
        "编辑图1的桌宠全身立绘，只换衣服、鞋和描述中明确要求的配饰。"
        "人物的脸型、发型、发色、肤色、眼镜、表情、三头身、站姿、构图、深棕线稿和柔和阴影保持一致。"
        "只画正面站立的一个人，居中，头顶到鞋底完整保留，四周留空。"
        "用均匀荧光洋红 #FF00FF 背景，禁止文字、道具、地影。"
        f" 服装名称 {name}。服装细节 {note.strip()}。"
    )


def transform_prompt(note):
    prompt = (
        "生成严格4列4行的16帧同角色变装精灵表，行优先。图1是起始套装，图2是最终套装，"
        "图3灰模只参考绸带由脚边扫到肩膀的分镜与时序。全程锁定人物身份、脸、站姿、比例、"
        "角度、脚底和中心。第1至3格按图1，第4至7格浅金绸带向上扫过并逐段换装，"
        "第8至12格显示图2的衣着渐进显现，最后4格完整穿图2套装且绸带消失。脸始终清晰。"
        "每格一个完整人物，四周足够留空，画布纯亮洋红 #FF00FF，无格线、数字、说明、影子。"
        f"{playback_timing(TRANSFORM_FRAME_MS, TRANSFORM_COUNT)}"
        "让绸带沿同一路径逐帧移动，服装仅在绸带扫过的位置改变。"
        "第2格从起始立绘轻轻起动，第15格收势贴近最终立绘，镜头和人物轮廓稳定。"
    )
    if note.strip():
        prompt += f" 本次调整：{note.strip()}"
    return prompt
