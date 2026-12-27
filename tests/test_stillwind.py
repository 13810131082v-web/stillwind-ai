"""Dependency-free unit/integration tests for the Stillwind MVP.

Run with the project's Python environment:
    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2
import numpy as np
from PIL import Image

from stillwind.director import AISettings, DirectorError, analyze_image, endpoint_for, extract_json, validate_base_url
from stillwind.examples import silver_plan
from stillwind.plans import PlanError, sanitize_plan
from stillwind.renderer import EXPORT_FPS, PREVIEW_FPS, MotionModel, encode, load_image, prepare_upload


def synthetic_image(w=180, h=260):
    """High-contrast drawing-like fixture: vertical/curved strokes plus lights."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.zeros((h, w, 3), np.uint8)
    img[:] = (40, 32, 28)
    # smooth pastel backdrop
    for c, base in enumerate((160, 145, 130)):
        img[:, :, c] = np.clip(base + 32 * np.sin(xx / 31 + c) * np.cos(yy / 51 + c), 0, 255).astype(np.uint8)
    # dark and light ribbons crossing the frame
    cv2.line(img, (32, 48), (57, 103), (218, 232, 243), 5, cv2.LINE_AA)
    cv2.line(img, (57, 103), (89, 179), (233, 242, 250), 4, cv2.LINE_AA)
    cv2.line(img, (71, 56), (48, 123), (35, 40, 54), 4, cv2.LINE_AA)
    cv2.circle(img, (145, 56), 10, (239, 224, 171), -1, cv2.LINE_AA)
    cv2.circle(img, (128, 220), 15, (213, 193, 168), -1, cv2.LINE_AA)
    return img


def small_plan():
    return {
        "title": "测试微风", "direction": [1, .08], "master": 1,
        "layers": [
            {"id": "s", "name": "细丝", "kind": "sway", "radius": .018, "strength": .6, "cycles": 2, "phase": .3, "flex": .35,
             "strokes": [[[.14, .16], [.24, .30], [.36, .50], [.46, .72]]]},
            {"id": "w", "name": "水面", "kind": "wave", "radius": .055, "strength": .4, "cycles": 2, "phase": .8, "flex": .4,
             "strokes": [[[.08, .82], [.28, .855], [.56, .82], [.82, .85]]]},
            {"id": "g", "name": "灯", "kind": "glow", "radius": .045, "strength": .5, "cycles": 3, "phase": .4, "flex": 0,
             "strokes": [[[.80, .215], [.81, .225]]]},
        ],
    }


class PlanTests(unittest.TestCase):
    def test_normalizes_and_clamps_hostile_input(self):
        raw = small_plan()
        raw["layers"][0]["strength"] = 999
        raw["layers"][0]["cycles"] = 2.4
        raw["layers"][0]["strokes"][0].append([1000, -5])  # pixel-like garbage is dropped
        raw["direction"] = [8, 0]
        raw["layers"][0]["color"] = "expression(evil)"
        clean = sanitize_plan(raw)
        layer = clean["layers"][0]
        self.assertEqual(layer["strength"], 1.0)
        self.assertEqual(layer["cycles"], 2)
        self.assertEqual(len(layer["strokes"][0]), 4)
        self.assertAlmostEqual(clean["direction"][0], 1.0)
        self.assertRegex(layer["color"], r"^#[0-9a-f]{6}$")

    def test_rejects_unknown_kind_and_missing_paint(self):
        with self.assertRaises(PlanError):
            sanitize_plan({"layers": [{"kind": "teleport", "strokes": [[[.1, .1], [.2, .2]]]}]})
        with self.assertRaises(PlanError):
            sanitize_plan({"layers": []})
        empty = sanitize_plan({"layers": []}, keep_empty=True)
        self.assertEqual(empty["layers"], [])

    def test_filters_bad_strokes_and_invisible_does_not_render(self):
        raw = {"layers": [{"kind": "sway", "visible": False, "strokes": [[[.1, .2]]]}]}
        plan = sanitize_plan(raw)
        self.assertEqual(plan["layers"][0]["strokes"], [[[.1, .2], [.1, .2]]])
        model = MotionModel(synthetic_image(), plan, 4)
        self.assertEqual(model.stats["layers"], 0)


