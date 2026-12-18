from dataclasses import dataclass
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FRAME_MS = 90
GESTURE_COUNT = 16
GESTURE_FRAME_MS = FRAME_MS
SEATED_REACHES = ("sit_heart", "sit_glasses", "sit_chin")
LEGACY_GESTURE_COUNT = 32
POSTURE_FRAME_MS = 45
POSTURE_COUNT = 32
LEGACY_POSTURE_INTERVALS = {16: 90, 40: 40}
IDLE_FRAME_MS = 160
IDLE_BREATH_FRAMES = 24
IDLE_BLINK_FRAMES = (10, 32)
TRANSFORM_FRAME_MS = 50
TRANSFORM_COUNT = 35
LEGACY_TRANSFORM_INTERVALS = {16: 70, 25: 70}
BASE_SIZE = 240
MEAN_INTERVALS = {"action": 29, "posture": 135, "outfit": 300}
INTERVAL_LIMITS = (1, 86400)
SCALE_RANGE = (50, 200)
OPACITY_RANGE = (30, 100)


def transform_interval(count):
    return LEGACY_TRANSFORM_INTERVALS.get(count, TRANSFORM_FRAME_MS)


def percent_value(value, limits):
    if type(value) is not int:
        return 100
    return max(limits[0], min(value, limits[1]))


@dataclass(frozen=True)
class Motion:
    key: str
    label: str
    group: str
    count: int
    direction: str
    timing_hint: str

    @property
    def is_idle(self):
        return self.key in ("idle_stand", "idle_sit")

    @property
    def is_transition(self):
        return self.key in ("stand2sit", "sit2stand")

    @property
    def dependencies(self):
        if self.is_idle:
            return ()
        if self.is_transition:
            return ("idle_stand", "idle_sit")
        return ("idle_sit",) if self.group == "坐姿动作" else ("idle_stand",)

    @property
    def postures(self):
        if self.key == "stand2sit":
            return "idle_stand", "idle_sit"
        if self.key == "sit2stand":
            return "idle_sit", "idle_stand"
        pose = "idle_sit" if self.key == "idle_sit" or self.group == "坐姿动作" else "idle_stand"
        return pose, pose

    @property
    def keyframes(self):
        if self.is_transition:
            # Preserve the contact, recovery and seated drawings on reversal.
            down = (0, 4, 8, 12, 16, 20, 24, 28, 31)
            if self.key == "sit2stand":
                return tuple(self.count - 1 - i for i in reversed(down))
            return down
        if self.is_idle:
            return ()
        if self.key in ("stretch", "jump", "cheer", "wave", "sit_wave", *SEATED_REACHES):
            # Direct drawings for large arm travel, including the wrist turn.
            return tuple(range(9))
        if self.key == "kiss":
            return (0, 1, 3, 5, 6, 8, 10, 12, 14)
        if self.key == "sit_rock":
            return (0, 4, 8, 11)
        if self.key in ("glasses", "sit_clap", "heart", "surprised"):
            return tuple(range(9))
        return (0, 2, 4, 6)

    @property
    def frame_ms(self):
        if self.is_idle:
            return IDLE_FRAME_MS
        if self.is_transition:
            return POSTURE_FRAME_MS
        return GESTURE_FRAME_MS

    def interval_for(self, count):
        # Posture changes and gestures have independent timing histories.
        if self.is_transition:
            return LEGACY_POSTURE_INTERVALS.get(count, self.frame_ms)
        if count == LEGACY_GESTURE_COUNT and not self.is_idle:
            if self.key == "sit_doze":
                return 80
            return 60 if self.key in ("stretch", "sit_rock") else 45
        return self.frame_ms


