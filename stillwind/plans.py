"""Motion-plan validation.

Plans arrive from a vision model, a hand-painted browser canvas, or a bundled
example.  Normalize them to one small, predictable format before any pixels
are touched.  Coordinates and brush radii are normalized to the source image.
"""
from __future__ import annotations

import math
import re
from copy import deepcopy
from uuid import uuid4

ALLOWED_KINDS = ("sway", "wave", "glow")
KIND_COLORS = {"sway": "#79e5d4", "wave": "#78b7ff", "glow": "#ffd08a"}
MAX_LAYERS = 16
MAX_STROKES_PER_LAYER = 36
MAX_POINTS_PER_STROKE = 96
ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,42}$")


class PlanError(ValueError):
    """The motion plan does not describe a renderable animation."""


def _number(value, default, low, high):
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(low, min(high, number))


def _clean_name(value, fallback, limit=36):
    if not isinstance(value, str):
        return fallback
    clean = re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()
    return clean[:limit] or fallback


def _clean_stroke(raw):
    if isinstance(raw, dict):
        raw = raw.get("points")
    if not isinstance(raw, (list, tuple)):
        return None
    points = []
    for pair in raw[: MAX_POINTS_PER_STROKE * 2]:
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        try:
            x, y = float(pair[0]), float(pair[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        # Some providers use 0..1000 instead of 0..1.  Only accept plausible
        # normalized coordinates rather than guessing and painting nonsense.
        if not (-0.05 <= x <= 1.05 and -0.05 <= y <= 1.05):
            continue
        points.append([round(max(0.0, min(1.0, x)), 5), round(max(0.0, min(1.0, y)), 5)])
        if len(points) >= MAX_POINTS_PER_STROKE:
            break
    if not points:
        return None
    if len(points) == 1:
        points.append(points[0].copy())
    return points


def sanitize_plan(raw, *, keep_empty=False):
    """Return a safe canonical plan, or raise PlanError.

    Unknown keys are dropped.  Numeric values are clamped to the limits that
    the renderer was designed for.  An empty layer list is allowed for a newly
    uploaded image being edited, but not for preview/export.
    """
    if not isinstance(raw, dict):
        raise PlanError("运动方案格式不对，应为 JSON 对象。")
    raw_layers = raw.get("layers", [])
    if not isinstance(raw_layers, list):
        raise PlanError("运动方案里的 layers 应为数组。")
    layers = []
    used_ids = set()
    for index, item in enumerate(raw_layers[:MAX_LAYERS]):
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind", "sway")).strip().lower()
        if kind not in ALLOWED_KINDS:
            raise PlanError(f"第 {index + 1} 个图层用了不支持的 motion kind：{kind}")
        raw_strokes = item.get("strokes", [])
        if not isinstance(raw_strokes, list):
            raise PlanError(f"图层「{_clean_name(item.get('name'), '未命名')}」的 strokes 应为数组。")
        strokes = []
        for candidate in raw_strokes[:MAX_STROKES_PER_LAYER]:
            clean = _clean_stroke(candidate)
            if clean:
                strokes.append(clean)
        if not strokes:
            continue  # A layer with no paint contributes nothing.
        identity = str(item.get("id", ""))
        if not ID_RE.fullmatch(identity) or identity in used_ids:
            identity = f"{kind}-{uuid4().hex[:8]}"
        used_ids.add(identity)
        name = _clean_name(item.get("name"), f"{kind} 图层 {len(layers) + 1}")
        default_radius = {"sway": 0.006, "wave": 0.026, "glow": 0.038}[kind]
        radius = _number(item.get("radius"), default_radius, 0.0018, 0.20)
        color = item.get("color")
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            color = KIND_COLORS[kind]
        layer = {
            "id": identity,
            "name": name,
            "kind": kind,
            "visible": item.get("visible", True) is not False,
            "color": color.lower(),
            "radius": round(radius, 6),
            "strength": round(_number(item.get("strength"), 0.34, 0.02, 1.0), 4),
            "cycles": int(round(_number(item.get("cycles"), 1, 1, 6))),
            "phase": round(_number(item.get("phase"), 0.0, -100.0, 100.0) % (2 * math.pi), 4),
            "flex": round(_number(item.get("flex"), 0.0, -1.0, 1.0), 4),
            "strokes": strokes,
        }
        layers.append(layer)
    if not layers and not keep_empty:
        raise PlanError("还没有运动图层。先用 AI 导演生成方案，或选一个图层在图片上涂抹。")
    direction = raw.get("direction", [1.0, 0.05])
    if not isinstance(direction, (list, tuple)) or len(direction) != 2:
        direction = [1.0, 0.05]
    dx = _number(direction[0], 1.0, -1.0, 1.0)
    dy = _number(direction[1], 0.05, -1.0, 1.0)
    length = math.hypot(dx, dy)
    if length < 0.05:
        dx, dy, length = 1.0, 0.05, math.hypot(1.0, 0.05)
    plan = {
        "version": 1,
        "title": _clean_name(raw.get("title"), "未命名微动", 64),
        "description": _clean_name(raw.get("description"), "", 300),
        "direction": [round(dx / length, 5), round(dy / length, 5)],
        "master": round(_number(raw.get("master"), 1.0, 0.05, 2.0), 4),
        "layers": layers,
    }
    return plan


def clone_plan(plan):
    return deepcopy(plan)
