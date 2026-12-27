"""Regenerate the checked-in offline demo without any API key.

    python scripts/render_demo.py

The bundled silver-haired illustration is the original user-provided local
sample used to prove the renderer. Replace it with your own artwork under the
same filename (or add a new entry in stillwind/examples.py) before publishing
the repository.
"""
from __future__ import annotations
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cv2

from stillwind.examples import silver_plan
from stillwind.renderer import EXPORT_FPS, PREVIEW_FPS, encode, load_image
from stillwind.plans import sanitize_plan


def main():
    raw = load_image(ROOT / "examples/assets/silver-hair.jpg")
    plan = sanitize_plan(silver_plan()); assets = ROOT / "examples/assets"
    def progress(value): print(f"\r  render {value*100:5.1f}%", end="", flush=True)
    for fmt, fps, max_side, name in [("mp4", EXPORT_FPS, None, "silver-demo.mp4"), ("gif", PREVIEW_FPS, 640, "silver-demo.gif")]:
        print("Encoding", name); start = time.perf_counter()
        info = encode(raw, plan, 6, assets / name, fmt=fmt, fps=fps, max_side=max_side, progress=progress)
        print(f"\n  {info['width']}×{info['height']} · {info['frames']} frames · {info['bytes']/1048576:.2f} MB · {time.perf_counter()-start:.1f}s")
    first = cv2.VideoCapture(str(assets / "silver-demo.mp4"))
    ok, frame = first.read(); first.release()
    if ok:
        (ROOT / "docs").mkdir(exist_ok=True)
        cv2.imwrite(str(ROOT / "docs/demo-cover.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 94])


if __name__ == "__main__":
    main()
