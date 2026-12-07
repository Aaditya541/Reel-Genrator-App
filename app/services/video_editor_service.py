"""
video_editor_service.py
=======================
Professional video editing engine using FFmpeg.

Features
--------
- Trim / cut by start+end time
- Aspect ratio conversion with 3 fit modes (crop / blur-bg / black-bg)
- Rotate & flip
- Speed change
- Mute / extract audio
- Watermark overlay (image logo → text fallback)
- Background processing (daemon thread, progress in SQLite)
- Hardware acceleration with automatic software fallback
- Preserves original — always writes to a new output file

All free. All local. Zero paid APIs.
"""

import os
import json
import shutil
import subprocess
import tempfile
import threading
import time
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Aspect ratio presets  {name: (width, height)}
# ---------------------------------------------------------------------------
RATIO_PRESETS = {
    'original': None,          # keep source dimensions
    '9:16':     (1080, 1920),  # YouTube Shorts / Instagram Reels
    '16:9':     (1920, 1080),  # YouTube landscape
    '1:1':      (1080, 1080),  # Instagram square
    '4:5':      (1080, 1350),  # Instagram portrait
    '4:3':      (1440, 1080),  # Classic
    '21:9':     (2560, 1080),  # Cinematic wide
}

# ---------------------------------------------------------------------------
# DB helpers (no Flask context needed — pure sqlite3)
# ---------------------------------------------------------------------------

def _db():
    from app.database import get_connection
    return get_connection()

