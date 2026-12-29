"""Browser interface for downloading TikTok profiles.

Set APP_TOKEN when deploying through a hosted runtime.

Jobs and ZIP files remain local to one process. For reliable serverless
downloads, use an external worker, shared job storage, and object storage.
"""

from __future__ import annotations

import html
import importlib.util
import json
import logging
import os
import secrets
import tempfile
import threading
import webbrowser

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from tiktok_zipper.core import (
    Cancelled,
    Downloader,
    normalize_profile_url,
)


ROOT = Path(__file__).resolve().parent

APP_TOKEN = os.environ.get("APP_TOKEN", "").strip()

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

LOGGER = logging.getLogger(__name__)


class ConfigurationError(RuntimeError):
    pass


class JobManager:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.lock = threading.Lock()
        self.worker = None
        self.archive = None

        self.state = {
            "status": "idle",
            "logs": [],
            "message": "",
            "count": 0,
            "errors": 0,
        }

    def snapshot(self):
        with self.lock:
            return {
                **self.state,
                "logs": list(self.state["logs"]),
            }

    def log(self, line):
        with self.lock:
            self.state["logs"].append(line)
            self.state["logs"] = self.state["logs"][-300:]

    def start(self, raw_url, parallel=3):
        url, username = normalize_profile_url(raw_url)

        if type(parallel) is not int or not 1 <= parallel <= 4:
            raise ValueError(
                "Số video tải đồng thời phải từ 1 đến 4."
            )

        if importlib.util.find_spec("yt_dlp") is None:
            raise ValueError(
                "Chưa cài yt-dlp. "
                "Hãy làm theo hướng dẫn cài đặt trong README.md."
            )

        with self.lock:
            if self.state["status"] in ("running", "cancelling"):
                raise ValueError(
                    "Một tác vụ đang chạy. "
                    "Hãy đợi hoặc dừng tác vụ đó trước."
                )

            worker = Downloader(self.log, parallel)

            self.state = {
                "status": "running",
                "logs": [],
                "message": "",
                "count": 0,
                "errors": 0,
                "username": username,
            }

            self.archive = None
            self.worker = worker

            try:
                threading.Thread(
                    target=self._run,
                    args=(worker, url),
                    daemon=True,
                ).start()
            except Exception:
                self.worker = None
                self.state.update(
                    status="error",
                    message="Không thể khởi động tác vụ tải.",
                )
                raise

    def _run(self, worker, url):
        try:
            result = worker.run(url, self.output_dir)

            with self.lock:
                self.archive = result.archive

                self.state.update(
                    status="done",
                    count=result.count,
                    errors=result.errors,
                )

                self.worker = None

        except Cancelled:
            with self.lock:
                self.state.update(
                    status="cancelled",
                    message=(
                        "Tác vụ đã dừng. "
                        "Dữ liệu tạm đã được dọn dẹp."
                    ),
                )

                self.worker = None

        except Exception as exc:
            LOGGER.exception("Download job failed")

            with self.lock:
                self.state.update(
                    status="error",
                    message=str(exc),
                )

                self.worker = None

    def cancel(self):
        with self.lock:
            worker = self.worker

            if (
                self.state["status"] != "running"
                or worker is None
            ):
                raise ValueError(
                    "Hiện không có tác vụ đang chạy."
                )

            self.state["status"] = "cancelling"

        worker.cancel()

    def get_archive(self):
        with self.lock:
            if self.state["status"] == "done":
                return self.archive

            return None


# Chỉ dùng chung trong một tiến trình.
# Không dùng chung giữa các instance khác nhau trên Vercel.
_runtime_manager = None
_runtime_manager_lock = threading.Lock()