class UploadAndRendererTests(unittest.TestCase):
    def test_upload_png_flattens_alpha_and_rejects_nonimage(self):
        with tempfile.TemporaryDirectory() as td:
            image = Image.new("RGBA", (96, 128), (255, 0, 0, 128))
            buf = io.BytesIO(); image.save(buf, "PNG")
            out = Path(td) / "source.png"
            w, h, resized = prepare_upload(buf.getvalue(), out, max_side=100)
            self.assertEqual((w, h), (75, 100)); self.assertTrue(resized)
            loaded = cv2.imread(str(out)); self.assertEqual(loaded.shape, (100, 75, 3))
            with self.assertRaises(PlanError):
                prepare_upload(b"not an image", out)

    def test_three_motion_kinds_are_visible_deterministic_and_periodic(self):
        raw = synthetic_image(); plan = sanitize_plan(small_plan()); duration = 4
        model = MotionModel(raw, plan, duration)
        self.assertEqual(model.stats["layers"], 3)
        self.assertEqual(len(model.ribbons), 1)
        self.assertEqual(len(model.waves), 1)
        self.assertEqual(len(model.glows), 1)
        self.assertGreater(model.stats["mask_pixels"], 0)
        a = model.frame_at(.42); b = model.frame_at(.42)
        self.assertEqual(a.shape, raw.shape); self.assertEqual(a.dtype, np.uint8)
        self.assertTrue(np.array_equal(a, b), "Rendering must be deterministic")
        self.assertGreater(float(cv2.absdiff(raw, a).mean()), .03)
        # An untouched corner and a face-like block away from all strokes stay exact.
        self.assertTrue(np.array_equal(raw[:20, :20], a[:20, :20]))
        self.assertTrue(np.array_equal(raw[110:145, 85:118], a[110:145, 85:118]))
        # Integer cycles close the loop exactly (within rounding at 2π boundaries).
        start, end = model.frame_at(0), model.frame_at(float(duration))
        self.assertLessEqual(int(cv2.absdiff(start, end).max()), 1)

    def test_each_kind_changes_pixels_by_itself(self):
        raw = synthetic_image(); base = small_plan()
        for kind in ("sway", "wave", "glow"):
            plan = json.loads(json.dumps(base)); plan["layers"] = [x for x in plan["layers"] if x["kind"] == kind]
            model = MotionModel(raw, sanitize_plan(plan), 4)
            frames = [model.frame_at(t) for t in (0, .35, .7, 1.05)]
            peak = max(float(cv2.absdiff(raw, f).mean()) for f in frames)
            self.assertGreater(peak, .012, kind)
        # glow is brightness-only: the bright lamp center gets brighter somewhere in its cycle
        gl = json.loads(json.dumps(base)); gl["layers"] = [gl["layers"][2]]
        gm = MotionModel(raw, sanitize_plan(gl), 4)
        values = [float(gm.frame_at(t)[56, 145].mean()) for t in np.linspace(0, 4, 17)]
        self.assertGreater(max(values) - min(values), 2.0)

    def test_mp4_and_gif_are_real_loop_files(self):
        raw = synthetic_image(); plan = sanitize_plan(small_plan())
        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / "test.mp4"; progress = []
            info = encode(raw, plan, 1, mp4, fmt="mp4", fps=8, progress=progress.append)
            self.assertEqual((info["frames"], info["fps"], info["width"], info["height"]), (8, 8, 180, 260))
            self.assertGreater(mp4.stat().st_size, 1000); self.assertEqual(progress[-1], 1.0)
            cap = cv2.VideoCapture(str(mp4)); frames = []
            while True:
                ok, frame = cap.read()
                if not ok: break
                frames.append(frame)
            cap.release(); self.assertEqual(len(frames), 8); self.assertEqual(frames[0].shape, (260, 180, 3))
            self.assertGreater(float(cv2.absdiff(frames[0], frames[2]).mean()), .02)
            gif = Path(td) / "test.gif"
            ginfo = encode(raw, plan, 1, gif, fmt="gif", fps=8, max_side=120)
            self.assertLessEqual(max(ginfo["width"], ginfo["height"]), 120)
            pic = Image.open(gif); self.assertEqual(pic.format, "GIF"); self.assertEqual(pic.n_frames, 8); self.assertEqual(pic.info.get("loop"), 0)
            pic.close()

    def test_full_size_example_renders_expected_region_changes(self):
        # The source JPEG is part of the bundled local demo. This is a single-frame render, not a full encode.
        raw = load_image(ROOT / "examples" / "assets" / "silver-hair.jpg")
        plan = sanitize_plan(silver_plan()); model = MotionModel(raw, plan, 6)
        a, b = model.frame_at(0), model.frame_at(.75)
        self.assertEqual(len(model.ribbons), 9)
        self.assertGreater(float(cv2.absdiff(a[580:940, :398], b[580:940, :398]).mean()), .5)
        self.assertTrue(np.array_equal(a[1120:1390, 329:801], b[1120:1390, 329:801]), "Face/eye block must stay pixel-exact before encoding")