MOTIONS = (
    Motion("idle_stand", "站立待机", "待机与切换", 48, "自然站立，轻微呼吸，偶尔眨眼；首尾姿态一致。",
           "双脚固定，胸肩随呼吸轻微起伏，每轮分开轻眨两次眼。"),
    Motion("idle_sit", "坐姿待机", "待机与切换", 48, "侧坐在地面上，双膝与鞋尖一起朝画面左前方，轻微呼吸与眨眼；首尾姿态一致。",
           "双手抱膝，臀部和鞋尖固定，胸肩轻微起伏，每轮分开轻眨两次眼。"),
    Motion("stand2sit", "站立 → 坐下", "待机与切换", POSTURE_COUNT, "从自然站立缓缓下蹲，最后侧坐在地面并抱膝。",
           "先前倾屈膝，髋向后沉入深蹲，转膝时单手撑地，臀部着地后收手抱膝。"),
    Motion("sit2stand", "坐姿 → 站起", "待机与切换", POSTURE_COUNT, "从侧坐抱膝姿势缓缓起身，最后自然站立。",
           "松开膝盖，单手撑地抬髋，重心前移到脚掌上方，深蹲转半蹲，伸膝后站稳。"),
    Motion("jump", "跳跃", "站立动作", GESTURE_COUNT, "自然站立，屈膝蓄力，向上轻跳，双脚着地，恢复站立。",
           "蓄力时膝盖逐渐弯曲，离地后沿同一弧线升降，落地先屈膝再站稳。"),
    Motion("nod", "点头", "站立动作", GESTURE_COUNT, "保持站立，小幅低头点头再复位，肩膀和脚底稳定。",
           "用下巴画一条短弧，最低处略停一拍，再沿原路径抬头。"),
    Motion("heart", "比心", "站立动作", GESTURE_COUNT, "保持站立，抬起双手在胸前比心，稍停，再放下。",
           "双手从两侧逐帧靠近胸前，指尖相接后稍停，再循原路放下。"),
    Motion("kiss", "飞吻", "站立动作", GESTURE_COUNT, "保持站立，手指贴近嘴唇，往前轻送飞吻，再复位。",
           "先让手指靠近嘴唇，再舒展手掌向前送出，肩线和脚底保持稳定。"),
    Motion("glasses", "推眼镜", "站立动作", GESTURE_COUNT, "保持站立，手抬至鼻梁轻推眼镜，再放下；没有眼镜则轻碰鼻梁。",
           "手指沿短弧靠近鼻梁，轻推时只动指尖，随后沿原路放手。"),
    Motion("wave", "挥手", "站立动作", GESTURE_COUNT, "一只手抬到耳朵旁，手掌向前，轻轻挥两次，放回身侧。",
           "上臂缓缓抬起后保持稳定，主要用手腕沿小弧线摆动，换向时收小位移。"),
    Motion("stretch", "伸懒腰", "站立动作", GESTURE_COUNT, "双手伸过头顶向外舒展，闭眼深呼吸，再回到自然站姿。",
           "双肘先弯再伸，手掌接近头顶时减速，伸展后逐渐放松。"),
    Motion("cheer", "欢呼", "站立动作", GESTURE_COUNT, "笑着举起双拳做出庆祝姿势，轻轻踮脚，然后放下双手。",
           "两只拳头连续上举，脚跟随上举轻抬，再缓缓落稳。"),
    Motion("surprised", "惊讶", "站立动作", GESTURE_COUNT, "双手短暂抬向脸颊，眼睛睁大、嘴微张，稍后放松复位。",
           "双手逐渐抬到脸侧，嘴只张开一次，在顶点停两帧，再沿原路缓缓合上。"),
    Motion("sit_nod", "点头", "坐姿动作", GESTURE_COUNT, "抱膝坐姿，轻轻低头点头后复位。",
           "抱膝的手固定在膝上，下巴小幅压低后缓缓回正。"),
    Motion("sit_pout", "嘟嘴", "坐姿动作", GESTURE_COUNT, "保持坐姿，微微鼓脸嘟嘴，表情渐渐恢复。",
           "嘴角逐帧收拢，两颊渐鼓再渐松，头和肩保持稳定。"),
    Motion("sit_heart", "比心", "坐姿动作", GESTURE_COUNT, "保持坐姿，双手离开膝盖在胸前比心，再抱膝。",
           "双手从膝上逐渐抬到胸前，指尖接触后略停，再落回膝上。"),
    Motion("sit_glasses", "推眼镜", "坐姿动作", GESTURE_COUNT, "保持坐姿，抬手轻推眼镜后复位；没有眼镜则轻碰鼻梁。",
           "托膝的一侧固定，另一只手沿短弧靠近镜框，轻推后放回。"),
    Motion("sit_doze", "打瞌睡", "坐姿动作", GESTURE_COUNT, "抱膝坐着，眼皮慢慢合上，头向下点，短暂睡着后苏醒。",
           "眼皮渐合，头随困意小幅垂下，抬头和睁眼分两拍完成。"),
    Motion("sit_rock", "抱膝摇晃", "坐姿动作", GESTURE_COUNT, "抱紧双膝，头颈、肩背和上身一起轻摆，最后回正。",
           "以坐骨为支点，向左微倾、过中线、向右微倾再回正。手掌贴膝，臀部与双脚不动。"),
    Motion("sit_wave", "招手", "坐姿动作", GESTURE_COUNT, "一手搭在膝盖上，另一手抬起挥动两次，最后回到抱膝姿势。",
           "坐稳并保持肩膀平稳，抬手后仅用腕部左右轻摆，再缓缓放回。"),
    Motion("sit_clap", "鼓掌", "坐姿动作", GESTURE_COUNT, "保持坐姿，双手在胸前合拢又分开两次，随后放回膝盖。",
           "合掌和分掌都画出中间位置，两手接触时短暂停留。"),
    Motion("sit_chin", "托腮", "坐姿动作", GESTURE_COUNT, "肘搭膝盖，手掌沿短弧托住脸颊，稍停后松手回到侧坐待机。",
           "先稳住肘部，再让掌心靠近脸颊，头与视线保持稳定，松手时原路放下。"),
)
MOTION_BY_KEY = {motion.key: motion for motion in MOTIONS}


def generation_order(requested, completed, queued, *, batch):
    """Return a unique dependency-first plan, retaining explicit single-action revisions."""
    plan = []

    def add(key):
        if key in plan:
            return
        for dep in MOTION_BY_KEY[key].dependencies:
            if dep not in completed:
                if dep not in queued:
                    raise ValueError(f"制作「{MOTION_BY_KEY[key].label}」前，请先勾选或完成「{MOTION_BY_KEY[dep].label}」。")
                add(dep)
        plan.append(key)

    for key in requested:
        if not batch or key not in completed:
            add(key)
    return plan