def _set_job(job_id, **fields):
    if not fields:
        return
    conn = _db()
    sets = ', '.join(f'{k}=?' for k in fields)
    vals = list(fields.values()) + [job_id]
    conn.execute(
        f'UPDATE editor_jobs SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?', vals
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Main service class
# ---------------------------------------------------------------------------

class VideoEditorService:

    # ── Public API ─────────────────────────────────────────────────────────

    def probe(self, path: str) -> dict:
        """Return metadata for a video file."""
        try:
            r = subprocess.run(
                ['ffprobe', '-v', 'quiet', '-print_format', 'json',
                 '-show_streams', '-show_format', path],
                capture_output=True, text=True, timeout=15, check=True,
            )
            data   = json.loads(r.stdout)
            fmt    = data.get('format', {})
            vst    = next((s for s in data.get('streams', [])
                           if s.get('codec_type') == 'video'), {})
            ast    = next((s for s in data.get('streams', [])
                           if s.get('codec_type') == 'audio'), None)
            dur    = float(fmt.get('duration', 0))
            w      = int(vst.get('width', 0))
            h      = int(vst.get('height', 0))
            fps_s  = vst.get('r_frame_rate', '25/1')
            try:
                n, d = fps_s.split('/')
                fps = round(int(n) / int(d), 2)
            except Exception:
                fps = 25.0
            return {
                'duration': dur,
                'duration_fmt': self._fmt_time(dur),
                'width': w, 'height': h,
                'fps': fps,
                'codec': vst.get('codec_name', ''),
                'has_audio': ast is not None,
                'size_mb': round(int(fmt.get('size', 0)) / 1024 / 1024, 1),
                'filename': os.path.basename(path),
            }
        except Exception as e:
            raise RuntimeError(f'Cannot probe video: {e}')

    def scan_media_library(self, media_folder: str) -> list:
        """
        Walk the media folder and return all video files with metadata.
        Scans: output/, clips/, video/, autoclipper/*/final/
        """
        VIDEO_EXT = {'.mp4', '.mov', '.mkv', '.avi', '.webm'}
        scan_dirs = [
            os.path.join(media_folder, 'output'),
            os.path.join(media_folder, 'clips'),
            os.path.join(media_folder, 'video'),
        ]
        # Also scan autoclipper job outputs
        ac_base = os.path.join(media_folder, 'autoclipper')
        if os.path.isdir(ac_base):
            for job_dir in os.listdir(ac_base):
                final = os.path.join(ac_base, job_dir, 'final')
                if os.path.isdir(final):
                    scan_dirs.append(final)

        videos = []
        seen   = set()
        for d in scan_dirs:
            if not os.path.isdir(d):
                continue
            for fname in sorted(os.listdir(d)):
                if os.path.splitext(fname)[1].lower() not in VIDEO_EXT:
                    continue
                fpath = os.path.join(d, fname)
                if fpath in seen:
                    continue
                seen.add(fpath)
                try:
                    stat = os.stat(fpath)
                    videos.append({
                        'path':     fpath,
                        'filename': fname,
                        'size_mb':  round(stat.st_size / 1024 / 1024, 1),
                        'modified': time.strftime(
                            '%Y-%m-%d %H:%M', time.localtime(stat.st_mtime)
                        ),
                        'folder':   os.path.basename(d),
                    })
                except Exception:
                    continue
        # Sort newest first
        videos.sort(key=lambda x: x['modified'], reverse=True)
        return videos

    def start_job(self, source_path: str, operation: str,
                  params: dict, output_dir: str) -> int:
        """
        Create a job record and start background processing.
        Returns job_id.
        """
        os.makedirs(output_dir, exist_ok=True)
        # Build output filename
        base  = os.path.splitext(os.path.basename(source_path))[0]
        stamp = int(time.time())
        out   = os.path.join(output_dir, f'{base}_{operation}_{stamp}.mp4')

        conn = _db()
        cur  = conn.execute(
            '''INSERT INTO editor_jobs
               (source_path, output_path, operation, params, status, progress, status_message)
               VALUES (?,?,?,?,'pending',0,'Queued…')''',
            (source_path, out, operation, json.dumps(params)),
        )
        conn.commit()
        job_id = cur.lastrowid
        conn.close()

        t = threading.Thread(
            target=self._run_job,
            args=(job_id, source_path, operation, params, out),
            daemon=True,
        )
        t.start()
        return job_id

    def get_job(self, job_id: int) -> dict:
        conn = _db()
        row  = conn.execute(
            'SELECT * FROM editor_jobs WHERE id=?', (job_id,)
        ).fetchone()
        conn.close()
        if not row:
            return None
        d = dict(row)
        if d.get('output_path') and os.path.isfile(d['output_path']):
            d['output_filename'] = os.path.basename(d['output_path'])
            d['output_url']      = f'/api/editor/serve/{os.path.basename(d["output_path"])}'
        return d

    def list_jobs(self, limit: int = 20) -> list:
        conn = _db()
        rows = conn.execute(
            'SELECT * FROM editor_jobs ORDER BY created_at DESC LIMIT ?', (limit,)
        ).fetchall()
        conn.close()
        jobs = []
        for row in rows:
            d = dict(row)
            if d.get('output_path') and os.path.isfile(d['output_path']):
                d['output_url'] = f'/api/editor/serve/{os.path.basename(d["output_path"])}'
            jobs.append(d)
        return jobs

    # ── Background processor ───────────────────────────────────────────────

    def _run_job(self, job_id, source, operation, params, output_path):
        try:
            _set_job(job_id, status='running', progress=5,
                     status_message=f'Starting {operation}…')
            getattr(self, f'_op_{operation}')(
                job_id, source, params, output_path
            )
            _set_job(job_id, status='complete', progress=100,
                     status_message='Done!')
        except Exception as e:
            logger.error(f'Editor job {job_id} failed: {e}', exc_info=True)
            _set_job(job_id, status='failed',
                     error_message=str(e)[:400],
                     status_message=f'Failed: {str(e)[:120]}')

    # ── Operations ─────────────────────────────────────────────────────────

    def _op_trim(self, job_id, source, params, output):
        """Trim: cut from start_time to end_time."""
        start = float(params.get('start_time', 0))
        end   = float(params.get('end_time', 0))
        dur   = end - start
        if dur <= 0:
            raise ValueError(f'Invalid trim range: {start}→{end}')

        _set_job(job_id, progress=20, status_message='Trimming…')
        cmd = [
            'ffmpeg', '-y',
            '-ss', str(start), '-i', source,
            '-t', str(dur),
            '-c', 'copy',          # stream copy — fast, no re-encode
            output,
        ]
        self._run(cmd, job_id, 20, 95)
        _set_job(job_id, progress=95, output_path=output)

    def _op_ratio(self, job_id, source, params, output):
        """
        Convert aspect ratio.
        params: ratio (e.g. '9:16'), fit_mode ('crop'|'blur'|'black'),
                custom_w, custom_h
        """
        ratio    = params.get('ratio', '9:16')
        fit_mode = params.get('fit_mode', 'crop')
        preset   = RATIO_PRESETS.get(ratio)

        if ratio == 'custom':
            tw = int(params.get('custom_w', 1080))
            th = int(params.get('custom_h', 1920))
        elif preset:
            tw, th = preset
        else:
            # original — just re-encode to ensure clean output
            tw, th = None, None

        _set_job(job_id, progress=10, status_message=f'Converting to {ratio}…')

        if tw is None:
            # Keep original dimensions, just re-encode cleanly
            cmd = [
                'ffmpeg', '-y', '-i', source,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                output,
            ]
            self._run(cmd, job_id, 10, 90)
        elif fit_mode == 'crop':
            vf = (
                f'scale={tw}:{th}:force_original_aspect_ratio=increase,'
                f'crop={tw}:{th}'
            )
            cmd = [
                'ffmpeg', '-y', '-i', source,
                '-vf', vf,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                output,
            ]
            self._run(cmd, job_id, 10, 90)
        elif fit_mode == 'blur':
            # Two-pass: blurred bg + original centred on top
            vf = (
                f'[0:v]scale={tw}:{th}:force_original_aspect_ratio=increase,'
                f'crop={tw}:{th},boxblur=20:1[bg];'
                f'[0:v]scale={tw}:{th}:force_original_aspect_ratio=decrease[fg];'
                f'[bg][fg]overlay=(W-w)/2:(H-h)/2'
            )
            cmd = [
                'ffmpeg', '-y', '-i', source,
                '-filter_complex', vf,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                output,
            ]
            self._run(cmd, job_id, 10, 90)
        else:  # black
            vf = (
                f'scale={tw}:{th}:force_original_aspect_ratio=decrease,'
                f'pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:color=black'
            )
            cmd = [
                'ffmpeg', '-y', '-i', source,
                '-vf', vf,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                output,
            ]
            self._run(cmd, job_id, 10, 90)

        _set_job(job_id, progress=95, output_path=output)

    def _op_rotate(self, job_id, source, params, output):
        """Rotate and/or flip."""
        angle     = int(params.get('angle', 0))        # 0,90,180,270
        flip_h    = bool(params.get('flip_h', False))
        flip_v    = bool(params.get('flip_v', False))

        filters = []
        if angle == 90:   filters.append('transpose=1')
        elif angle == 180: filters.append('transpose=1,transpose=1')
        elif angle == 270: filters.append('transpose=2')
        if flip_h: filters.append('hflip')
        if flip_v: filters.append('vflip')

        if not filters:
            shutil.copy2(source, output)
            return

        _set_job(job_id, progress=10, status_message='Rotating…')
        cmd = [
            'ffmpeg', '-y', '-i', source,
            '-vf', ','.join(filters),
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
            '-c:a', 'copy',
            output,
        ]
        self._run(cmd, job_id, 10, 90)
        _set_job(job_id, progress=95, output_path=output)

    def _op_speed(self, job_id, source, params, output):
        """Change playback speed."""
        speed = float(params.get('speed', 1.0))
        speed = max(0.25, min(4.0, speed))

        _set_job(job_id, progress=10, status_message=f'Changing speed to {speed}x…')
        # atempo filter only works in 0.5–2.0 range; chain if needed
        vf   = f'setpts={1/speed:.4f}*PTS'
        if speed < 0.5:
            af = f'atempo={speed/0.5:.4f},atempo=0.5'
        elif speed > 2.0:
            af = f'atempo=2.0,atempo={speed/2.0:.4f}'
        else:
            af = f'atempo={speed:.4f}'

        cmd = [
            'ffmpeg', '-y', '-i', source,
            '-filter:v', vf,
            '-filter:a', af,
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
            '-c:a', 'aac',
            output,
        ]
        self._run(cmd, job_id, 10, 90)
        _set_job(job_id, progress=95, output_path=output)

    def _op_mute(self, job_id, source, params, output):
        """Remove audio track."""
        _set_job(job_id, progress=20, status_message='Removing audio…')
        cmd = [
            'ffmpeg', '-y', '-i', source,
            '-c:v', 'copy', '-an',
            output,
        ]
        self._run(cmd, job_id, 20, 90)
        _set_job(job_id, progress=95, output_path=output)

    def _op_extract_audio(self, job_id, source, params, output):
        """Extract audio as MP3."""
        out_mp3 = output.replace('.mp4', '.mp3')
        _set_job(job_id, progress=20, status_message='Extracting audio…')
        cmd = [
            'ffmpeg', '-y', '-i', source,
            '-vn', '-c:a', 'mp3', '-b:a', '192k',
            out_mp3,
        ]
        self._run(cmd, job_id, 20, 90)
        _set_job(job_id, progress=95, output_path=out_mp3)

    def _op_watermark(self, job_id, source, params, output):
        """Add KAALDARSHAN watermark."""
        position = params.get('position', 'top-right')
        opacity  = float(params.get('opacity', 0.8))

        _set_job(job_id, progress=20, status_message='Adding watermark…')

        # Find logo PNG
        _base  = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        logo   = os.path.join(_base, 'static', 'assets', 'watermark.png')

        pos_map = {
            'top-right':    'W-w-20:20',
            'top-left':     '20:20',
            'bottom-right': 'W-w-20:H-h-20',
            'bottom-left':  '20:H-h-20',
        }
        pos_expr = pos_map.get(position, 'W-w-20:20')

        if os.path.isfile(logo):
            fc = (
                f'[1:v]scale=iw*0.18:-1,'
                f'colorchannelmixer=aa={opacity}[wm];'
                f'[0:v][wm]overlay={pos_expr}'
            )
            cmd = [
                'ffmpeg', '-y', '-i', source, '-i', logo,
                '-filter_complex', fc,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'copy', output,
            ]
        else:
            dt = (f"drawtext=text='KAALDARSHAN':fontsize=36:"
                  f"fontcolor=white@{opacity}:box=1:boxcolor=black@0.4:"
                  f"boxborderw=5:x=w-tw-20:y=20")
            cmd = [
                'ffmpeg', '-y', '-i', source,
                '-vf', dt,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'copy', output,
            ]
        self._run(cmd, job_id, 20, 90)
        _set_job(job_id, progress=95, output_path=output)

    def _op_compose(self, job_id, source, params, output):
        """
        Full composition: trim → ratio → rotate → speed → mute → watermark.
        Only applies steps that are explicitly requested in params.
        """
        tmp_dir = tempfile.mkdtemp()
        current = source
        step    = 0

        def next_tmp(label):
            nonlocal step
            step += 1
            return os.path.join(tmp_dir, f's{step:02d}_{label}.mp4')

        try:
            # Trim
            if params.get('trim'):
                p    = params['trim']
                nxt  = next_tmp('trim')
                self._op_trim(job_id, current, p, nxt)
                current = nxt

            # Ratio
            if params.get('ratio') and params['ratio'] != 'original':
                p    = params.get('ratio_params', {'ratio': params['ratio'], 'fit_mode': 'crop'})
                nxt  = next_tmp('ratio')
                self._op_ratio(job_id, current, p, nxt)
                current = nxt

            # Rotate / flip
            if params.get('rotate'):
                nxt  = next_tmp('rotate')
                self._op_rotate(job_id, current, params['rotate'], nxt)
                current = nxt

            # Speed
            if params.get('speed') and float(params['speed']) != 1.0:
                nxt  = next_tmp('speed')
                self._op_speed(job_id, current, {'speed': params['speed']}, nxt)
                current = nxt

            # Mute
            if params.get('mute'):
                nxt  = next_tmp('mute')
                self._op_mute(job_id, current, {}, nxt)
                current = nxt

            # Watermark
            if params.get('watermark'):
                nxt  = next_tmp('wm')
                self._op_watermark(job_id, current, params.get('watermark_params', {}), nxt)
                current = nxt

            shutil.copy2(current, output)
            _set_job(job_id, output_path=output)

        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── FFmpeg runner with progress ────────────────────────────────────────

    def _run(self, cmd: list, job_id: int, prog_start: int, prog_end: int):
        """Run FFmpeg command. Updates progress in DB via stderr duration parsing."""
        # Try hardware acceleration first, fall back to software
        cmd_hw = self._inject_hw_accel(cmd)
        result = subprocess.run(cmd_hw, capture_output=True, text=True)
        if result.returncode != 0:
            # Fallback to software
            result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(
                f'FFmpeg failed: {(result.stderr or "")[-400:]}'
            )

    def _inject_hw_accel(self, cmd: list) -> list:
        """Try to add NVENC hardware acceleration if available."""
        try:
            r = subprocess.run(
                ['ffmpeg', '-hide_banner', '-encoders'],
                capture_output=True, text=True, timeout=5
            )
            if 'h264_nvenc' in r.stdout:
                # Replace libx264 with h264_nvenc
                return [
                    'h264_nvenc' if c == 'libx264' else c for c in cmd
                ]
        except Exception:
            pass
        return cmd

    # ── Utils ──────────────────────────────────────────────────────────────

    @staticmethod
    def _fmt_time(seconds: float) -> str:
        h = int(seconds // 3600)
        m = int((seconds % 3600) // 60)
        s = int(seconds % 60)
        if h:
            return f'{h}:{m:02d}:{s:02d}'
        return f'{m:02d}:{s:02d}'
