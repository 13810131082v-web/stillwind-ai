"""Bundled, offline demo.  This plan was art-directed by hand for our sample."""
from __future__ import annotations

SOURCE_W, SOURCE_H = 1184, 2232

# Each entry follows the illuminated ridge of a strand, from anchored root to
# free end.  These are the same hand-traced paths used for the first proof of
# concept; in the app a user can paint equivalent paths with a pointer or ask
# the vision director to suggest them for a different illustration.
_CURVES = [
    ("左侧刘海 · 弧光", [(171,586),(156,621),(134,650),(108,686),(91,726),(79,768),(82,805),(98,837),(131,870),(178,907),(207,911)], .356, 1, .10, -.28, .0034),
    ("左侧刘海 · 游丝", [(205,611),(192,647),(169,685),(144,722),(128,756),(125,789),(141,822),(167,850),(205,879),(247,878)], .330, 1, .76, -.24, .0033),
    ("鬓角 · 细弯", [(235,641),(214,673),(188,715),(174,749),(173,782),(190,817),(215,842),(252,866),(281,878)], .284, 1, 1.30, -.20, .0030),
    ("脸颊旁 · 碎发一", [(149,1432),(151,1503),(149,1592),(136,1662),(161,1707),(166,1739),(159,1752)], .342, 2, .90, -.34, .0034),
    ("脸颊旁 · 碎发二", [(201,1470),(187,1539),(192,1596),(213,1654),(242,1701),(269,1741),(281,1763),(265,1786)], .344, 2, 1.80, -.32, .0034),
    ("耳饰旁 · 回旋", [(233,1653),(251,1701),(259,1758),(274,1820),(291,1877),(276,1912),(252,1950),(237,1985)], .346, 2, 2.60, -.30, .0034),
    ("下摆 · 内层轻摆", [(295,1695),(309,1774),(322,1853),(309,1929),(294,1997),(266,2055),(253,2091)], .372, 2, 3.80, -.32, .0037),
    ("下摆 · 长弧", [(352,1697),(380,1766),(394,1841),(379,1917),(366,1991),(349,2050),(324,2098),(307,2110)], .382, 2, 5.10, -.32, .0038),
    ("下摆 · 尾梢", [(566,1750),(551,1830),(528,1890),(513,1961),(485,2025),(461,2070),(445,2108)], .344, 2, 6.10, -.28, .0035),
]


def silver_plan() -> dict:
    layers = []
    for index, (name, points, strength, cycles, phase, flex, radius) in enumerate(_CURVES):
        layers.append({
            "id": f"silver-{index + 1}",
            "name": name,
            "kind": "sway",
            "visible": True,
            "color": "#79e5d4" if index < 3 else "#78b7ff",
            "radius": radius,
            "strength": strength,
            "cycles": cycles,
            "phase": phase,
            "flex": flex,
            "strokes": [[[round(x / SOURCE_W, 6), round(y / SOURCE_H, 6)] for x, y in points]],
        })
    return {
        "version": 1,
        "title": "银发 · 微风经过",
        "description": "三缕外侧刘海与下摆发梢分别轻摆；五官、耳饰与镜头保持不动。离线手工方案，不消耗 AI token。",
        "direction": [1.0, 0.045],
        "master": 1.0,
        "layers": layers,
    }


EXAMPLES = [
    {
        "id": "silver",
        "title": "银发 · 微风经过",
        "subtitle": "竖幅插画 / 9 缕发丝 / 6 秒循环",
        "accent": "#7de3d2",
        "file": "silver-hair.jpg",
        "duration": 6,
    }
]
