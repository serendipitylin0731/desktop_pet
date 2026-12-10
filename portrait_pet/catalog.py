from dataclasses import dataclass
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
FRAME_MS = 90
TRANSFORM_FRAME_MS = 70
TRANSFORM_COUNT = 16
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
    Motion("wave", "挥手", "站立动作", 16, "一只手抬到耳朵旁，手掌向前，轻轻挥两次，放回身侧。"),
    Motion("stretch", "伸懒腰", "站立动作", 16, "双手伸过头顶向外舒展，闭眼深呼吸，再回到自然站姿。"),
    Motion("turn", "转身回望", "站立动作", 16, "双脚小幅转动，身体转成侧身，回头看向镜头，再转回正面。"),
    Motion("cheer", "欢呼", "站立动作", 16, "笑着举起双拳做出庆祝姿势，轻轻踮脚，然后放下双手。"),
    Motion("surprised", "惊讶", "站立动作", 16, "双手短暂抬向脸颊，眼睛睁大、嘴微张，稍后放松复位。"),
    Motion("sit_nod", "点头", "坐姿动作", 16, "抱膝坐姿，轻轻低头点头后复位。"),
    Motion("sit_pout", "嘟嘴", "坐姿动作", 16, "保持坐姿，微微鼓脸嘟嘴，表情渐渐恢复。"),
    Motion("sit_heart", "比心", "坐姿动作", 16, "保持坐姿，双手离开膝盖在胸前比心，再抱膝。"),
    Motion("sit_glasses", "推眼镜", "坐姿动作", 16, "保持坐姿，抬手轻推眼镜后复位；没有眼镜则轻碰鼻梁。"),
    Motion("sit_doze", "打瞌睡", "坐姿动作", 16, "抱膝坐着，眼皮慢慢合上，头向下点，短暂睡着后苏醒。"),
    Motion("sit_rock", "抱膝摇晃", "坐姿动作", 16, "抱紧双膝，上身左右轻摆，最后回正。"),
    Motion("sit_wave", "招手", "坐姿动作", 16, "一手搭在膝盖上，另一手抬起挥动两次，最后回到抱膝姿势。"),
    Motion("sit_clap", "鼓掌", "坐姿动作", 16, "保持坐姿，双手在胸前合拢又分开两次，随后放回膝盖。"),
    Motion("sit_chin", "托腮", "坐姿动作", 16, "肘搭膝盖，手掌撑住下巴，头微偏，稍停后松手坐正。"),
)
MOTION_BY_KEY = {motion.key: motion for motion in MOTIONS}
