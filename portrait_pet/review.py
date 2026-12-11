"""Independent visual review of reference images and the actual playback frames."""
import base64
import io
import json
from math import ceil
import urllib.error
import urllib.request

from PIL import Image, ImageDraw

from .prompts import MOTION_BEATS, SIDE_SEAT
from .seedream import GenerationError, data_uri, error_detail

REVIEW_ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3/chat/completions"


def preview_uri(image, side):
    thumbnail = image.convert("RGBA")
    thumbnail.thumbnail((side, side), Image.Resampling.LANCZOS)
    bg = Image.new("RGB", thumbnail.size, "#e5e1db")
    bg.paste(thumbnail, mask=thumbnail.getchannel("A"))
    data = io.BytesIO()
    bg.save(data, "JPEG", quality=88)
    return data_uri(data.getvalue(), "jpeg")


def contact_sheets(frames):
    if len(frames) == 1:
        return [preview_uri(frames[0], 800)]
    sheets = []
    for offset in range(0, len(frames), 16):
        batch = frames[offset:offset + 16]
        cols = min(4, len(batch))
        sheet = Image.new("RGB", (cols * 256, ceil(len(batch) / cols) * 278), "#e5e1db")
        draw = ImageDraw.Draw(sheet)
        for i, frame in enumerate(batch):
            image = frame.convert("RGBA")
            image.thumbnail((256, 256), Image.Resampling.LANCZOS)
            x, y = i % cols * 256, i // cols * 278
            sheet.paste(image, (x, y), image)
            draw.rectangle((x, y + 256, x + 255, y + 277), fill="#413b36")
            draw.text((x + 8, y + 260), f"F{i + offset + 1:02}", fill="white")
        sheets.append(preview_uri(sheet, max(sheet.size)))
    return sheets


def motion_criteria(motion):
    detail = f"{motion.label}。{motion.direction} {motion.timing_hint} {MOTION_BEATS[motion.key]}"
    if "idle_sit" in motion.postures or motion.key == "idle_sit":
        detail += " 所有坐稳的帧必须侧坐。" + SIDE_SEAT + " 拒绝双鞋在正面平行并排、髋部居中的正坐。"
    return detail


def inspect_art(provider, criteria, references, frames):
    boxes = [frame.getbbox() for frame in frames]
    if not boxes or any(box is None for box in boxes):
        return ["成品存在空帧，请确保每格有完整角色。"]
    measurement = ""
    if len(frames) == 16:
        measurement = (" 帧号按每行四格、从左到右再换行读取。"
                       f"实际画布高度为{frames[0].height}像素，按F01到F16量得轮廓顶端纵坐标为"
                       + "、".join(str(box[1]) for box in boxes) + "。请结合实际轮廓判断位移，不把换行误作动作跳变。")
    content = [{"type": "text", "text": "审查要求：" + criteria + "。先看参考图，再逐格检查最终成品。" + measurement}]
    for index, ref in enumerate(references, 1):
        content.append({"type": "text", "text": f"参考{index}（非成品）："})
        with Image.open(io.BytesIO(base64.b64decode(ref.split(",", 1)[1]))) as image:
            content.append({"type": "image_url", "image_url": {"url": preview_uri(image, 640)}})
            if len(frames) > 1 and image.size == frames[0].size:
                pixels = image.convert("RGBA").tobytes()
                identical = [str(i + 1) for i in (0, len(frames) - 1) if frames[i].tobytes() == pixels]
                if identical:
                    content.append({"type": "text", "text": "已逐像素核对，成品第" + "、".join(identical)
                                    + f"帧与参考{index}完全相同。请据此定位起止姿态，分别核对中间各帧。"})
    content.append({"type": "text", "text": "以下为实际成品。深色横条及F编号是审片时间轴，灰底表示透明区域。只审核横条上方的画面。"})
    content.extend({"type": "image_url", "image_url": {"url": url}} for url in contact_sheets(frames))
    instruction = ("你是独立的桌宠原画质检员。只按任务要求和参考图审核实际可见问题：指定姿势和动作有无做到、"
                   "服装与身份特征、全身裁切、严重肢体异常，连续帧中人物或双脚是否出现突跳。"
                   "只拒绝可以明确定位、影响播放的实质错误。侧坐时比对髋、两个膝盖和鞋尖的相对位置，脸可朝正前；"
                   "站坐转换只检查坐稳端的侧向。参考图与各格的裁图缩放可以不同，对比画内比例。"
                   "先辨认动作起、变化、复位三个阶段；允许复位时回到待机的手型。"
                   "待机是亚像素呼吸、仅两个短眨眼。不要仅因联系表缩小后看不清微动、担心可能裁切、"
                   "偏离某一个建议帧号或配饰细节过小就拒绝。没有看见实际错误时通过。"
                   "仅返回JSON对象，含passed布尔值和issues字符串数组。通过时issues为空；不通过仅报至多三项最重要的确证缺陷，给出成品帧号和可执行的修正，不提供推测。")
    payload = {"model": provider.review_model, "thinking": {"type": "disabled"},
               "response_format": {"type": "json_object"}, "temperature": 0,
               "messages": [{"role": "system", "content": instruction}, {"role": "user", "content": content}]}
    deepseek = provider.review_model == "deepseek-flash"
    key = provider.review_key if deepseek else provider.key
    endpoint = "https://api.deepseek.com/chat/completions" if deepseek else REVIEW_ENDPOINT
    if not key:
        raise GenerationError("请在生图设置中填写视觉审核服务的密钥。")
    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=90) as res:
            reply = json.loads(res.read(1024 * 1024))
        result = json.loads(reply["choices"][0]["message"]["content"])
        issues = result["issues"]
        if (type(result["passed"]) is not bool or not isinstance(issues, list)
                or not all(isinstance(s, str) and s.strip() for s in issues) or result["passed"] == bool(issues)):
            raise ValueError("invalid verdict")
        return [s.strip()[:320] for s in issues[:5]]
    except urllib.error.HTTPError as error:
        try:
            detail = error_detail(json.loads(error.read(65536)), key)
        except (ValueError, AttributeError):
            detail = "请检查视觉审核模型与访问权限。"
        raise GenerationError(f"视觉审核服务 HTTP {error.code}。{detail}") from None
    except (OSError, KeyError, IndexError, TypeError, ValueError) as error:
        raise GenerationError("视觉审核未能取得有效结论，本次结果尚未发布。") from error
