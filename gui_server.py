#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地草稿台：提供 GUI，启动后自动打开浏览器。"""

from __future__ import annotations

import json
import mimetypes
import os
import subprocess
import sys
import threading
import traceback
import uuid
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import parse_qs, unquote, urlparse

import wechat_html_draft as whd

ROOT = Path(__file__).resolve().parent
GUI_DIR = ROOT / "gui"
JOBS: Dict[str, Dict[str, object]] = {}
JOBS_LOCK = threading.Lock()
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
ALLOWED_OPEN_HOSTS = {
    "developers.weixin.qq.com",
    "mp.weixin.qq.com",
    "api.weixin.qq.com",
}


def json_bytes(payload: object, status: int = 200) -> tuple:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def choose_path(kind: str) -> str:
    if sys.platform != "darwin":
        raise whd.DraftError("当前系统请直接把文件路径填进输入框。")
    if kind == "cover":
        script = 'POSIX path of (choose file with prompt "选择封面图" of type {"png", "jpg", "jpeg", "public.image"})'
    elif kind == "folder":
        script = 'POSIX path of (choose folder with prompt "选择稿件目录")'
    else:
        script = 'POSIX path of (choose file with prompt "选择公众号排版 HTML" of type {"html", "public.html"})'
    result = subprocess.run(
        ["osascript", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def open_url(url: str) -> None:
    if not url:
        return
    parsed = urlparse(url)
    if parsed.scheme in {"http", "https"}:
        host = (parsed.hostname or "").lower()
        if host in ALLOWED_OPEN_HOSTS or host.endswith(".weixin.qq.com") or host.endswith(".qq.com"):
            webbrowser.open(url)
            return
        if host in {"127.0.0.1", "localhost"}:
            webbrowser.open(url)
            return
        raise whd.DraftError("只能打开微信官方页面或本机草稿台。")
    if parsed.scheme == "file":
        path = Path(unquote(parsed.path))
        if path.is_file() and path.suffix.lower() in {".html", ".htm"}:
            webbrowser.open(url)
            return
    raise whd.DraftError("这个地址不能从草稿台打开。")


def resolve_media(raw: str) -> Path:
    path = Path(unquote(raw or "")).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() not in IMAGE_SUFFIXES:
        raise whd.DraftError("找不到这张图片。")
    return path


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(GUI_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        sys.stderr.write("[gui] " + (format % args) + "\n")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _same_origin(self) -> bool:
        """只接受本机页面发来的请求，挡住跨站请求和 DNS 重绑定。"""
        host = self.headers.get("Host") or ""
        bound = self.server.server_address[0]
        if bound in {"127.0.0.1", "::1"}:
            if (urlparse(f"//{host}").hostname or "") not in {"127.0.0.1", "localhost", "::1"}:
                return False
        origin = self.headers.get("Origin")
        if origin is not None and urlparse(origin).netloc != host:
            return False
        if self.headers.get("Sec-Fetch-Site") == "cross-site" and self.path.startswith("/api/"):
            return False
        return True

    def _read_json(self) -> Dict[str, object]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise whd.DraftError("请求体必须是 JSON 对象。")
        return data

    def do_GET(self) -> None:  # noqa: N802
        if not self._same_origin():
            self._send(*json_bytes({"error": "只接受本机草稿台页面的请求"}, 403))
            return
        parsed = urlparse(self.path)
        if parsed.path == "/api/bootstrap":
            whd.load_config_files()
            app_id, secret = whd.read_credentials()
            self._send(
                *json_bytes(
                    {
                        "articles": whd.scan_articles(),
                        "app_id": app_id,
                        "has_secret": bool(secret),
                        "pillow": whd.pillow_ready(),
                        "links": dict(whd.OFFICIAL_LINKS),
                    }
                )
            )
            return
        if parsed.path.startswith("/api/jobs/"):
            job_id = parsed.path.rsplit("/", 1)[-1]
            with JOBS_LOCK:
                job = JOBS.get(job_id)
            if not job:
                self._send(*json_bytes({"error": "找不到这个任务"}, 404))
                return
            self._send(*json_bytes(job))
            return
        if parsed.path == "/api/ip":
            self._send(*json_bytes({"public_ip": whd.public_ip()}))
            return
        if parsed.path == "/api/media":
            query = parse_qs(parsed.query)
            try:
                media = resolve_media((query.get("path") or [""])[0])
            except whd.DraftError as exc:
                self._send(*json_bytes({"error": str(exc)}, 404))
                return
            data = media.read_bytes()
            mime = mimetypes.guess_type(media.name)[0] or "application/octet-stream"
            self._send(200, data, mime)
            return
        if parsed.path in {"/", "/index.html"}:
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if not self._same_origin() or content_type != "application/json":
            self._send(*json_bytes({"error": "只接受本机草稿台页面的请求"}, 403))
            return
        parsed = urlparse(self.path)
        try:
            payload = self._read_json()
            if parsed.path == "/api/inspect":
                html = Path(str(payload.get("html") or ""))
                cover = Path(str(payload["cover"])) if payload.get("cover") else None
                info = whd.inspect_article(
                    html,
                    cover=cover,
                    title=str(payload.get("title") or "") or None,
                    digest=str(payload.get("digest") or "") or None,
                )
                self._send(*json_bytes(whd.serialize_inspect(info)))
                return
            if parsed.path == "/api/credentials":
                app_id = str(payload.get("app_id") or "").strip()
                secret = str(payload.get("secret") or "").strip()
                path = whd.save_credentials(app_id, secret)
                self._send(*json_bytes({"ok": True, "path": str(path), "app_id": app_id}))
                return
            if parsed.path == "/api/doctor":
                html = payload.get("html")
                status = whd.run_doctor(Path(str(html)) if html else None)
                self._send(*json_bytes(status))
                return
            if parsed.path == "/api/browse":
                path = choose_path(str(payload.get("kind") or "html"))
                self._send(*json_bytes({"path": path}))
                return
            if parsed.path == "/api/open":
                open_url(str(payload.get("url") or ""))
                self._send(*json_bytes({"ok": True}))
                return
            if parsed.path == "/api/open-file":
                target = Path(str(payload.get("path") or "")).expanduser().resolve()
                if not target.is_file():
                    raise whd.DraftError("找不到这个文件。")
                open_url(target.as_uri())
                self._send(*json_bytes({"ok": True}))
                return
            if parsed.path == "/api/draft":
                job_id = uuid.uuid4().hex
                job = {
                    "id": job_id,
                    "status": "running",
                    "logs": [],
                    "result": None,
                    "error": "",
                }
                with JOBS_LOCK:
                    JOBS[job_id] = job

                def worker() -> None:
                    def log(message: str) -> None:
                        with JOBS_LOCK:
                            logs = list(job["logs"])  # type: ignore[arg-type]
                            logs.append(message)
                            job["logs"] = logs

                    try:
                        result = whd.run_draft(
                            Path(str(payload.get("html") or "")),
                            title=str(payload.get("title") or "") or None,
                            digest=str(payload.get("digest") or "") or None,
                            author=str(payload.get("author") or "") or None,
                            cover=Path(str(payload["cover"])) if payload.get("cover") else None,
                            dry_run=bool(payload.get("dry_run")),
                            open_comment=bool(payload.get("open_comment")),
                            log=log,
                        )
                        with JOBS_LOCK:
                            job["status"] = "done"
                            job["result"] = result
                        if payload.get("open_browser", True) and not result.get("dry_run"):
                            target = str(result.get("preview_url") or result.get("mp_url") or "")
                            try:
                                open_url(target)
                            except whd.DraftError:
                                log("草稿已写入，但没能自动打开预览页。请手动打开公众号后台核对。")
                    except Exception as exc:  # noqa: BLE001
                        with JOBS_LOCK:
                            job["status"] = "error"
                            job["error"] = str(exc)
                            if not isinstance(exc, whd.DraftError):
                                job["error"] = f"{exc}"
                                traceback.print_exc()

                threading.Thread(target=worker, daemon=True).start()
                self._send(*json_bytes({"job_id": job_id}))
                return
            self._send(*json_bytes({"error": "未知接口"}, 404))
        except whd.DraftError as exc:
            self._send(*json_bytes({"error": str(exc)}, 400))
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send(*json_bytes({"error": str(exc)}, 500))


def serve(host: str = "127.0.0.1", port: int = 8777, open_browser: bool = True) -> int:
    os.chdir(ROOT)
    httpd = None
    last_error: Optional[Exception] = None
    for candidate in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer((host, candidate), Handler)
            port = candidate
            break
        except OSError as exc:
            last_error = exc
    if httpd is None:
        raise whd.DraftError(f"无法启动本地界面：{last_error}")
    url = f"http://{host}:{port}/"
    print(f"草稿台已启动：{url}", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
        print("正在打开浏览器…", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止草稿台。")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(serve())
