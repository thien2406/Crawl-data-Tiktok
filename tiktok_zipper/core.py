"""Download a public TikTok profile and package completed videos."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import threading
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

Log = Callable[[str], None]
PROFILE = re.compile(r"^/@([A-Za-z0-9._]{2,24})/?$")
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.webm', '.mov', '.m4v', '.avi', '.flv', '.ts'}
VIDEO = re.compile(r"^https?://(?:www\.|m\.)?tiktok\.com/@[A-Za-z0-9._]{2,24}/video/(\d+)/?(?:\?.*)?$")


class Cancelled(Exception):
    pass


def normalize_profile_url(value: str) -> tuple[str, str]:
    value = value.strip()
    if not re.match(r"^https?://", value, re.I):
        value = "https://" + value
    try:
        url = urlsplit(value)
        host = (url.hostname or "").lower()
        port = url.port
    except ValueError as exc:
        raise ValueError("Liên kết không hợp lệ.") from exc
    if (url.scheme.lower() not in ("https", "http") or host not in ("tiktok.com", "www.tiktok.com", "m.tiktok.com")
            or url.username is not None or url.password is not None or port is not None):
        raise ValueError("Hãy nhập liên kết trang cá nhân tiktok.com/@tennguoidung.")
    match = PROFILE.fullmatch(url.path)
    if not match:
        raise ValueError("Cần liên kết trang cá nhân dạng https://www.tiktok.com/@tennguoidung, không phải liên kết video.")
    username = match.group(1)
    return f"https://www.tiktok.com/@{username}", username


@dataclass(frozen=True)
class DownloadResult:
    archive: Path
    count: int
    errors: int


class Downloader:
    def __init__(self, log: Log, parallel: int = 3):
        if type(parallel) is not int or not 1 <= parallel <= 4:
            raise ValueError("Số video tải đồng thời phải từ 1 đến 4.")
        self.log = log
        self.parallel = parallel
        self.cancelled = threading.Event()
        self._lock = threading.Lock()
        self._processes: set[subprocess.Popen] = set()

    def cancel(self) -> None:
        self.cancelled.set()
        with self._lock:
            for process in self._processes:
                if process.poll() is None:
                    try:
                        process.terminate()
                    except ProcessLookupError:
                        pass

    def _check_cancel(self) -> None:
        if self.cancelled.is_set():
            raise Cancelled()

    def _execute(self, args: list[str], on_line: Log) -> int:
        self._check_cancel()
        with self._lock:
            self._check_cancel()
            process = subprocess.Popen([sys.executable, '-u', '-m', 'yt_dlp', '--ignore-config',
                                        '--no-cache-dir', '--no-colors', *args],
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                       encoding='utf-8', errors='replace', bufsize=1)
            self._processes.add(process)
        try:
            assert process.stdout is not None
            for line in process.stdout:
                if line.strip():
                    on_line(line.strip())
            code = process.wait()
        finally:
            with self._lock:
                self._processes.discard(process)
        self._check_cancel()
        return code

    def _list_videos(self, url: str) -> tuple[list[tuple[str, str]], int]:
        videos: dict[str, str] = {}
        def capture(line: str):
            if line.startswith('VIDEOLINK:'):
                link = line[len('VIDEOLINK:'):].strip()
                match = VIDEO.fullmatch(link)
                if match:
                    videos.setdefault(match.group(1), link)
                else:
                    self.log('Bỏ qua liên kết video không hợp lệ trong danh sách.')
            else:
                self.log(line)
        code = self._execute(['--flat-playlist', '--ignore-errors', '--print',
                              'VIDEOLINK:%(url)s', '--', url], capture)
        if not videos:
            raise RuntimeError('Không lấy được danh sách video. Tài khoản có thể riêng tư hoặc TikTok đang giới hạn truy cập. Xem nhật ký.')
        if code:
            self.log('Không thể lấy trọn danh sách; sẽ tải những video đã tìm thấy.')
        return list(videos.items()), int(code != 0)

    def _download_video(self, video_id: str, url: str, folder: Path) -> Path | None:
        self._check_cancel()
        file_list = folder / f'completed_{video_id}.txt'
        def capture(line: str):
            # Suppress noisy per-video normal output; preserve diagnostics.
            if 'ERROR:' in line or 'WARNING:' in line:
                self.log(f'[{video_id}] {line}')
        code = self._execute(['--no-playlist', '--no-progress', '--format', 'bestvideo*+bestaudio/best[vcodec!=none]/bestvideo',
                              '--format-sort', 'res,fps,br', '--print-to-file',
                              'after_move:%(filepath)s', str(file_list), '-o',
                              str(folder / '%(id)s.%(ext)s'), '--', url], capture)
        if code != 0 or not file_list.exists():
            return None
        for line in file_list.read_text(encoding='utf-8', errors='replace').splitlines():
            path = Path(line)
            if path.is_file() and path.resolve().parent == folder.resolve():
                if path.suffix.lower() in VIDEO_EXTENSIONS:
                    return path
                self.log(f'[{video_id}] Bỏ qua tệp không phải định dạng video: {path.name}')
        return None

    def run(self, profile_url: str, output_dir: Path) -> DownloadResult:
        url, username = normalize_profile_url(profile_url)
        output_dir = Path(output_dir).expanduser()
        if not output_dir.is_dir():
            raise ValueError("Thư mục lưu ZIP không tồn tại.")
        self._check_cancel()
        archive = output_dir / f"tiktok_{username}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.zip"
        zip_temp: Path | None = None
        try:
            with tempfile.TemporaryDirectory(prefix="tiktok_zip_") as temp:
                folder = Path(temp)
                self.log(f'Đang tìm danh sách video của @{username}…')
                videos, errors = self._list_videos(url)
                self.log(f'Tìm thấy {len(videos)} video. Đang tải tối đa {self.parallel} video cùng lúc…')
                files = []
                with ThreadPoolExecutor(max_workers=self.parallel) as executor:
                    futures = {executor.submit(self._download_video, video_id, link, folder): video_id
                               for video_id, link in videos}
                    for index, future in enumerate(as_completed(futures), 1):
                        self._check_cancel()
                        video_id = futures[future]
                        try:
                            path = future.result()
                        except Cancelled:
                            raise
                        except Exception as exc:
                            path = None
                            self.log(f'[{video_id}] Lỗi: {exc}')
                        if path:
                            files.append(path)
                            self.log(f'Đã tải {index}/{len(videos)}: {video_id}')
                        else:
                            errors += 1
                            self.log(f'Không tải được {index}/{len(videos)}: {video_id}')
                self._check_cancel()
                if not files:
                    raise RuntimeError('Không tải được video nào. TikTok có thể đang giới hạn truy cập; hãy xem nhật ký.')
                self.log(f'Đang đóng gói {len(files)} video vào ZIP…')
                with tempfile.NamedTemporaryFile(prefix='.tiktok_zip_', suffix='.tmp', dir=output_dir, delete=False) as tmp:
                    zip_temp = Path(tmp.name)
                with zipfile.ZipFile(zip_temp, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive_file:
                    for index, path in enumerate(files, 1):
                        self._check_cancel()
                        self.log(f'Đóng gói {index}/{len(files)}: {path.name}')
                        with path.open('rb') as source, archive_file.open(path.name, 'w', force_zip64=True) as dest:
                            while chunk := source.read(1024 * 1024):
                                self._check_cancel()
                                dest.write(chunk)
                self._check_cancel()
                os.replace(zip_temp, archive)
                zip_temp = None
                return DownloadResult(archive, len(files), errors)
        finally:
            if zip_temp is not None:
                zip_temp.unlink(missing_ok=True)
