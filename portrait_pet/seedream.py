import base64
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ENDPOINT = "https://ark.cn-beijing.volces.com/api/v3/images/generations"
DEFAULT_MODEL = "doubao-seedream-5-5-261028"
DEFAULT_REVIEW_MODEL = "doubao-seed-2-0-lite-260428"
DEFAULT_MODELS = (
    (DEFAULT_MODEL, "Seedream 5.5"),
    ("doubao-seedream-4-5-251128", "Seedream 4.5"),
    ("doubao-seedream-4-0-20260415", "Seedream 4.0"),
    ("doubao-seedream-5-0-260128", "Seedream 5.0 Lite"),
)
MAX_RESPONSE = 54 * 1024 * 1024


class GenerationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Provider:
    key: str
    model: str
    review_model: str = DEFAULT_REVIEW_MODEL
    review_key: str = ""


def environment_config():
    config = {}
    if not getattr(sys, "frozen", False):
        env_file = Path(__file__).resolve().parents[1] / ".env"
        if env_file.is_file():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*[:=]\s*(.*?)\s*", line)
                if match:
                    config[match[1]] = match[2].strip("\"'")
    for name in ("ARK_API_KEY", "DOUBAO_API", "DOUBAO_MODEL", "DOUBAO_REVIEW_MODEL", "DEEPSEEK_API_KEY", "DEEPSEE_API"):
        if value := os.environ.get(name):
            config[name] = value
    deepseek = config.get("DEEPSEEK_API_KEY") or config.get("DEEPSEE_API", "")
    return Provider(config.get("ARK_API_KEY") or config.get("DOUBAO_API", ""),
                    config.get("DOUBAO_MODEL", DEFAULT_MODEL),
                    config.get("DOUBAO_REVIEW_MODEL", "deepseek-flash" if deepseek else DEFAULT_REVIEW_MODEL), deepseek)


def data_uri(content, mime):
    return f"data:image/{mime};base64,{base64.b64encode(content).decode('ascii')}"


def error_detail(raw, key):
    error = raw.get("error", {})
    if not isinstance(error, dict):
        return "接口返回了异常响应。"
    code = str(error.get("code", ""))
    message = str(error.get("message", ""))
    return (f"{code} {message}".strip() or "接口没有返回图片。").replace(key, "[已隐藏]")[:320]


def generate(provider, prompt, references, size):
    if not provider.key:
        raise GenerationError("请在生图设置中填写火山方舟 API Key。")
    payload = {
        "model": provider.model,
        "prompt": prompt,
        "size": size,
        "image": references if len(references) > 1 else references[0],
        "response_format": "b64_json",
        "watermark": False,
    }
    request = urllib.request.Request(
        ENDPOINT, data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Authorization": f"Bearer {provider.key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=150) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise GenerationError("生图响应过大。")
        data = json.loads(raw)
    except urllib.error.HTTPError as error:
        try:
            detail = error_detail(json.loads(error.read(65536)), provider.key)
        except (ValueError, AttributeError):
            detail = "火山方舟暂时无法完成请求。"
        raise GenerationError(f"生图服务 HTTP {error.code}。{detail}") from None
    except (OSError, ValueError):
        raise GenerationError("无法取得生图结果。请检查网络连接和火山方舟服务状态。") from None
    try:
        item = data["data"][0]
        return base64.b64decode(item["b64_json"], validate=True)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        info = data.get("data") if isinstance(data, dict) else None
        error_data = info[0] if isinstance(info, list) and info else data
        detail = error_detail(error_data, provider.key) if isinstance(error_data, dict) else "响应格式异常。"
        raise GenerationError(detail) from None
