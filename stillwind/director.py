"""Multimodal motion director.

The model only writes a compact JSON motion score.  It never generates pixels
and never receives filesystem access.  Any OpenAI-compatible vision endpoint
can be used; defaults match DeepSeek's public API.  Keys are passed through in
memory for one request and never logged or written to the project directory.
"""
from __future__ import annotations

import base64
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .plans import PlanError, sanitize_plan

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"

SYSTEM_PROMPT = r"""You are the motion director of Stillwind AI, a tool that turns a still illustration into a subtle seamless micro-animation wallpaper. You will see one image and the user's intent. Design a motion score as strict JSON. You do not generate or redraw the image: a deterministic renderer bends only the painted regions.

GOAL: restrained, natural, loopable motion that a careful illustrator would approve. Camera is locked. Faces, eyes, lips, eyelashes, irises, anatomy, lettering/logos, held objects and jewellery must remain rock-steady. Prefer fewer, well-chosen layers over many. If a detail is too small or uncertain, omit it. Never move an entire portrait or invent new objects.

OUTPUT JSON ONLY (no markdown):
{
  "title": "short evocative title in the user's language",
  "description": "one concise sentence describing what moves and what stays still",
  "direction": [dx, dy],
  "layers": [
    {
      "name": "short layer name",
      "kind": "sway",
      "strength": 0.32,
      "cycles": 1,
      "phase": 0.3,
      "flex": -0.2,
      "radius": 0.006,
      "strokes": [[[x0,y0],[x1,y1],[x2,y2]]]
    }
  ]
}

COORDINATES: all x,y are normalized to the displayed image, x rightward 0..1 and y downward 0..1. Never output pixel coordinates. Each stroke is an ordered polyline with 3 to 18 points.

KINDS:
1. "sway" — hair locks/strands, clothes corners, ribbons, leaves, tassels. IMPORTANT: a stroke is an elastic ribbon. Its FIRST point is the anchored root; follow the visible strand or fold to its FREE TIP as the last point. Displacement grows toward the free tip; the root stays put. Trace only one illuminated strand or narrow fold per stroke, inside its visible silhouette. For locks use radius 0.003..0.010 (relative to the shorter image side): thin strands are narrower. strength 0.18..0.48, cycles 1..2, flex -0.45..0.45. Multiple locks can be separate layers to give each its own phase. Do not paint over faces, eyes, earrings, brooches, or text. Keep hair roots inside the hair mass, never floating in the background.
2. "wave" — water/reflections, wisps of smoke or mist, flames, sheer curtains, a broad sleeve moving as one soft area. Brush strokes mark the region to ripple; radius 0.018..0.075. strength 0.15..0.42, cycles 1..3, flex 0.15..0.65. Keep away from the face and sharp foreground objects.
3. "glow" — candles/bulbs/bokeh/sparkles/energy glints. Only brightness pulsates, with zero geometric displacement. Short strokes or spots on the light sources; radius 0.015..0.085. strength 0.12..0.55, cycles 1..4, flex 0.0. Do not apply glow to skin or the whole picture.

GLOBAL "direction": [dx,dy] is the preferred wind direction in image coordinates, e.g. rightward [1,0.05], leftward [-1,0.08], upward [0.08,-1]. It is shared by all layers.

BUDGET: 1 to 6 visible layers, 1 to 4 strokes per layer. cycles MUST be an integer. phase is radians 0..6.28. strength and flex are numbers. Stay within the recommended ranges. Subtle is better than theatrical.

USER INTENT and optional preset take priority for which movements to include or omit. If the user asks to keep something still, leave it out. If no strong wind direction is requested, use a gentle mostly-horizontal breeze inferred from the pose. Return ONLY the JSON object."""