def get_runtime_manager():
    global _runtime_manager

    with _runtime_manager_lock:
        if _runtime_manager is None:
            folder = Path(
                tempfile.mkdtemp(prefix="tiktok_web_zip_")
            )

            _runtime_manager = JobManager(folder)

        return _runtime_manager


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, manager):
        super().__init__(address, Handler)

        self.manager = manager

        # Chạy local có thể dùng token ngẫu nhiên.
        # Trên Vercel cần cấu hình APP_TOKEN cố định.
        self.token = APP_TOKEN or secrets.token_urlsafe(32)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _token(self):
        token = getattr(self.server, "token", None) or APP_TOKEN

        if not token:
            raise ConfigurationError(
                "Chưa cấu hình APP_TOKEN. "
                "Hãy thêm biến môi trường APP_TOKEN "
                "rồi triển khai lại."
            )

        return token

    def _manager(self):
        manager = getattr(self.server, "manager", None)

        if manager is not None:
            return manager

        return get_runtime_manager()

    def _headers(self, status, content_type, length=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")

        if length is not None:
            self.send_header("Content-Length", str(length))

        self.end_headers()

    def _json(self, status, data):
        body = json.dumps(
            data,
            ensure_ascii=False,
        ).encode("utf-8")

        self._headers(
            status,
            "application/json; charset=utf-8",
            len(body),
        )

        self.wfile.write(body)

    def do_GET(self):
        try:
            self._get()

        except ConfigurationError as exc:
            self._json(
                503,
                {"error": str(exc)},
            )

        except (BrokenPipeError, ConnectionResetError):
            pass

    def _get(self):
        path = urlsplit(self.path).path

        if path in ASSETS:
            name, content_type = ASSETS[path]

            try:
                data = (ROOT / "web" / name).read_bytes()

            except FileNotFoundError:
                self._json(
                    404,
                    {
                        "error": (
                            f"Không tìm thấy file web/{name} "
                            "trong bản triển khai."
                        )
                    },
                )
                return

            if path == "/":
                token = html.escape(
                    self._token(),
                    quote=True,
                ).encode("utf-8")

                data = data.replace(
                    b"__APP_TOKEN__",
                    token,
                )

            self._headers(
                200,
                content_type,
                len(data),
            )

            self.wfile.write(data)

        elif path == "/api/status":
            self._json(
                200,
                self._manager().snapshot(),
            )

        elif path == "/api/download":
            archive = self._manager().get_archive()

            if not archive:
                self._json(
                    404,
                    {"error": "Chưa có file ZIP để tải."},
                )
                return

            try:
                source = archive.open("rb")

            except FileNotFoundError:
                self._json(
                    404,
                    {
                        "error": (
                            "File ZIP không còn tồn tại. "
                            "Hãy tải lại video."
                        )
                    },
                )
                return

            with source:
                self.send_response(200)

                self.send_header(
                    "Content-Type",
                    "application/zip",
                )

                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{archive.name}"',
                )

                self.send_header(
                    "Content-Length",
                    str(os.fstat(source.fileno()).st_size),
                )

                self.send_header(
                    "Cache-Control",
                    "no-store",
                )

                self.end_headers()

                while chunk := source.read(1024 * 1024):
                    self.wfile.write(chunk)

        else:
            self._json(
                404,
                {"error": "Không tìm thấy trang."},
            )

    def do_POST(self):
        try:
            expected_token = self._token().encode("utf-8")

            supplied_token = self.headers.get(
                "X-App-Token",
                "",
            ).encode("utf-8")

            if not secrets.compare_digest(
                supplied_token,
                expected_token,
            ):
                self._json(
                    403,
                    {
                        "error": (
                            "Yêu cầu không hợp lệ. "
                            "Hãy tải lại trang."
                        )
                    },
                )
                return

            path = urlsplit(self.path).path

            if path not in ("/api/start", "/api/cancel"):
                self._json(
                    404,
                    {"error": "Không tìm thấy yêu cầu."},
                )
                return

            length = int(
                self.headers.get("Content-Length", "0")
            )

            if length < 0 or length > 8192:
                raise ValueError(
                    "Dữ liệu gửi lên không hợp lệ."
                )

            payload = json.loads(
                self.rfile.read(length) or b"{}"
            )

            if not isinstance(payload, dict):
                raise ValueError(
                    "Dữ liệu gửi lên không hợp lệ."
                )

            manager = self._manager()

            if path == "/api/start":
                url = payload.get("url", "")

                if not isinstance(url, str):
                    raise ValueError(
                        "Liên kết không hợp lệ."
                    )

                manager.start(
                    url,
                    payload.get("parallel", 3),
                )

            else:
                manager.cancel()

            self._json(
                200,
                {"ok": True},
            )

        except ConfigurationError as exc:
            self._json(
                503,
                {"error": str(exc)},
            )

        except (ValueError, UnicodeDecodeError) as exc:
            self._json(
                400,
                {
                    "error": (
                        str(exc) or "Dữ liệu không hợp lệ."
                    )
                },
            )

        except (BrokenPipeError, ConnectionResetError):
            pass

        except Exception:
            LOGGER.exception("POST request failed")

            self._json(
                500,
                {
                    "error": (
                        "Máy chủ gặp lỗi khi xử lý yêu cầu."
                    )
                },
            )


# Điểm vào cho Python Function dùng BaseHTTPRequestHandler.
handler = Handler


def main():
    with tempfile.TemporaryDirectory(
        prefix="tiktok_web_zip_"
    ) as folder:
        manager = JobManager(Path(folder))

        with AppServer(
            ("127.0.0.1", 0),
            manager,
        ) as server:
            url = (
                f"http://127.0.0.1:"
                f"{server.server_port}/"
            )

            print(
                f"Ứng dụng đang chạy tại {url}",
                flush=True,
            )

            print(
                "Giữ cửa sổ này mở khi sử dụng. "
                "Nhấn Ctrl+C để thoát.",
                flush=True,
            )

            webbrowser.open(url)

            try:
                server.serve_forever()

            except KeyboardInterrupt:
                print(
                    "\nĐang đóng ứng dụng…",
                    flush=True,
                )

            finally:
                with manager.lock:
                    worker = manager.worker

                if worker:
                    worker.cancel()

                    while manager.snapshot()["status"] in (
                        "running",
                        "cancelling",
                    ):
                        threading.Event().wait(0.1)


if __name__ == "__main__":
    main()