class _Provider(BaseHTTPRequestHandler):
    captured = {}
    def log_message(self, *args): pass
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        type(self).captured = {"path": self.path, "auth": self.headers.get("Authorization"), "body": json.loads(body)}
        if self.headers.get("Authorization") != "Bearer sk-test-only":
            self.send_response(401); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(b'{"error":{"message":"bad test key sk-secret-do-not-echo"}}'); return
        score = {"title": "月光微风", "description": "发丝轻动，面部静止。", "direction": [1, .05], "layers": [
            {"name": "左侧发丝", "kind": "sway", "strength": .3, "cycles": 1, "phase": .2, "flex": -.2, "radius": .006, "strokes": [[[.15, .3], [.12, .4], [.18, .52]]]},
            {"name": "灯火", "kind": "glow", "strength": .25, "cycles": 2, "phase": .1, "flex": 0, "radius": .03, "strokes": [[[.8, .2]]]}]}
        response = {"model": "mock-vision", "choices": [{"message": {"content": "```json\n" + json.dumps(score, ensure_ascii=False) + "\n```"}}], "usage": {"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200}}
        data = json.dumps(response).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


class DirectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Provider); cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True); cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close()

    def test_endpoint_validation_and_json_extraction(self):
        self.assertEqual(endpoint_for("https://api.deepseek.com/"), "https://api.deepseek.com/chat/completions")
        self.assertEqual(endpoint_for("http://127.0.0.1:1234/v1"), "http://127.0.0.1:1234/v1/chat/completions")
        with self.assertRaises(DirectorError): validate_base_url("http://example.com/v1")
        self.assertEqual(extract_json('prefix ```json\n{"title":"好的","layers":[]}\n```'), {"title": "好的", "layers": []})
        with self.assertRaises(PlanError): extract_json("no object here")

    def test_vision_request_returns_valid_motion_score_without_leaking_key(self):
        settings = AISettings("sk-test-only", f"http://127.0.0.1:{self.port}/v1", "mock-vision")
        result = analyze_image(b"fake-png-bytes-for-transport-test", "image/png", "风小一点", settings, timeout=5)
        sent = _Provider.captured
        self.assertEqual(sent["path"], "/v1/chat/completions"); self.assertEqual(sent["auth"], "Bearer sk-test-only")
        self.assertEqual(sent["body"]["model"], "mock-vision")
        self.assertEqual(sent["body"]["messages"][1]["content"][0]["text"], "请为这张图设计微动循环运动方案。\n用户意图：风小一点")
        self.assertTrue(sent["body"]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        plan = result["plan"]
        self.assertEqual(plan["title"], "月光微风"); self.assertEqual(len(plan["layers"]), 2)
        self.assertEqual(plan["layers"][0]["kind"], "sway")
        self.assertEqual(result["provider"]["usage"]["total_tokens"], 200)
        self.assertNotIn("sk-test-only", json.dumps(result))

    def test_auth_and_configuration_errors_are_actionable(self):
        with self.assertRaises(DirectorError) as ctx: analyze_image(b"x", "image/png", "", AISettings(""))
        self.assertEqual(ctx.exception.code, "not_configured")
        settings = AISettings("wrong-key", f"http://127.0.0.1:{self.port}", "mock-vision")
        with self.assertRaises(DirectorError) as ctx: analyze_image(b"x", "image/png", "", settings, timeout=5)
        self.assertEqual(ctx.exception.code, "auth_failed"); self.assertIn("API Key", str(ctx.exception))
        self.assertNotIn("sk-secret-do-not-echo", str(ctx.exception))


class ServerTests(unittest.TestCase):
    def setUp(self):
        from stillwind.server import make_server
        self.tmp = tempfile.TemporaryDirectory(); self.env = patch.dict(os.environ, {"STILLWIND_API_KEY": "", "DEEPSEEK_API_KEY": "", "STILLWIND_QUIET": "1"})
        self.env.start()
        self.server, self.app = make_server("127.0.0.1", 0, self.tmp.name)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.env.stop(); self.tmp.cleanup()

    def call(self, path, payload=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        request = urllib.request.Request(self.base + path, data=data, headers=headers or ({"Content-Type": "application/json"} if payload is not None else {}))
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, response.read(), response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), exc.headers

    def jsoncall(self, path, payload=None, headers=None, raw=None):
        status, body, _ = self.call(path, payload, headers, raw); return status, json.loads(body)

    def test_static_security_headers_and_health(self):
        status, body, headers = self.call("/")
        self.assertEqual(status, 200); self.assertIn("微动", body.decode("utf-8")); self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        status, health = self.jsoncall("/api/health"); self.assertEqual(status, 200); self.assertFalse(health["ai"]["configured"])
        self.assertEqual(self.jsoncall("/api/examples")[1]["examples"][0]["id"], "silver")
        self.assertIn(self.jsoncall("/../stillwind/server.py")[0], (403, 404))

    def test_upload_ai_fallback_preview_and_export(self):
        buffer = io.BytesIO(); Image.new("RGBA", (180, 260), (50, 120, 130, 255)).save(buffer, "PNG")
        status, uploaded = self.jsoncall("/api/projects", headers={"Content-Type": "image/png", "X-File-Name": "tiny.png"}, raw=buffer.getvalue())
        self.assertEqual(status, 201); pid = uploaded["project"]["id"]; self.assertEqual((uploaded["project"]["width"], uploaded["project"]["height"]), (180, 260))
        self.assertEqual(self.call(uploaded["project"]["image_url"])[0], 200)
        status, missing = self.jsoncall(f"/api/projects/{pid}/analyze", {"intent": "微风", "api_key": ""})
        self.assertEqual(status, 400); self.assertEqual(missing["error"]["code"], "not_configured")
        status, rejected = self.jsoncall("/api/projects", headers={"Content-Type": "image/png"}, raw=b"not an image")
        self.assertEqual(status, 422); self.assertEqual(rejected["error"]["code"], "bad_image")
        # Empty layer list is not previewable.
        status, err = self.jsoncall(f"/api/projects/{pid}/preview", {"plan": {"layers": []}, "duration": 4}); self.assertEqual(status, 422)
        plan = small_plan()
        status, preview = self.jsoncall(f"/api/projects/{pid}/preview", {"plan": plan, "duration": 4, "master": 1})
        self.assertEqual(status, 200); self.assertEqual(preview["meta"]["fps"], PREVIEW_FPS); self.assertEqual(preview["meta"]["frames"], 48)
        cap = cv2.VideoCapture(str(Path(self.tmp.name) / "projects" / pid / "preview.mp4")); n = 0
        while cap.read()[0]: n += 1
        cap.release(); self.assertEqual(n, 48)
        status, job = self.jsoncall(f"/api/projects/{pid}/export", {"plan": plan, "duration": 4, "format": "gif", "master": 1}); self.assertEqual(status, 202); jid = job["job"]["id"]
        deadline = time.time() + 20
        while time.time() < deadline:
            status, view = self.jsoncall("/api/jobs/" + jid); state = view["job"]
            if state["status"] in ("done", "error"): break
            time.sleep(.08)
        self.assertEqual(state["status"], "done", state.get("error")); self.assertEqual(state["progress"], 100)
        self.assertEqual(state["result"]["format"], "gif"); self.assertEqual(state["result"]["frames"], 48)
        status, data, headers = self.call(state["download_url"]); self.assertEqual(status, 200); self.assertTrue(data.startswith(b"GIF8")); self.assertIn("attachment", headers["Content-Disposition"])

    def test_bundled_example_opens_with_valid_nine_layer_plan(self):
        status, data = self.jsoncall("/api/examples/silver/open", {})
        self.assertEqual(status, 200); self.assertEqual(data["project"]["width"], 1184); self.assertEqual(len(data["plan"]["layers"]), 9); self.assertTrue(data["offline"]); self.assertEqual(data["duration"], 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
