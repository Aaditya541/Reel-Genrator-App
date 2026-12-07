"""
splitscreen_service.py
======================
Renders a vertical 9:16 split-screen video from two source videos using FFmpeg.

Layouts supported
-----------------
50_50  — equal split, top 960px + bottom 960px
60_40  — top 1152px + bottom 768px
70_30  — top 1344px + bottom 576px
pip    — picture-in-picture (bottom full-frame, top small overlay top-right)

Canvas: 1080 × 1920 (YouTube Shorts / Instagram Reels)

FFmpeg filter_complex strategy
--------------------------------
1. Trim both clips to [start, start+duration] with accurate seek
2. Scale top clip   → 1080 × top_height
3. Scale bottom clip → 1080 × bot_height
4. Stack with vstack (or overlay for PiP)
5. Mix audio according to audio_source setting
6. Add KAALDARSHAN watermark (optional)
7. Output H.264 + AAC, 30fps, 1080×1920
"""

import os
import json
import shutil
import subprocess
import logging
import tempfile

logger = logging.getLogger(__name__)

CANVAS_W = 1080
CANVAS_H = 1920

LAYOUTS = {
    '50_50': (0.50, 0.50),
    '60_40': (0.60, 0.40),
    '70_30': (0.70, 0.30),
    '30_70': (0.30, 0.70),
    '40_60': (0.40, 0.60),
}


def _set_job(job_id, **fields):
    from app.database import get_connection
    conn = get_connection()
    sets = ', '.join(f'{k}=?' for k in fields)
    vals = list(fields.values()) + [job_id]
    conn.execute(
        f'UPDATE editor_jobs SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?',
        vals,
    )
    conn.commit()
    conn.close()


