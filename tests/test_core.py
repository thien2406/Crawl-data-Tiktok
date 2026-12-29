import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tiktok_zipper.core import Cancelled, Downloader, normalize_profile_url


class ProfileTests(unittest.TestCase):
    def test_valid_profile_is_canonicalized(self):
        self.assertEqual(normalize_profile_url('https://m.tiktok.com/@test.name/?lang=vi'),
                         ('https://www.tiktok.com/@test.name', 'test.name'))
        self.assertEqual(normalize_profile_url('tiktok.com/@test_name')[1], 'test_name')

    def test_non_profiles_are_rejected(self):
        for url in ('https://tiktok.com.evil.test/@username', 'https://tiktok.com/@name/video/123',
                    'https://vm.tiktok.com/abcd', 'https://user@tiktok.com/@name',
                    'https://tiktok.com:443/@name', 'https://tiktok.com/@../x', ''):
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalize_profile_url(url)


class DownloadTests(unittest.TestCase):
    def test_parallel_downloads_and_partial_archive(self):
        barrier = threading.Barrier(3, timeout=5)
        def fake_execute(worker, args, callback):
            if '--flat-playlist' in args:
                for number in ('1', '2', '3'):
                    callback(f'VIDEOLINK:https://www.tiktok.com/@test/video/{number}')
                return 0
            self.assertEqual(args[args.index('--format-sort') + 1], 'res,fps,br')
            self.assertEqual(args[args.index('--format') + 1], 'bestvideo*+bestaudio/best[vcodec!=none]/bestvideo')
            file_list = Path(args[args.index('--print-to-file') + 2])
            video_id = file_list.stem.removeprefix('completed_')
            barrier.wait()  # All three downloads must be active concurrently.
            if video_id == '2':
                callback('ERROR: Video not available')
                return 1
            video = file_list.parent / f'{video_id}.mp4'
            video.write_bytes(b'fake video')
            file_list.write_text(str(video) + '\n', encoding='utf-8')
            return 0
        with tempfile.TemporaryDirectory() as output, patch.object(Downloader, '_execute', fake_execute):
            result = Downloader(lambda _: None, parallel=3).run('https://www.tiktok.com/@test', Path(output))
            self.assertEqual((result.count, result.errors), (2, 1))
            with zipfile.ZipFile(result.archive) as archive:
                self.assertCountEqual(archive.namelist(), ['1.mp4', '3.mp4'])
                self.assertEqual(archive.read('1.mp4'), b'fake video')

    def test_download_starts_before_profile_listing_finishes(self):
        download_started = threading.Event()
        def fake_execute(worker, args, callback):
            if '--flat-playlist' in args:
                self.assertIn('--lazy-playlist', args)
                callback('VIDEOLINK:https://www.tiktok.com/@test/video/1')
                if not download_started.wait(3):
                    raise RuntimeError('Download did not start while listing was in progress')
                callback('VIDEOLINK:https://www.tiktok.com/@test/video/2')
                return 0
            download_started.set()
            file_list = Path(args[args.index('--print-to-file') + 2])
            video_id = file_list.stem.removeprefix('completed_')
            video = file_list.parent / f'{video_id}.mp4'
            video.write_bytes(b'video')
            file_list.write_text(str(video) + '\n', encoding='utf-8')
            return 0
        with tempfile.TemporaryDirectory() as output, patch.object(Downloader, '_execute', fake_execute):
            result = Downloader(lambda _: None).run('https://www.tiktok.com/@test', Path(output))
            self.assertEqual(result.count, 2)
            self.assertEqual(result.errors, 0)

    def test_audio_only_file_is_excluded(self):
        def fake_execute(worker, args, callback):
            if '--flat-playlist' in args:
                callback('VIDEOLINK:https://www.tiktok.com/@test/video/1')
                callback('VIDEOLINK:https://www.tiktok.com/@test/video/2')
                return 0
            file_list = Path(args[args.index('--print-to-file') + 2])
            video_id = file_list.stem.removeprefix('completed_')
            file = file_list.parent / ('1.mp3' if video_id == '1' else '2.mp4')
            file.write_bytes(b'test')
            file_list.write_text(str(file) + '\n', encoding='utf-8')
            return 0
        logs = []
        with tempfile.TemporaryDirectory() as output, patch.object(Downloader, '_execute', fake_execute):
            result = Downloader(logs.append).run('https://www.tiktok.com/@test', Path(output))
            self.assertEqual((result.count, result.errors), (1, 1))
            with zipfile.ZipFile(result.archive) as archive:
                self.assertEqual(archive.namelist(), ['2.mp4'])
            self.assertTrue(any('1.mp3' in line for line in logs))

    def test_no_videos_never_creates_zip(self):
        def empty_list(worker, args, callback):
            return 0
        with tempfile.TemporaryDirectory() as output, patch.object(Downloader, '_execute', empty_list):
            with self.assertRaises(RuntimeError):
                Downloader(lambda _: None).run('https://www.tiktok.com/@test', Path(output))
            self.assertEqual(list(Path(output).iterdir()), [])

    def test_cancellation_before_start(self):
        worker = Downloader(lambda _: None)
        worker.cancel()
        with tempfile.TemporaryDirectory() as output, self.assertRaises(Cancelled):
            worker.run('https://www.tiktok.com/@test', Path(output))

    def test_cancel_during_parallel_download_leaves_no_zip(self):
        started = threading.Barrier(4, timeout=5)
        def fake_execute(worker, args, callback):
            if '--flat-playlist' in args:
                for number in ('1', '2', '3'):
                    callback(f'VIDEOLINK:https://www.tiktok.com/@test/video/{number}')
                return 0
            started.wait()
            worker.cancelled.wait(5)
            worker._check_cancel()
            return 0
        with tempfile.TemporaryDirectory() as output, patch.object(Downloader, '_execute', fake_execute):
            worker = Downloader(lambda _: None, parallel=3)
            outcome = []
            def run():
                try:
                    worker.run('https://www.tiktok.com/@test', Path(output))
                except Exception as exc:
                    outcome.append(exc)
            thread = threading.Thread(target=run)
            thread.start()
            # The main thread and all three workers meet before cancellation.
            started.wait()
            worker.cancel()
            thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(outcome), 1)
            self.assertIsInstance(outcome[0], Cancelled)
            self.assertEqual(list(Path(output).iterdir()), [])

    def test_invalid_parallel_limit(self):
        for value in (0, 5, True, '3'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                Downloader(lambda _: None, value)


if __name__ == '__main__':
    unittest.main()
