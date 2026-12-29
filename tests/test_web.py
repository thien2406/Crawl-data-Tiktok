import http.client
import json
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from app import AppServer, JobManager
from tiktok_zipper.core import Cancelled, DownloadResult


class FakeDownloader:
    def __init__(self, log, parallel=3):
        self.log = log
        self.cancelled = threading.Event()

    def run(self, url, output_dir):
        self.log('Đang tải thử')
        if url.endswith('@slow'):
            self.cancelled.wait(3)
            raise Cancelled()
        archive = output_dir / 'test.zip'
        with zipfile.ZipFile(archive, 'w') as zip_file:
            zip_file.writestr('video.mp4', b'video')
        return DownloadResult(archive, 1, 0)

    def cancel(self):
        self.cancelled.set()


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.manager = JobManager(Path(self.temp.name))
        self.server = AppServer(('127.0.0.1', 0), self.manager)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.patch = patch('app.Downloader', FakeDownloader)
        self.patch.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.patch.stop()
        self.temp.cleanup()

    def request(self, method, path, data=None, token=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-App-Token'] = self.server.token
        connection.request(method, path, json.dumps(data).encode() if data is not None else None, headers)
        response = connection.getresponse()
        result = response.status, response.read(), response.getheaders()
        connection.close()
        return result

    def wait_for(self, status):
        for _ in range(100):
            current = self.manager.snapshot()
            if current['status'] == status:
                return current
            time.sleep(.01)
        self.fail(f'Never reached {status}: {self.manager.snapshot()}')

    def test_page_auth_and_zip_download(self):
        status, page, _ = self.request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(self.server.token.encode(), page)
        self.assertEqual(self.request('POST', '/api/start', {'url': 'https://www.tiktok.com/@test'}, token=False)[0], 403)
        self.assertEqual(self.request('POST', '/api/start', {'url': 'https://evil.test/@test'})[0], 400)
        self.assertEqual(self.request('POST', '/api/start', {'url': 'https://www.tiktok.com/@test'})[0], 200)
        self.assertEqual(self.wait_for('done')['count'], 1)
        status, archive, headers = self.request('GET', '/api/download')
        self.assertEqual(status, 200)
        self.assertTrue(archive.startswith(b'PK'))
        self.assertIn('attachment', dict(headers)['Content-Disposition'])

    def test_cancel_running_job(self):
        self.assertEqual(self.request('POST', '/api/start', {'url': 'https://www.tiktok.com/@slow'})[0], 200)
        self.assertEqual(self.request('POST', '/api/cancel', {})[0], 200)
        self.wait_for('cancelled')
        self.assertEqual(self.request('GET', '/api/download')[0], 404)


if __name__ == '__main__':
    unittest.main()
