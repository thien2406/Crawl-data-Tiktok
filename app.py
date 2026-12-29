"""Local browser interface for downloading TikTok profiles."""
from __future__ import annotations

import importlib.util
import json
import secrets
import tempfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from tiktok_zipper.core import Cancelled, Downloader, normalize_profile_url

ROOT = Path(__file__).resolve().parent
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/style.css': ('style.css', 'text/css; charset=utf-8'),
    '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
}


class JobManager:
    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.lock = threading.Lock()
        self.worker = None
        self.state = {'status': 'idle', 'logs': [], 'message': '', 'count': 0, 'errors': 0}
        self.archive = None

    def snapshot(self):
        with self.lock:
            return {**self.state, 'logs': list(self.state['logs'])}

    def log(self, line):
        with self.lock:
            self.state['logs'].append(line)
            self.state['logs'] = self.state['logs'][-300:]

    def start(self, raw_url, parallel=3):
        url, username = normalize_profile_url(raw_url)
        if type(parallel) is not int or not 1 <= parallel <= 4:
            raise ValueError('Số video tải đồng thời phải từ 1 đến 4.')
        if importlib.util.find_spec('yt_dlp') is None:
            raise ValueError('Chưa cài yt-dlp. Hãy làm theo hướng dẫn cài đặt trong README.md.')
        with self.lock:
            if self.state['status'] in ('running', 'cancelling'):
                raise ValueError('Một tác vụ đang chạy. Hãy đợi hoặc dừng tác vụ đó trước.')
            self.state = {'status': 'running', 'logs': [], 'message': '', 'count': 0,
                          'errors': 0, 'username': username}
            self.archive = None
            worker = Downloader(self.log, parallel)
            self.worker = worker
        threading.Thread(target=self._run, args=(worker, url), daemon=True).start()

    def _run(self, worker, url):
        try:
            result = worker.run(url, self.output_dir)
            with self.lock:
                self.archive = result.archive
                self.state.update(status='done', count=result.count, errors=result.errors)
                self.worker = None
        except Cancelled:
            with self.lock:
                self.state.update(status='cancelled', message='Tác vụ đã dừng. Dữ liệu tạm đã được dọn dẹp.')
                self.worker = None
        except Exception as exc:
            with self.lock:
                self.state.update(status='error', message=str(exc))
                self.worker = None

    def cancel(self):
        with self.lock:
            worker = self.worker
            if self.state['status'] != 'running' or worker is None:
                raise ValueError('Hiện không có tác vụ đang chạy.')
            self.state['status'] = 'cancelling'
        worker.cancel()

    def get_archive(self):
        with self.lock:
            return self.archive if self.state['status'] == 'done' else None


class AppServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, manager):
        super().__init__(address, Handler)
        self.manager = manager
        self.token = secrets.token_urlsafe(32)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _headers(self, status, content_type, length=None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if length is not None:
            self.send_header('Content-Length', str(length))
        self.end_headers()

    def _json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self._headers(status, 'application/json; charset=utf-8', len(body))
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, content_type = ASSETS[path]
            data = (ROOT / 'web' / name).read_bytes()
            if path == '/':
                data = data.replace(b'__APP_TOKEN__', self.server.token.encode())
            self._headers(200, content_type, len(data))
            self.wfile.write(data)
        elif path == '/api/status':
            self._json(200, self.server.manager.snapshot())
        elif path == '/api/download':
            archive = self.server.manager.get_archive()
            if not archive or not archive.is_file():
                self._json(404, {'error': 'Chưa có file ZIP để tải.'})
                return
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Disposition', f'attachment; filename="{archive.name}"')
            self.send_header('Content-Length', str(archive.stat().st_size))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                with archive.open('rb') as source:
                    while chunk := source.read(1024 * 1024):
                        self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
        else:
            self._json(404, {'error': 'Không tìm thấy trang.'})

    def do_POST(self):
        if not secrets.compare_digest(self.headers.get('X-App-Token', ''), self.server.token):
            self._json(403, {'error': 'Yêu cầu không hợp lệ. Hãy tải lại trang.'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 0 or length > 8192:
                raise ValueError('Dữ liệu gửi lên không hợp lệ.')
            payload = json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(payload, dict):
                raise ValueError('Dữ liệu gửi lên không hợp lệ.')
            if self.path == '/api/start':
                url = payload.get('url', '')
                if not isinstance(url, str):
                    raise ValueError('Liên kết không hợp lệ.')
                self.server.manager.start(url, payload.get('parallel', 3))
            elif self.path == '/api/cancel':
                self.server.manager.cancel()
            else:
                self._json(404, {'error': 'Không tìm thấy yêu cầu.'})
                return
            self._json(200, {'ok': True})
        except (ValueError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._json(400, {'error': str(exc) or 'Dữ liệu không hợp lệ.'})


def main():
    with tempfile.TemporaryDirectory(prefix='tiktok_web_zip_') as folder:
        manager = JobManager(Path(folder))
        with AppServer(('127.0.0.1', 0), manager) as server:
            url = f'http://127.0.0.1:{server.server_port}/'
            print(f'Ứng dụng đang chạy tại {url}', flush=True)
            print('Giữ cửa sổ này mở khi sử dụng. Nhấn Ctrl+C để thoát.', flush=True)
            webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print('\nĐang đóng ứng dụng…', flush=True)
            finally:
                with manager.lock:
                    worker = manager.worker
                if worker:
                    worker.cancel()
                    # Allow the downloader to clean up before removing its output directory.
                    while manager.snapshot()['status'] in ('running', 'cancelling'):
                        threading.Event().wait(0.1)


if __name__ == '__main__':
    main()
