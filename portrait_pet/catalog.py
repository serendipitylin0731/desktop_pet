from dataclasses import dataclass
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FRAME_MS = 90
BASE_SIZE = 240
ACTION_INTERVAL = (18, 40)
SWITCH_INTERVAL = (90, 180)
SCALE_OPTIONS = (50, 75, 100, 125, 150, 200)
OPACITY_OPTIONS = (100, 90, 80, 70, 60, 50, 30)


@dataclass(frozen=True)
class Motion:
    key: str
    label: str
    group: str
    count: int
    direction: str


MOTIONS = (
    Motion("idle_stand", "站立待机", "待机与切换", 48, "自然站立，轻微呼吸，偶尔眨眼；首尾姿态一致。"),
    Motion("idle_sit", "坐姿待机", "待机与切换", 48, "坐在地面上、双膝弯曲，轻微呼吸与眨眼；首尾姿态一致。"),
    Motion("stand2sit", "站立 → 坐下", "待机与切换", 16, "从自然站立缓缓下蹲，最后抱膝坐在地面。"),
    Motion("sit2stand", "坐姿 → 站起", "待机与切换", 16, "从抱膝坐姿缓缓起身，最后自然站立。"),
    Motion("jump", "跳跃", "站立动作", 16, "自然站立，屈膝蓄力，向上轻跳，双脚着地，恢复站立。"),
    Motion("nod", "点头", "站立动作", 16, "保持站立，小幅低头点头再复位，肩膀和脚底稳定。"),
    Motion("heart", "比心", "站立动作", 16, "保持站立，抬起双手在胸前比心，稍停，再放下。"),
    Motion("kiss", "飞吻", "站立动作", 16, "保持站立，手指贴近嘴唇，往前轻送飞吻，再复位。"),
    Motion("glasses", "推眼镜", "站立动作", 16, "保持站立，手抬至鼻梁轻推眼镜，再放下；没有眼镜则轻碰鼻梁。"),
    Motion("sit_nod", "点头", "坐姿动作", 16, "抱膝坐姿，轻轻低头点头后复位。"),
    Motion("sit_pout", "嘟嘴", "坐姿动作", 16, "保持坐姿，微微鼓脸嘟嘴，表情渐渐恢复。"),
    Motion("sit_heart", "比心", "坐姿动作", 16, "保持坐姿，双手离开膝盖在胸前比心，再抱膝。"),
    Motion("sit_glasses", "推眼镜", "坐姿动作", 16, "保持坐姿，抬手轻推眼镜后复位；没有眼镜则轻碰鼻梁。"),
    Motion("sit_doze", "打瞌睡", "坐姿动作", 16, "抱膝坐着，眼皮慢慢合上，头向下点，短暂睡着后苏醒。"),
    Motion("sit_rock", "抱膝摇晃", "坐姿动作", 16, "抱紧双膝，上身左右轻摆，最后回正。"),
)
MOTION_BY_KEY = {motion.key: motion for motion in MOTIONS}
