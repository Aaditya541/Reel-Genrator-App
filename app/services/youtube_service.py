"""
youtube_service.py
==================
YouTube video download service using yt-dlp (free, open-source).

Download runs in a background thread so Flask is never blocked.
Progress is tracked in the autoclipper_jobs table (status = 'downloading').

LEGAL NOTE
----------
Only download videos you own or have permission to download.
Respect YouTube's Terms of Service and copyright laws.
"""

import os
import re
import time
import threading
import logging

logger = logging.getLogger(__name__)

# In-memory progress store: {download_id: {percent, speed, eta, status, result}}
_downloads: dict = {}
_downloads_lock  = threading.Lock()


class YouTubeService:

    def is_youtube_url(self, url: str) -> bool:
        patterns = [
            r'youtube\.com/watch',
            r'youtu\.be/',
            r'youtube\.com/shorts/',
            r'youtube\.com/live/',
            r'm\.youtube\.com/watch',
        ]
        return any(re.search(p, url, re.IGNORECASE) for p in patterns)

    # ── Info (fast — no download) ──────────────────────────────────────

    def get_video_info(self, url: str) -> dict:
        try:
            import yt_dlp
        except ImportError:
            return {'error': 'yt-dlp is not installed. Run: pip install yt-dlp'}

        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'skip_download': True,
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info     = ydl.extract_info(url, download=False)
                duration = info.get('duration', 0)
                return {
                    'title':              info.get('title', 'Unknown'),
                    'duration':           duration,
                    'duration_formatted': self._fmt(duration),
                    'uploader':           info.get('uploader', 'Unknown'),
                    'thumbnail':          info.get('thumbnail', ''),
                    'view_count':         info.get('view_count', 0),
                    'upload_date':        info.get('upload_date', ''),
                    'description':        (info.get('description') or '')[:300],
                    'webpage_url':        info.get('webpage_url', url),
                    'error':              None,
                }
        except Exception as e:
            return {'error': self._friendly(str(e))}

    # ── Async download — returns download_id immediately ──────────────

    def start_download(self, url: str, output_dir: str) -> str:
        """
        Start download in background thread.
        Returns a download_id string to poll with get_progress().
        """
        dl_id = f'yt_{int(time.time() * 1000)}'
        with _downloads_lock:
            _downloads[dl_id] = {
                'status':  'downloading',
                'percent': 0,
                'speed':   '',
                'eta':     '',
                'result':  None,
                'error':   None,
            }
        t = threading.Thread(
            target=self._download_thread,
            args=(dl_id, url, output_dir),
            daemon=True,
        )
        t.start()
        return dl_id

    def get_progress(self, dl_id: str) -> dict:
        with _downloads_lock:
            return dict(_downloads.get(dl_id, {'status': 'not_found'}))

    def cleanup(self, dl_id: str):
        with _downloads_lock:
            _downloads.pop(dl_id, None)

    # ── Background thread ──────────────────────────────────────────────

    def _download_thread(self, dl_id: str, url: str, output_dir: str):
        try:
            result = self._do_download(dl_id, url, output_dir)
            with _downloads_lock:
                _downloads[dl_id]['status'] = 'complete' if result['success'] else 'failed'
                _downloads[dl_id]['result'] = result
                if not result['success']:
                    _downloads[dl_id]['error'] = result.get('error', 'Unknown error')
        except Exception as e:
            with _downloads_lock:
                _downloads[dl_id]['status'] = 'failed'
                _downloads[dl_id]['error']  = str(e)[:300]

    def _do_download(self, dl_id: str, url: str, output_dir: str) -> dict:
        try:
            import yt_dlp
        except ImportError:
            return {'success': False, 'error': 'yt-dlp not installed.'}

        os.makedirs(output_dir, exist_ok=True)
        timestamp      = int(time.time())
        outtmpl        = os.path.join(output_dir, f'yt_{timestamp}_%(title)s.%(ext)s')
        downloaded_path = [None]

        def progress_hook(d):
            if d['status'] == 'downloading':
                pct_str = d.get('_percent_str', '0%').strip().replace('%', '')
                try:
                    pct = float(pct_str)
                except ValueError:
                    pct = 0
                with _downloads_lock:
                    _downloads[dl_id]['percent'] = pct
                    _downloads[dl_id]['speed']   = d.get('_speed_str', '')
                    _downloads[dl_id]['eta']      = d.get('_eta_str', '')
            elif d['status'] == 'finished':
                downloaded_path[0] = d.get('filename')
                with _downloads_lock:
                    _downloads[dl_id]['percent'] = 95
                    _downloads[dl_id]['speed']   = ''
                    _downloads[dl_id]['eta']      = 'Merging…'

        ydl_opts = {
            'format':              'bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/best[ext=mp4]/best',
            'outtmpl':             outtmpl,
            'merge_output_format': 'mp4',
            'progress_hooks':      [progress_hook],
            'quiet':               True,
            'no_warnings':         True,
            'restrictfilenames':   True,
            'ffmpeg_location':     self._ffmpeg_path(),
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info     = ydl.extract_info(url, download=True)
                title    = info.get('title', 'video')
                duration = info.get('duration', 0)

            # Locate output file
            final_path = downloaded_path[0]
            if not final_path or not os.path.isfile(final_path):
                mp4s = sorted(
                    [os.path.join(output_dir, f) for f in os.listdir(output_dir)
                     if f.endswith('.mp4') and f.startswith(f'yt_{timestamp}')],
                    key=os.path.getmtime, reverse=True,
                )
                final_path = mp4s[0] if mp4s else None

            if not final_path or not os.path.isfile(final_path):
                return {'success': False, 'error': 'Download finished but output file not found.'}

            return {
                'success':            True,
                'file_path':          final_path,
                'filename':           os.path.basename(final_path),
                'title':              title,
                'duration':           duration,
                'duration_formatted': self._fmt(duration),
                'file_size_mb':       round(os.path.getsize(final_path) / 1024 / 1024, 1),
                'error':              None,
            }

        except Exception as e:
            return {'success': False, 'error': self._friendly(str(e))}

    # ── Sync download (kept for backward compat) ───────────────────────

    def download(self, url: str, output_dir: str, progress_callback=None) -> dict:
        """Synchronous download — only use from non-request contexts."""
        dl_id = self.start_download(url, output_dir)
        # Poll until complete
        while True:
            prog = self.get_progress(dl_id)
            if prog['status'] in ('complete', 'failed', 'not_found'):
                break
            if progress_callback:
                try:
                    progress_callback(prog['percent'], prog['speed'], prog['eta'])
                except Exception:
                    pass
            time.sleep(1)
        result = prog.get('result') or {'success': False, 'error': prog.get('error', 'Unknown')}
        self.cleanup(dl_id)
        return result

    # ── Utils ──────────────────────────────────────────────────────────

    @staticmethod
    def _ffmpeg_path():
        import shutil
        ffmpeg = shutil.which('ffmpeg')
        return os.path.dirname(ffmpeg) if ffmpeg else None

    @staticmethod
    def _fmt(seconds):
        if not seconds:
            return '0:00'
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = int(seconds % 60)
        return f'{h}:{m:02d}:{s:02d}' if h else f'{m}:{s:02d}'

    @staticmethod
    def _friendly(err: str) -> str:
        if 'Sign in' in err or 'login' in err.lower():
            return 'This video requires login. Only public videos can be downloaded.'
        if 'Private video' in err:
            return 'This is a private video.'
        if 'copyright' in err.lower() or 'blocked' in err.lower():
            return 'This video is blocked due to copyright restrictions.'
        if 'unavailable' in err.lower():
            return 'Video is unavailable or removed.'
        if 'HTTP Error 403' in err:
            return 'Access denied (403). Try a different video.'
        if 'HTTP Error 429' in err:
            return 'Rate limited by YouTube. Please wait a few minutes and try again.'
        return f'Download failed: {err[:200]}'