class SplitScreenService:

    def render(
        self,
        job_id: int,
        top_path: str,
        bottom_path: str,
        layout: str,
        top_start: float,
        bot_start: float,
        duration: float,
        top_mute: bool,
        bot_mute: bool,
        audio_src: str,   # 'top' | 'bottom' | 'both'
        bg_color: str,
        watermark: bool,
        output_dir: str,
    ):
        """Full render pipeline. Updates editor_jobs table with progress."""
        import time
        os.makedirs(output_dir, exist_ok=True)
        stamp      = int(time.time())
        output_path = os.path.join(output_dir, f'splitscreen_{stamp}.mp4')

        try:
            _set_job(job_id, status='running', progress=5,
                     status_message='Starting split-screen render…',
                     output_path=output_path)

            if layout == 'pip':
                self._render_pip(
                    job_id, top_path, bottom_path,
                    top_start, bot_start, duration,
                    top_mute, bot_mute, audio_src,
                    bg_color, watermark, output_path,
                )
            else:
                self._render_stack(
                    job_id, top_path, bottom_path,
                    layout, top_start, bot_start, duration,
                    top_mute, bot_mute, audio_src,
                    bg_color, watermark, output_path,
                )

            # Verify output
            if not os.path.isfile(output_path) or os.path.getsize(output_path) < 1000:
                raise RuntimeError('Output file missing or empty after render.')

            _set_job(job_id, status='complete', progress=100,
                     status_message='Split-screen video ready!',
                     output_path=output_path)

        except Exception as e:
            logger.error(f'SplitScreen job {job_id} failed: {e}', exc_info=True)
            _set_job(job_id, status='failed',
                     error_message=str(e)[:400],
                     status_message=f'Failed: {str(e)[:150]}')

    # ── Stacked layout ─────────────────────────────────────────────────

    def _render_stack(
        self, job_id, top_path, bottom_path, layout,
        top_start, bot_start, duration,
        top_mute, bot_mute, audio_src,
        bg_color, watermark, output_path,
    ):
        """Render top-over-bottom stacked layout."""
        fractions = LAYOUTS.get(layout, (0.5, 0.5))
        top_h = int(CANVAS_H * fractions[0])
        bot_h = CANVAS_H - top_h

        _set_job(job_id, progress=15,
                 status_message=f'Layout {layout}: top {top_h}px / bottom {bot_h}px…')

        tmp_dir = tempfile.mkdtemp(prefix='kd_ss_')
        try:
            top_trim = os.path.join(tmp_dir, 'top_trim.mp4')
            bot_trim = os.path.join(tmp_dir, 'bot_trim.mp4')

            # Trim both clips accurately
            self._trim(top_path, top_trim, top_start, duration)
            _set_job(job_id, progress=30, status_message='Top clip trimmed…')

            self._trim(bottom_path, bot_trim, bot_start, duration)
            _set_job(job_id, progress=45, status_message='Bottom clip trimmed…')

            # Build filter_complex
            # [0] = top, [1] = bottom
            top_vf  = f'scale={CANVAS_W}:{top_h}:force_original_aspect_ratio=increase,crop={CANVAS_W}:{top_h},setsar=1'
            bot_vf  = f'scale={CANVAS_W}:{bot_h}:force_original_aspect_ratio=increase,crop={CANVAS_W}:{bot_h},setsar=1'

            # Audio mixing
            audio_filter, audio_map = self._build_audio(
                top_mute, bot_mute, audio_src
            )

            fc_parts = [
                f'[0:v]{top_vf}[tv]',
                f'[1:v]{bot_vf}[bv]',
                f'[tv][bv]vstack=inputs=2[out]',
            ]
            if audio_filter:
                fc_parts.append(audio_filter)

            fc = ';'.join(fc_parts)

            cmd = [
                'ffmpeg', '-y',
                '-i', top_trim,
                '-i', bot_trim,
                '-filter_complex', fc,
                '-map', '[out]',
            ]
            if audio_map:
                cmd += ['-map', audio_map]
            else:
                cmd += ['-an']

            cmd += [
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                '-r', '30',
                '-movflags', '+faststart',
                '-shortest',
                output_path,
            ]

            _set_job(job_id, progress=60, status_message='Rendering with FFmpeg…')
            self._run(cmd)
            _set_job(job_id, progress=85, status_message='Render complete, adding watermark…')

            if watermark:
                wm_out = output_path.replace('.mp4', '_wm.mp4')
                self._add_watermark(output_path, wm_out)
                if os.path.isfile(wm_out):
                    os.replace(wm_out, output_path)

        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Picture-in-Picture layout ──────────────────────────────────────

    def _render_pip(
        self, job_id, top_path, bottom_path,
        top_start, bot_start, duration,
        top_mute, bot_mute, audio_src,
        bg_color, watermark, output_path,
    ):
        """Bottom video fills full frame; top video is small overlay top-right."""
        tmp_dir = tempfile.mkdtemp(prefix='kd_pip_')
        try:
            top_trim = os.path.join(tmp_dir, 'top_trim.mp4')
            bot_trim = os.path.join(tmp_dir, 'bot_trim.mp4')

            self._trim(top_path, top_trim, top_start, duration)
            _set_job(job_id, progress=30)
            self._trim(bottom_path, bot_trim, bot_start, duration)
            _set_job(job_id, progress=45)

            # PiP overlay: top 320×180 at top-right corner
            pip_w, pip_h = 320, 240
            pip_x = CANVAS_W - pip_w - 20
            pip_y = 20

            fc = (
                f'[1:v]scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,'
                f'crop={CANVAS_W}:{CANVAS_H},setsar=1[bg];'
                f'[0:v]scale={pip_w}:{pip_h},setsar=1[pip];'
                f'[bg][pip]overlay={pip_x}:{pip_y}[out]'
            )

            audio_filter, audio_map = self._build_audio(top_mute, bot_mute, audio_src)
            if audio_filter:
                fc += ';' + audio_filter

            cmd = [
                'ffmpeg', '-y',
                '-i', top_trim,
                '-i', bot_trim,
                '-filter_complex', fc,
                '-map', '[out]',
            ]
            if audio_map:
                cmd += ['-map', audio_map]
            else:
                cmd += ['-an']
            cmd += [
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'aac', '-b:a', '128k',
                '-r', '30', '-movflags', '+faststart', '-shortest',
                output_path,
            ]

            _set_job(job_id, progress=60, status_message='Rendering PiP…')
            self._run(cmd)

            if watermark:
                wm_out = output_path.replace('.mp4', '_wm.mp4')
                self._add_watermark(output_path, wm_out)
                if os.path.isfile(wm_out):
                    os.replace(wm_out, output_path)

        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Helpers ────────────────────────────────────────────────────────

    def _trim(self, src: str, out: str, start: float, duration: float):
        """Frame-accurate trim with re-encode for clean cut."""
        cmd = [
            'ffmpeg', '-y',
            '-i', src,
            '-ss', f'{start:.6f}',
            '-t',  f'{duration:.6f}',
            '-avoid_negative_ts', 'make_zero',
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '18',
            '-c:a', 'aac', '-b:a', '128k',
            out,
        ]
        self._run(cmd)

    def _build_audio(self, top_mute: bool, bot_mute: bool, audio_src: str):
        """Return (filter_complex_part, map_label) for audio mixing."""
        if top_mute and bot_mute:
            return None, None

        if audio_src == 'top' or bot_mute:
            return None, '0:a'
        if audio_src == 'bottom' or top_mute:
            return None, '1:a'

        # Both — mix with amix
        af = '[0:a][1:a]amix=inputs=2:duration=first:normalize=0[aout]'
        return af, '[aout]'

    def _add_watermark(self, src: str, out: str):
        """Overlay KAALDARSHAN logo or text watermark."""
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        logo = os.path.join(base, 'static', 'assets', 'watermark.png')
        if os.path.isfile(logo):
            fc = '[1:v]scale=iw*0.18:-1,colorchannelmixer=aa=0.8[wm];[0:v][wm]overlay=W-w-20:20'
            cmd = [
                'ffmpeg', '-y', '-i', src, '-i', logo,
                '-filter_complex', fc,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'copy', out,
            ]
        else:
            dt = ("drawtext=text='KAALDARSHAN':fontsize=36:"
                  "fontcolor=white@0.8:box=1:boxcolor=black@0.4:"
                  "boxborderw=5:x=w-tw-20:y=20")
            cmd = [
                'ffmpeg', '-y', '-i', src,
                '-vf', dt,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
                '-c:a', 'copy', out,
            ]
        try:
            self._run(cmd)
        except Exception as e:
            logger.warning(f'Watermark failed: {e}')

    @staticmethod
    def _run(cmd: list):
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(
                f'FFmpeg error (exit {r.returncode}): {(r.stderr or "")[-400:]}'
            )
