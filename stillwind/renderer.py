"""Deterministic, local, seamless micro-motion renderer.

Three deliberately small operations keep the original artwork recognizable:

* sway — a painted stroke is treated as an elastic ribbon.  Its root stays
  anchored and the displacement grows toward the free end, with a travelling
  wave so individual strands bend instead of sliding as a rigid patch.
* wave — soft masks carry a periodic two-dimensional ripple (water, smoke,
  reflections, cloth in wind).
* glow — soft masks modulate brightness only, leaving geometry untouched.

All temporal functions contain an integer number of cycles over ``duration``.
The last frame therefore flows into the first without a seam.  Frames are
rendered from the *original* image each time; there is no cumulative drift.
"""
from __future__ import annotations

import math
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import cv2
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageOps
from scipy.ndimage import gaussian_filter
from scipy.spatial import cKDTree

from .plans import PlanError, sanitize_plan

# Pixel amplitudes are relative to the short side.  At full strength these are
# intentionally modest: the product is called 微动, not a jelly filter.
SWAY_PIXELS = 0.0125
WAVE_PIXELS = 0.0095
PREVIEW_FPS = 12
EXPORT_FPS = 24


def smoothstep(a: float, b: float, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def load_image(path: str | Path) -> np.ndarray:
    """Read an image as BGR, respecting EXIF orientation."""
    with Image.open(path) as source:
        picture = ImageOps.exif_transpose(source).convert("RGB")
        array = np.asarray(picture)
    return cv2.cvtColor(array, cv2.COLOR_RGB2BGR)


def prepare_upload(data: bytes, destination: Path, max_side: int = 2560) -> tuple[int, int, bool]:
    """Validate an upload, flatten alpha, cap size, save an sRGB PNG."""
    from io import BytesIO

    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        with Image.open(BytesIO(data)) as probe:
            if probe.format not in ("JPEG", "PNG", "WEBP", "BMP"):
                raise PlanError("支持 JPG、PNG、WebP 或 BMP 图片。")
            probe.verify()
        with Image.open(BytesIO(data)) as original:
            picture = ImageOps.exif_transpose(original)
            if picture.mode in ("RGBA", "LA", "PA") or "transparency" in picture.info:
                picture = picture.convert("RGBA")
                solid = Image.new("RGBA", picture.size, (20, 24, 31, 255))
                picture = Image.alpha_composite(solid, picture).convert("RGB")
            else:
                picture = picture.convert("RGB")
            before = picture.size
            if max(before) > max_side:
                ratio = max_side / max(before)
                picture = picture.resize((max(1, round(before[0] * ratio)), max(1, round(before[1] * ratio))), Image.Resampling.LANCZOS)
            assert picture.width >= 64 and picture.height >= 64
            picture.save(destination, "PNG", optimize=False)
            return picture.width, picture.height, picture.size != before
    except PlanError:
        raise
    except Exception as exc:
        raise PlanError("图片无法读取，可能已损坏或格式不受支持。") from exc


def _densify(points: np.ndarray, step: float) -> np.ndarray:
    """Resample a polyline by arc length without changing its geometry."""
    parts = []
    for first, second in zip(points[:-1], points[1:]):
        distance = float(np.linalg.norm(second - first))
        count = max(1, int(math.ceil(distance / step)))
        t = np.linspace(0.0, 1.0, count + 1, endpoint=False, dtype=np.float32)[:, None]
        parts.append(first[None, :] * (1 - t) + second[None, :] * t)
    parts.append(points[-1:].astype(np.float32))
    return np.concatenate(parts, axis=0)


@dataclass
class RibbonPatch:
    box: tuple[int, int, int, int]
    along: np.ndarray
    weight: np.ndarray
    tangent_x: np.ndarray
    tangent_y: np.ndarray
    normal_x: np.ndarray
    normal_y: np.ndarray


@dataclass
class RibbonLayer:
    strength: float
    cycles: int
    phase: float
    flex: float
    patches: list[RibbonPatch]


@dataclass
class MaskLayer:
    kind: str
    strength: float
    cycles: int
    phase: float
    flex: float
    region: tuple[int, int, int, int]
    mask: np.ndarray
    flow: np.ndarray | None = None


class MotionModel:
    """Precomputed spatial envelopes for one plan and one output resolution."""

    def __init__(self, source: np.ndarray, plan: dict, duration: float, master: float | None = None):
        self.raw = source
        self.h, self.w = source.shape[:2]
        self.short = min(self.w, self.h)
        self.plan = sanitize_plan(plan)
        self.duration = float(duration)
        self.master = float(self.plan["master"] if master is None else master)
        self.direction = np.asarray(self.plan["direction"], dtype=np.float32)
        self.ribbons: list[RibbonLayer] = []
        self.waves: list[MaskLayer] = []
        self.glows: list[MaskLayer] = []
        self.stats = {"layers": 0, "strokes": 0, "ribbon_patches": 0, "mask_pixels": 0}
        for layer in self.plan["layers"]:
            if not layer["visible"]:
                continue
            self._add_layer(layer)

    def _add_layer(self, layer: dict):
        kind = layer["kind"]
        strength = layer["strength"] * self.master
        radius = max(1.15, layer["radius"] * self.short)
        self.stats["layers"] += 1
        if kind == "sway":
            patches = []
            for stroke in layer["strokes"]:
                patch = self._ribbon_patch(np.asarray(stroke, dtype=np.float32), radius)
                if patch is not None:
                    patches.append(patch)
            if patches:
                self.ribbons.append(RibbonLayer(strength, layer["cycles"], layer["phase"], layer["flex"], patches))
                self.stats["ribbon_patches"] += len(patches)
                self.stats["strokes"] += len(patches)
        else:
            mask, region = self._soft_mask(layer["strokes"], radius, glow=(kind == "glow"))
            if mask is None:
                return
            item = MaskLayer(kind, strength, layer["cycles"], layer["phase"], layer["flex"], region, mask)
            if kind == "wave":
                ys = np.arange(region[1], region[3], dtype=np.float32)[:, None]
                xs = np.arange(region[0], region[2], dtype=np.float32)[None, :]
                # Two scales: a slow band travelling across the whole region and
                # smaller ripples local to the brush footprint.
                bands = (xs / self.w) * 23.0 + (ys / self.h) * 7.0
                ripples = (xs / self.w) * 93.0 + (ys / self.h) * 39.0
                item.flow = np.stack([bands, ripples], axis=0)
                self.waves.append(item)
            else:
                self.glows.append(item)
            self.stats["strokes"] += len(layer["strokes"])
            self.stats["mask_pixels"] += int(mask.size)

    def _ribbon_patch(self, points01: np.ndarray, radius: float) -> RibbonPatch | None:
        points = np.empty_like(points01)
        points[:, 0] = points01[:, 0] * self.w
        points[:, 1] = points01[:, 1] * self.h
        # Drop consecutive duplicates before calculating tangents/arc length.
        keep = np.ones(len(points), dtype=bool)
        keep[1:] = np.linalg.norm(np.diff(points, axis=0), axis=1) > 1e-4
        points = points[keep]
        if len(points) == 1:
            points = np.repeat(points, 2, axis=0)
        step = max(0.8, radius * 0.29)
        dense = _densify(points, step)
        if len(dense) < 2:
            return None
        deltas = np.diff(dense, axis=0)
        arc = np.concatenate([[0.0], np.cumsum(np.linalg.norm(deltas, axis=1))])
        length = float(arc[-1])
        is_dot = length < max(1.0, radius * 0.55)
        along_points = np.full(len(dense), 0.62, dtype=np.float32) if is_dot else (arc / max(length, 1e-6)).astype(np.float32)
        tangents = np.gradient(dense, axis=0) if len(dense) > 2 else np.repeat(deltas[:1], len(dense), axis=0)
        norms = np.linalg.norm(tangents, axis=1)
        norms[norms < 1e-6] = 1.0
        tangents = tangents / norms[:, None]
        margin = radius * 1.48 + 1.0
        x0 = max(0, int(math.floor(float(dense[:, 0].min()) - margin)))
        x1 = min(self.w, int(math.ceil(float(dense[:, 0].max()) + margin)) + 1)
        y0 = max(0, int(math.floor(float(dense[:, 1].min()) - margin)))
        y1 = min(self.h, int(math.ceil(float(dense[:, 1].max()) + margin)) + 1)
        if x1 <= x0 or y1 <= y0:
            return None
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        pixels = np.column_stack([xx.ravel(), yy.ravel()])
        tree = cKDTree(dense.astype(np.float64))
        distance, nearest = tree.query(pixels, k=1)
        t = along_points[nearest].astype(np.float32)
        distance = distance.astype(np.float32).reshape(y1 - y0, x1 - x0)
        t = t.reshape(y1 - y0, x1 - x0)
        nearest = nearest.reshape(y1 - y0, x1 - x0)
        tx = tangents[nearest, 0].astype(np.float32)
        ty = tangents[nearest, 1].astype(np.float32)
        cross_fade = 1.0 - smoothstep(radius * 0.50, radius * 1.34, distance)
        along_gate = np.ones_like(t) if is_dot else smoothstep(0.018, 0.30, t)
        weight = (along_gate * cross_fade).astype(np.float32)
        if float(weight.max()) < 0.01:
            return None
        return RibbonPatch((x0, y0, x1, y1), t, weight, tx, ty, -ty, tx)

    def _soft_mask(self, strokes: list, radius: float, *, glow: bool):
        canvas = np.zeros((self.h, self.w), dtype=np.uint8)
        thickness = max(1, int(round(radius * (2.05 if glow else 1.8))))
        touched = False
        for stroke in strokes:
            points = np.asarray(stroke, dtype=np.float32)
            pix = np.empty_like(points)
            pix[:, 0] = points[:, 0] * (self.w - 1)
            pix[:, 1] = points[:, 1] * (self.h - 1)
            p = np.rint(pix).astype(np.int32).reshape(-1, 1, 2)
            if len(p) > 1 and float(np.linalg.norm(pix[-1] - pix[0])) > 0.3:
                cv2.polylines(canvas, [p], False, 255, thickness, cv2.LINE_AA)
                touched = True
            else:
                cv2.circle(canvas, (int(p[0, 0, 0]), int(p[0, 0, 1])), max(1, thickness // 2), 255, -1, cv2.LINE_AA)
                touched = True
        if not touched:
            return None, (0, 0, 0, 0)
        sigma = max(0.75, radius * (0.76 if glow else 0.44))
        margin = int(math.ceil(sigma * 3.2 + 2))
        ys, xs = np.where(canvas > 0)
        x0, x1 = max(0, int(xs.min()) - margin), min(self.w, int(xs.max()) + margin + 1)
        y0, y1 = max(0, int(ys.min()) - margin), min(self.h, int(ys.max()) + margin + 1)
        region = canvas[y0:y1, x0:x1]
        blurred = gaussian_filter(region.astype(np.float32) / 255.0, sigma=sigma)
        if glow:
            # Bloom envelope, broad and gentle at its tails.
            blurred = np.clip(blurred * 1.12, 0.0, 1.0)
        else:
            blurred = np.clip(blurred * 1.25, 0.0, 1.0)
        return blurred.astype(np.float32), (x0, y0, x1, y1)

    def frame_at(self, seconds: float) -> np.ndarray:
        """Render an arbitrary time in [0, duration].  Output is uint8 BGR."""
        t = float(seconds)
        dx = np.zeros((self.h, self.w), dtype=np.float32)
        dy = np.zeros((self.h, self.w), dtype=np.float32)

        # Elastic ribbons ----------------------------------------------------
        for layer in self.ribbons:
            omega = 2.0 * math.pi * layer.cycles
            amp = SWAY_PIXELS * self.short * layer.strength
            dirx, diry = float(self.direction[0]), float(self.direction[1])
            for patch in layer.patches:
                angle = omega * t / self.duration - 1.92 * patch.along + layer.phase
                # Travelling fundamental + quiet second harmonic.  Roots never
                # move because their weight is zero; tips carry the largest bow.
                lead = 0.86 * np.sin(angle) + 0.14 * np.sin(2.0 * angle + 0.6)
                normal_wave = layer.flex * (
                    0.54 * np.sin(angle + 0.92) + 0.22 * np.sin(2.0 * angle - 0.4)
                )
                vx = amp * patch.weight * (dirx * lead + normal_wave * patch.normal_x)
                vy = amp * patch.weight * (diry * lead + normal_wave * patch.normal_y)
                x0, y0, x1, y1 = patch.box
                dx[y0:y1, x0:x1] += vx.astype(np.float32)
                dy[y0:y1, x0:x1] += vy.astype(np.float32)

        # Ripples -------------------------------------------------------------
        for layer in self.waves:
            omega = 2.0 * math.pi * layer.cycles
            amp = WAVE_PIXELS * self.short * layer.strength
            bands, ripples = layer.flow[0], layer.flow[1]
            phi = omega * t / self.duration
            a = phi + bands + layer.phase
            b = 2.0 * phi + ripples + layer.phase * 0.6
            # A slow rolling swell plus a smaller counter-moving glint.
            dx_part = amp * layer.mask * (
                self.direction[0] * (0.70 * np.sin(a) + 0.18 * np.sin(b))
                + layer.flex * 0.28 * np.cos(phi - ripples + layer.phase)
            )
            dy_part = amp * layer.mask * (
                self.direction[1] * 0.65 * np.sin(a + 0.4)
                + (0.48 + 0.22 * layer.flex) * np.sin(a + 1.25)
                + 0.16 * np.sin(b + 0.8)
            )
            x0, y0, x1, y1 = layer.region
            dx[y0:y1, x0:x1] += dx_part.astype(np.float32)
            dy[y0:y1, x0:x1] += dy_part.astype(np.float32)

        moving = bool(np.any(dx) or np.any(dy))
        if moving:
            gx = np.arange(self.w, dtype=np.float32)[None, :] + dx
            gy = np.arange(self.h, dtype=np.float32)[:, None] + dy
            work = self.raw.astype(np.float32)
            warped = cv2.remap(work, gx, gy, cv2.INTER_LANCZOS4, borderMode=cv2.BORDER_REFLECT_101)
            del gx, gy
        else:
            warped = self.raw.astype(np.float32)

        # Light breathing -----------------------------------------------------
        if self.glows:
            gain = np.zeros((self.h, self.w), dtype=np.float32)
            for layer in self.glows:
                omega = 2.0 * math.pi * layer.cycles
                pulse = 0.5 + 0.5 * np.sin(omega * t / self.duration + layer.phase)
                shimmer = 0.14 * np.sin(2.0 * omega * t / self.duration + layer.phase * 0.7)
                level = layer.strength * (0.075 + 0.245 * pulse + shimmer)
                x0, y0, x1, y1 = layer.region
                gain[y0:y1, x0:x1] += layer.mask * level
            warped *= (1.0 + np.clip(gain, 0.0, 0.62))[:, :, None]
        return np.rint(warped).clip(0, 255).astype(np.uint8)

    def frames(self, fps: int, *, max_frames: int | None = None) -> Iterator[tuple[int, int, np.ndarray]]:
        total = int(round(self.duration * fps))
        if max_frames is not None:
            total = min(total, max_frames)
        for index in range(total):
            yield index, total, self.frame_at(index / fps)


def _ffmpeg_args(output: Path, width: int, height: int, fps: int, fmt: str) -> list[str]:
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    base = [
        exe, "-hide_banner", "-loglevel", "warning", "-nostdin", "-y",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-video_size", f"{width}x{height}",
        "-framerate", str(fps), "-i", "-", "-an",
    ]
    if fmt == "mp4":
        return base + [
            "-vf", "scale=in_range=pc:out_range=tv:out_color_matrix=bt709:flags=lanczos,format=yuv420p",
            "-c:v", "libx264", "-preset", "medium", "-tune", "animation", "-crf", "16",
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(fps),
            "-g", str(fps * 2), "-color_range", "tv", "-colorspace", "bt709",
            "-color_primaries", "bt709", "-color_trc", "bt709", "-movflags", "+faststart",
            "-metadata", "title=Stillwind AI micro-motion", str(output),
        ]
    if fmt == "gif":
        return base + [
            "-filter_complex",
            "[0:v]split[a][b];[a]palettegen=max_colors=160:stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle",
            "-loop", "0", str(output),
        ]
    raise ValueError(f"Unsupported format {fmt}")


def encode(
    source: np.ndarray,
    plan: dict,
    duration: int,
    output: str | Path,
    *,
    fmt: str = "mp4",
    fps: int = EXPORT_FPS,
    max_side: int | None = None,
    master: float | None = None,
    progress: Callable[[float], None] | None = None,
    log_path: str | Path | None = None,
) -> dict:
    """Render and encode a complete loop.

    Returns metadata useful for tests and the export UI.  Only one lossy encode
    follows each source frame; frames are never read back from an intermediate.
    """
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    raw = source
    original_size = (source.shape[1], source.shape[0])
    if max_side and max(original_size) > max_side:
        ratio = max_side / max(original_size)
        raw = cv2.resize(raw, (max(1, round(source.shape[1] * ratio)), max(1, round(source.shape[0] * ratio))), interpolation=cv2.INTER_AREA)
        # Even dimensions are required for the 4:2:0 video pixel format.
        if raw.shape[0] % 2 or raw.shape[1] % 2:
            raw = cv2.resize(raw, (max(2, raw.shape[1] // 2 * 2), max(2, raw.shape[0] // 2 * 2)), interpolation=cv2.INTER_AREA)
    height, width = raw.shape[:2]
    model = MotionModel(raw, plan, duration, master)
    total = int(round(duration * fps))
    log_handle = open(log_path, "w", encoding="utf-8") if log_path else None
    started = time.perf_counter()
    process = subprocess.Popen(
        _ffmpeg_args(output, width, height, fps, fmt),
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log_handle or subprocess.DEVNULL,
    )
    try:
        for index, count, frame in model.frames(fps, max_frames=total):
            process.stdin.write(frame.tobytes())
            if progress:
                progress((index + 1) / count * 0.94)
    except BaseException:
        process.kill()
        process.wait()
        raise
    finally:
        try:
            process.stdin.close()
        finally:
            if log_handle:
                log_handle.close()
    code = process.wait()
    if code != 0:
        detail = Path(log_path).read_text(encoding="utf-8", errors="replace")[-1200:] if log_path else ""
        raise RuntimeError(f"编码器退出码 {code}: {detail}")
    if progress:
        progress(1.0)
    if not output.exists() or output.stat().st_size < 32:
        raise RuntimeError("编码器没有产生有效文件")
    return {
        "output": str(output), "width": width, "height": height, "fps": fps, "frames": total,
        "duration": duration, "format": fmt, "bytes": output.stat().st_size,
        "seconds": round(time.perf_counter() - started, 2), "model": model.stats,
    }


def encode_preview(raw_bgr: np.ndarray, plan: dict, duration: int, output: Path, master: float | None = None) -> dict:
    """Low resolution, 12 fps H.264 preview intended for a looping video tag."""
    return encode(raw_bgr, plan, duration, output, fmt="mp4", fps=PREVIEW_FPS, max_side=900, master=master)