class DirectorError(RuntimeError):
    def __init__(self, message: str, code: str = "provider_error", status: int = 502):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class AISettings:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL

    @classmethod
    def from_environment(cls):
        return cls(
            api_key=(os.environ.get("STILLWIND_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or "").strip(),
            base_url=(os.environ.get("STILLWIND_BASE_URL") or DEFAULT_BASE_URL).strip(),
            model=(os.environ.get("STILLWIND_MODEL") or DEFAULT_MODEL).strip(),
        )


def validate_base_url(url: str) -> str:
    url = (url or DEFAULT_BASE_URL).strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise DirectorError("接口地址格式不正确。请输入服务根地址，例如 https://api.deepseek.com 。", "bad_endpoint", 400)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
        raise DirectorError("为保护 API 密钥，只连接 HTTPS 接口或本机 HTTP 服务。", "bad_endpoint", 400)
    return url


def endpoint_for(base_url: str) -> str:
    base = validate_base_url(base_url)
    if base.endswith("/chat/completions"):
        return base
    return base + "/chat/completions"


def _message_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        pieces = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                pieces.append(part["text"])
            elif isinstance(part, str):
                pieces.append(part)
        return "\n".join(pieces)
    return ""


def extract_json(text: str) -> dict:
    """Tolerate fenced or prefaced JSON while still requiring a real object."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    first, last = text.find("{"), text.rfind("}")
    if first < 0 or last <= first:
        raise PlanError("AI 没有返回结构化的运动方案，请再试一次。")
    try:
        result = json.loads(text[first:last + 1])
    except json.JSONDecodeError as exc:
        raise PlanError("AI 返回的 JSON 不完整，可以点一次重试。") from exc
    if not isinstance(result, dict):
        raise PlanError("AI 返回的运动方案不是 JSON 对象。")
    return result


def analyze_image(image_bytes: bytes, mime: str, intent: str, settings: AISettings, timeout: float = 90.0) -> dict:
    """Ask the provider for a motion score and validate it. Never logs the key."""
    api_key = (settings.api_key or "").strip()
    if not api_key:
        raise DirectorError("还没有配置 AI 导演。点右上角「AI 设置」填入 API Key，或先用离线示例和手动图层。", "not_configured", 400)
    model = (settings.model or DEFAULT_MODEL).strip()
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", model):
        raise DirectorError("模型名含有不支持的字符。", "bad_model", 400)
    intent = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", intent or "").strip()[:500]
    user_text = "请为这张图设计微动循环运动方案。"
    if intent:
        user_text += "\n用户意图：" + intent
    encoded = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}},
            ]},
        ],
        "temperature": 0.2,
        "max_tokens": 3200,
        "stream": False,
    }
    request = urllib.request.Request(
        endpoint_for(settings.base_url),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "StillwindAI/0.1"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            error_body = json.loads(exc.read().decode("utf-8", errors="replace"))
            detail = str(error_body.get("error", {}).get("message", ""))
        except Exception:
            pass
        detail = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "[redacted]", detail)[:160]
        if exc.code in (401, 403):
            raise DirectorError("模型服务拒绝了这把 API Key。请到 AI 设置检查密钥、额度和模型权限。" + (f"（{detail}）" if detail else ""), "auth_failed", 401) from exc
        if exc.code == 402:
            raise DirectorError("模型账户余额不足，充值后再点一次「AI 看这张图」。", "insufficient_balance", 402) from exc
        if exc.code == 429:
            raise DirectorError("模型服务正在限流，等几秒再试。", "rate_limited", 429) from exc
        raise DirectorError(f"模型服务返回 HTTP {exc.code}。" + (f" {detail}" if detail else ""), "provider_error", 502) from exc
    except (socket.timeout, TimeoutError) as exc:
        raise DirectorError("AI 导演思考超时了。稍后重试，或先用离线示例与手动涂抹。", "timeout", 504) from exc
    except urllib.error.URLError as exc:
        raise DirectorError("连接模型服务失败，请检查网络和接口地址。", "network_error", 502) from exc
    try:
        envelope = json.loads(body.decode("utf-8"))
        choice = envelope["choices"][0]
        text = _message_text(choice["message"].get("content", ""))
        if not text and choice["message"].get("reasoning_content"):
            text = _message_text(choice["message"].get("reasoning_content", ""))
        raw_plan = extract_json(text)
        plan = sanitize_plan(raw_plan)
        usage = envelope.get("usage", {})
        return {
            "plan": plan,
            "provider": {"model": envelope.get("model", model), "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens", 0) or 0),
                "completion_tokens": int(usage.get("completion_tokens", 0) or 0),
                "total_tokens": int(usage.get("total_tokens", 0) or 0),
            }},
        }
    except PlanError:
        raise
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise DirectorError("模型服务的返回格式不符合预期，请确认该模型支持图像输入。", "invalid_response", 502) from exc
