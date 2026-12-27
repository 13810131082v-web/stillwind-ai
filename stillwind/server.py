"""Local API and static web server for Stillwind AI.

Stdlib HTTP + one background render thread per export.  The server binds to
loopback by default; uploads and AI keys never leave the machine except for
the explicit, user-triggered request to the chosen model provider.
"""
from __future__ import annotations
import argparse
import copy
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import traceback
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__
from .director import AISettings, DirectorError, DEFAULT_BASE_URL, DEFAULT_MODEL, analyze_image, validate_base_url
from .examples import EXAMPLES, silver_plan
from .plans import PlanError, sanitize_plan
from .renderer import EXPORT_FPS, PREVIEW_FPS, encode, encode_preview, load_image, prepare_upload

ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"
EXAMPLES_ROOT = ROOT / "examples"
MAX_UPLOAD = 30 * 1024 * 1024
ID_RE = re.compile(r"^[0-9a-f]{8}$")
JOB_RE = re.compile(r"^[0-9a-f]{16}$")


class APIError(Exception):
    def __init__(self, message, status=400, code="bad_request"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class App:
    def __init__(self, data_dir=None):
        self.root = ROOT
        self.web = WEB_ROOT
        self.examples = EXAMPLES_ROOT
        self.data = Path(data_dir or os.environ.get("STILLWIND_DATA_DIR") or (ROOT / "data")).resolve()
        self.projects = self.data / "projects"
        self.jobs_dir = self.data / "jobs"
        self.projects.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.render_lock = threading.Lock()

    def project_dir(self, project_id):
        if not isinstance(project_id, str) or not ID_RE.fullmatch(project_id):
            raise APIError("项目编号不正确。", 400, "bad_project")
        directory = self.projects / project_id
        if not (directory / "meta.json").is_file():
            raise APIError("找不到这个图片项目，请重新上传。", 404, "project_missing")
        return directory

    def meta(self, project_id):
        directory = self.project_dir(project_id)
        info = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        info["image_url"] = f"/api/projects/{project_id}/image"
        info["preview_url"] = f"/api/projects/{project_id}/preview"
        return info

    def create_project(self, raw, filename):
        if not raw:
            raise APIError("没有收到图片内容。", 400, "empty_upload")
        if len(raw) > MAX_UPLOAD:
            raise APIError("图片超过 30 MB，请压缩后再试。", 413, "too_large")
        project_id = uuid.uuid4().hex[:8]
        directory = self.projects / project_id
        directory.mkdir(parents=True, exist_ok=False)
        try:
            width, height, resized = prepare_upload(raw, directory / "source.png")
        except PlanError as exc:
            shutil.rmtree(directory, ignore_errors=True)
            raise APIError(str(exc), 422, "bad_image") from exc
        safe = Path(str(filename or "upload.png").replace("\\", "/")).name[:90] or "upload.png"
        safe = re.sub(r"[\x00-\x1f\x7f]", "", safe)
        info = {"id": project_id, "filename": safe, "width": width, "height": height, "resized": resized,
                "created": int(time.time()), "source": "upload"}
        (directory / "meta.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
        return self.meta(project_id)

    def example_info(self, example):
        return {"id": example["id"], "title": example["title"], "subtitle": example["subtitle"],
                "accent": example["accent"], "width": 1184, "height": 2232,
                "image_url": f"/api/examples/{example['id']}/image"}

    def open_example(self, example_id):
        example = next((e for e in EXAMPLES if e["id"] == example_id), None)
        if example is None:
            raise APIError("没有这个示例。", 404, "example_missing")
        asset = self.examples / "assets" / example["file"]
        info = self.create_project(asset.read_bytes(), example["file"])
        project_id = info["id"]
        directory = self.project_dir(project_id)
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        meta["source"] = "example:" + example_id
        meta["title"] = example["title"]
        (directory / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        return {"project": self.meta(project_id), "plan": silver_plan(), "duration": example["duration"], "offline": True}

    def new_job(self, project_id, fmt, req):
        directory = self.project_dir(project_id)
        raw = load_image(directory / "source.png")
        try:
            plan = sanitize_plan(req.get("plan"), keep_empty=False)
        except PlanError as exc:
            raise APIError(str(exc), 422, "bad_plan") from exc
        duration = int(req.get("duration", 6))
        if duration not in (4, 6, 8):
            raise APIError("时长可选 4、6 或 8 秒。", 400, "bad_duration")
        if fmt not in ("mp4", "gif"):
            raise APIError("导出格式仅支持 MP4 或 GIF。", 400, "bad_format")
        master_raw = req.get("master", plan["master"])
        try:
            master = max(0.05, min(2.0, float(master_raw)))
        except (TypeError, ValueError):
            master = 1.0
        job_id = uuid.uuid4().hex[:16]
        output = self.jobs_dir / f"{job_id}.{fmt}"
        record = {"id": job_id, "status": "queued", "progress": 0, "stage": "排队中", "format": fmt,
                  "project_id": project_id, "created": time.time(), "output": str(output), "filename": f"stillwind-{project_id}.{fmt}"}
        with self.jobs_lock:
            self.jobs[job_id] = record
        thread = threading.Thread(target=self._run_job, args=(job_id, raw, plan, duration, fmt, master, output), daemon=True)
        thread.start()
        return self.job_view(job_id)

    def _update_job(self, job_id, **changes):
        with self.jobs_lock:
            self.jobs[job_id].update(changes)

    def _run_job(self, job_id, raw, plan, duration, fmt, master, output):
        log_path = output.with_suffix(output.suffix + ".log")
        try:
            with self.render_lock:
                self._update_job(job_id, status="rendering", stage="AI 运动方案已锁定 · 渲染中", progress=1)
                def progress(value):
                    self._update_job(job_id, progress=max(1, min(99, int(round(value * 100)))), stage="正在逐帧渲染并编码")
                if fmt == "gif":
                    result = encode(raw, plan, duration, output, fmt="gif", fps=PREVIEW_FPS, max_side=640, master=master, progress=progress, log_path=log_path)
                else:
                    result = encode(raw, plan, duration, output, fmt="mp4", fps=EXPORT_FPS, max_side=None, master=master, progress=progress, log_path=log_path)
            try:
                log_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._update_job(job_id, status="done", progress=100, stage="成片好了", finished=time.time(), result=result,
                             download_url=f"/api/jobs/{job_id}/download")
        except Exception as exc:
            # Keep diagnostic detail local; never include secrets or request bodies.
            detail = f"{type(exc).__name__}: {exc}"
            try:
                log_path.write_text(detail + "\n" + traceback.format_exc(), encoding="utf-8")
            except OSError:
                pass
            self._update_job(job_id, status="error", progress=0, stage="导出遇到问题", error="成片导出没有完成。可以降低时长再试，或查看本机日志。", finished=time.time())

    def job_view(self, job_id):
        if not isinstance(job_id, str) or not JOB_RE.fullmatch(job_id):
            raise APIError("任务编号不正确。", 400, "bad_job")
        with self.jobs_lock:
            record = self.jobs.get(job_id)
            if record is None:
                raise APIError("找不到这个导出任务。", 404, "job_missing")
            view = {k: v for k, v in record.items() if k not in ("output", "created")}
        if view["status"] == "done":
            view["elapsed"] = round(view.get("finished", time.time()) - record["created"], 1)
        return view

    def analyze(self, project_id, body):
        directory = self.project_dir(project_id)
        env = AISettings.from_environment()
        key = str(body.get("api_key") or "").strip() or env.api_key
        base_url = str(body.get("base_url") or env.base_url or DEFAULT_BASE_URL).strip()
        model = str(body.get("model") or env.model or DEFAULT_MODEL).strip()
        validate_base_url(base_url)
        settings = AISettings(api_key=key, base_url=base_url, model=model)
        intent = body.get("intent") if isinstance(body.get("intent"), str) else ""
        result = analyze_image((directory / "source.png").read_bytes(), "image/png", intent, settings)
        return result


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "Stillwind/" + __version__

        def log_message(self, fmt, *args):
            # Request line + status only. Bodies, headers and API keys are never logged.
            if os.environ.get("STILLWIND_QUIET") != "1":
                print("[http] " + (fmt % args), flush=True)

        def send_json(self, obj, status=200):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def error_json(self, status, message, code="error"):
            self.send_json({"ok": False, "error": {"code": code, "message": message}}, status)

        def body_bytes(self, max_size):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise APIError("Content-Length 不正确。", 400, "bad_length")
            if length < 0 or length > max_size:
                raise APIError("请求内容过大。", 413, "too_large")
            return self.rfile.read(length)

        def json_body(self, max_size=1024 * 1024):
            raw = self.body_bytes(max_size)
            try:
                obj = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise APIError("请求应为合法 JSON。", 400, "bad_json") from exc
            if not isinstance(obj, dict):
                raise APIError("JSON 顶层应为对象。", 400, "bad_json")
            return obj

        def send_file(self, path: Path, content_type=None, download=None):
            path = Path(path)
            if not path.is_file():
                self.error_json(404, "文件不存在。", "not_found")
                return
            length = path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", content_type or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store" if download else "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            if download:
                fallback = re.sub(r"[^A-Za-z0-9_.-]", "_", download)
                self.send_header("Content-Disposition", f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{urllib.parse.quote(download)}')
            self.end_headers()
            try:
                with open(path, "rb") as handle:
                    shutil.copyfileobj(handle, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            try:
                parsed = urllib.parse.urlsplit(self.path)
                path = urllib.parse.unquote(parsed.path)
                if path == "/api/health":
                    env = AISettings.from_environment()
                    self.send_json({"ok": True, "name": "Stillwind AI", "version": __version__, "ai": {
                        "configured": bool(env.api_key), "model": env.model or DEFAULT_MODEL,
                        "base_url": env.base_url or DEFAULT_BASE_URL, "source": "environment" if env.api_key else "none"}})
                    return
                if path == "/api/examples":
                    self.send_json({"ok": True, "examples": [app.example_info(x) for x in EXAMPLES]})
                    return
                m = re.fullmatch(r"/api/examples/([a-z0-9_-]{1,24})/image", path)
                if m:
                    example = next((e for e in EXAMPLES if e["id"] == m.group(1)), None)
                    if example is None:
                        raise APIError("没有这个示例。", 404, "example_missing")
                    self.send_file(app.examples / "assets" / example["file"], "image/jpeg")
                    return
                m = re.fullmatch(r"/api/projects/([0-9a-f]{8})(?:/(image|preview))?", path)
                if m:
                    project_id, resource = m.groups()
                    directory = app.project_dir(project_id)
                    if resource == "image":
                        self.send_file(directory / "source.png", "image/png")
                    elif resource == "preview":
                        self.send_file(directory / "preview.mp4", "video/mp4")
                    else:
                        self.send_json({"ok": True, "project": app.meta(project_id)})
                    return
                m = re.fullmatch(r"/api/jobs/([0-9a-f]{16})(?:/download)?", path)
                if m:
                    job_id = m.group(1)
                    if path.endswith("/download"):
                        with app.jobs_lock:
                            record = app.jobs.get(job_id)
                        if not record or record.get("status") != "done":
                            raise APIError("成片尚未准备好。", 404, "not_ready")
                        mime = "video/mp4" if record["format"] == "mp4" else "image/gif"
                        self.send_file(Path(record["output"]), mime, record["filename"])
                    else:
                        self.send_json({"ok": True, "job": app.job_view(job_id)})
                    return
                if path.startswith("/api/"):
                    self.error_json(404, "接口不存在。", "not_found")
                    return
                # Static assets. Everything is local; no CDN, fonts or trackers.
                if path == "/":
                    path = "/index.html"
                relative = path.lstrip("/")
                target = (app.web / relative).resolve()
                if app.web.resolve() not in target.parents and target != app.web.resolve():
                    self.error_json(403, "禁止访问。", "forbidden")
                    return
                if not target.is_file():
                    self.error_json(404, "页面资源不存在。", "not_found")
                    return
                self.send_file(target)
            except (BrokenPipeError, ConnectionResetError):
                return
            except APIError as exc:
                self.error_json(exc.status, exc.message, exc.code)
            except PlanError as exc:
                self.error_json(422, str(exc), "bad_plan")
            except Exception:
                traceback.print_exc()
                self.error_json(500, "本地服务遇到内部错误，请查看终端日志。", "internal_error")

        def do_POST(self):
            try:
                parsed = urllib.parse.urlsplit(self.path)
                path = urllib.parse.unquote(parsed.path)
                if path == "/api/projects":
                    raw = self.body_bytes(MAX_UPLOAD + 1024)
                    filename = urllib.parse.unquote(self.headers.get("X-File-Name", "upload.png"))
                    self.send_json({"ok": True, "project": app.create_project(raw, filename)}, 201)
                    return
                m = re.fullmatch(r"/api/examples/([a-z0-9_-]{1,24})/open", path)
                if m:
                    self.body_bytes(4096)
                    self.send_json({"ok": True, **app.open_example(m.group(1))})
                    return
                m = re.fullmatch(r"/api/projects/([0-9a-f]{8})/(preview|export|analyze)", path)
                if m:
                    project_id, action = m.groups()
                    body = self.json_body(max_size=2 * 1024 * 1024 if action == "analyze" else 8 * 1024 * 1024)
                    if action == "analyze":
                        result = app.analyze(project_id, body)
                        self.send_json({"ok": True, **result})
                    elif action == "preview":
                        directory = app.project_dir(project_id)
                        raw = load_image(directory / "source.png")
                        try:
                            plan = sanitize_plan(body.get("plan"), keep_empty=False)
                        except PlanError as exc:
                            raise APIError(str(exc), 422, "bad_plan") from exc
                        duration = body.get("duration", 6)
                        if duration not in (4, 6, 8):
                            raise APIError("时长可选 4、6 或 8 秒。", 400, "bad_duration")
                        master = body.get("master", plan["master"])
                        try:
                            master = max(0.05, min(2.0, float(master)))
                        except (TypeError, ValueError):
                            master = 1.0
                        with app.render_lock:
                            result = encode_preview(raw, plan, duration, directory / "preview.mp4", master=master)
                        self.send_json({"ok": True, "preview_url": f"/api/projects/{project_id}/preview?v={int(time.time() * 1000)}",
                                        "meta": {"width": result["width"], "height": result["height"], "fps": result["fps"], "frames": result["frames"], "seconds": result["seconds"], "stats": result["model"]}})
                    else:
                        job = app.new_job(project_id, str(body.get("format", "mp4")).lower(), body)
                        self.send_json({"ok": True, "job": job}, 202)
                    return
                self.error_json(404, "接口不存在。", "not_found")
            except (BrokenPipeError, ConnectionResetError):
                return
            except APIError as exc:
                self.error_json(exc.status, exc.message, exc.code)
            except DirectorError as exc:
                self.error_json(exc.status, str(exc), exc.code)
            except PlanError as exc:
                self.error_json(422, str(exc), "bad_plan")
            except Exception:
                traceback.print_exc()
                self.error_json(500, "本地服务遇到内部错误，请查看终端日志。", "internal_error")

    return Handler


def make_server(host="127.0.0.1", port=8765, data_dir=None):
    app = App(data_dir=data_dir)
    server = ThreadingHTTPServer((host, int(port)), make_handler(app))
    server.daemon_threads = True
    return server, app


def main(argv=None):
    parser = argparse.ArgumentParser(description="微动 AI · Stillwind local studio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    server = None
    for port in range(args.port, args.port + 10):
        try:
            server, app = make_server(args.host, port, args.data_dir)
            break
        except OSError:
            continue
    if server is None:
        raise SystemExit("没有找到可用的本地端口。")
    url = f"http://{args.host}:{server.server_address[1]}"
    print("\n  微动 AI · Stillwind\n  " + "─" * 40)
    print(f"  本地工作台   {url}")
    print(f"  图片与项目   {app.data}")
    configured = bool(AISettings.from_environment().api_key)
    print(f"  AI 导演      {'环境变量已配置' if configured else '未配置（离线示例与手动图层可用）'}")
    print("  按 Ctrl+C 结束\n", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n正在关闭微动 AI…")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
