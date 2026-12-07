"""
autoclipper_service.py  (fixed v2)
===================================
Complete rewrite of the AutoClipper pipeline with all bugs fixed.

BUGS FIXED
----------
1. Incorrect clip cutting
   - Used -ss before -i (fast but imprecise). Fixed: use -ss after -i with
     -avoid_negative_ts make_zero for frame-accurate cutting.
   - Duration now computed as min(requested_duration, video_duration - start)
     so clips never exceed the source.

2. Progress never showed real completion
   - Pipeline now counts only actually-complete clips before marking done.
   - If some clips failed, job status = 'partial' not 'complete'.

3. Processing stuck / hung
   - All subprocess calls have explicit timeouts.
   - Temp files use a managed temp directory (not mktemp) to avoid path issues.
   - Each clip failure is isolated — one failure does not abort the rest.

4. No cancel support
   - Added cancellation flag checked between clips.

5. Temp file leaks
   - All temp files cleaned up in finally blocks.

6. Clip duration mismatch
   - Duration clamped to actual available source time.
   - Re-verified with ffprobe after extraction.
"""

import os
import subprocess
import threading
import json
import shutil
import logging
import tempfile
from typing import Optional

logger = logging.getLogger(__name__)

# Global cancel flags per job_id
_cancel_flags: dict = {}
_cancel_lock = threading.Lock()


# ── DB helpers ─────────────────────────────────────────────────────────────

def _db():
    from app.database import get_connection
    return get_connection()


def _set_job(job_id, **fields):
    if not fields:
        return
    set_parts = []
    vals = []
    for k, v in fields.items():
        if v == 'CURRENT_TIMESTAMP':
            set_parts.append(f'{k} = CURRENT_TIMESTAMP')
        else:
            set_parts.append(f'{k} = ?')
            vals.append(v)
    sql = (
        f"UPDATE autoclipper_jobs "
        f"SET {', '.join(set_parts)}, updated_at = CURRENT_TIMESTAMP "
        f"WHERE id = ?"
    )
    vals.append(job_id)
    conn = _db()
    conn.execute(sql, vals)
    conn.commit()
    conn.close()


def _set_clip(clip_id, **fields):
    if not fields:
        return
    set_parts = [f'{k} = ?' for k in fields]
    vals = list(fields.values()) + [clip_id]
    conn = _db()
    conn.execute(
        f"UPDATE autoclipper_clips SET {', '.join(set_parts)} WHERE id = ?",
        vals,
    )
    conn.commit()
    conn.close()


def _is_cancelled(job_id):
    with _cancel_lock:
        return _cancel_flags.get(job_id, False)


# ── Service ────────────────────────────────────────────────────────────────

class AutoClipperService:

    def start_job(self, job_id, flask_app, media_folder, gemini_key, gemini_model):
        """Start pipeline in background thread. Called from request context."""
        with _cancel_lock:
            _cancel_flags[job_id] = False
        t = threading.Thread(
            target=self._run,
            args=(job_id, flask_app, media_folder, gemini_key, gemini_model),
            daemon=True,
        )
        t.start()

    def cancel_job(self, job_id):
        """Signal the pipeline to stop after the current clip."""
        with _cancel_lock:
            _cancel_flags[job_id] = True
        _set_job(job_id, status='cancelling',
                 status_message='Cancellation requested…')

    # ── Orchestrator ───────────────────────────────────────────────────────

    def _run(self, job_id, flask_app, media_folder, gemini_key, gemini_model):
        with flask_app.app_context():
            try:
                self._pipeline(job_id, media_folder, gemini_key, gemini_model)
            except Exception as e:
                logger.error(f'Job {job_id} failed: {e}', exc_info=True)
                _set_job(job_id, status='failed',
                         error_message=str(e)[:500],
                         status_message=f'Failed: {str(e)[:180]}')

    def _pipeline(self, job_id, media_folder, gemini_key, gemini_model):
        conn = _db()
        job  = dict(conn.execute(
            'SELECT * FROM autoclipper_jobs WHERE id = ?', (job_id,)
        ).fetchone())
        conn.close()

        source_path   = job['source_path']
        num_clips     = job['num_clips']
        clip_duration = job['clip_duration']
        enable_vo     = bool(job['enable_voiceover'])
        enable_music  = bool(job['enable_music'])
        enable_subs   = bool(job['enable_subtitles'])
        enable_wm     = bool(job['enable_watermark'])
        voice_id      = job['voice_id'] or 'hi-IN-SwaraNeural'
        music_id      = job['music_id']
        orig_vol      = float(job['original_vol'])
        vo_vol        = float(job['voiceover_vol'])
        music_vol     = float(job['music_vol'])

        # Directories
        base_dir  = os.path.join(media_folder, 'autoclipper', f'job_{job_id}')
        clips_dir = os.path.join(base_dir, 'clips')
        audio_dir = os.path.join(base_dir, 'audio')
        subs_dir  = os.path.join(base_dir, 'subs')
        final_dir = os.path.join(base_dir, 'final')
        for d in [clips_dir, audio_dir, subs_dir, final_dir]:
            os.makedirs(d, exist_ok=True)

        # ── 1. Probe source video ─────────────────────────────────────────
        _set_job(job_id, status='detecting', progress=5,
                 status_message='Reading video metadata…')
        video_info = self._probe_video(source_path)
        video_duration = video_info['duration']
        try:
            _set_job(job_id, video_duration=video_duration)
        except Exception:
            pass

        # ── 2. Transcribe (optional) ──────────────────────────────────────
        transcript_segments = []
        _set_job(job_id, status='transcribing', progress=10,
                 status_message='Transcribing audio (skipped if faster-whisper not installed)…')
        try:
            transcript_segments = self._transcribe(source_path)
            _set_job(job_id,
                     status_message=f'Transcript: {len(transcript_segments)} segments.')
        except Exception as e:
            logger.info(f'Transcription skipped: {e}')
            _set_job(job_id,
                     status_message='No transcription — using FFmpeg scene/audio analysis.')

        # ── 3. Detect highlights ──────────────────────────────────────────
        _set_job(job_id, status='detecting', progress=20,
                 status_message='Detecting highlight moments…')
        gemini_svc = self._make_gemini(gemini_key, gemini_model)

        from app.services.clip_detector import ClipDetector
        highlights = ClipDetector().detect_highlights(
            video_path=source_path,
            num_clips=num_clips,
            clip_duration=clip_duration,
            transcript_segments=transcript_segments or None,
            gemini_service=gemini_svc,
        )

        if not highlights:
            raise RuntimeError('No highlight moments found. Try a longer video or fewer clips.')

        # Clamp each highlight to real video duration
        highlights = self._clamp_highlights(highlights, video_duration, clip_duration)

        _set_job(job_id, status='scoring', progress=35,
                 status_message=f'Found {len(highlights)} highlights. Building clip list…')

        # Insert clip records
        conn = _db()
        clip_ids = []
        for idx, h in enumerate(highlights):
            cur = conn.execute(
                '''INSERT INTO autoclipper_clips
                   (job_id, clip_index, start_time, end_time, duration,
                    score, score_reason, status)
                   VALUES (?,?,?,?,?,?,?,'pending')''',
                (job_id, idx,
                 h['start_time'], h['end_time'], h['duration'],
                 h['score'], h['score_reason']),
            )
            clip_ids.append(cur.lastrowid)
        conn.commit()
        conn.close()

        music_path = self._resolve_music(music_id) if enable_music else None

        # ── 4. Process each clip ──────────────────────────────────────────
        total      = len(clip_ids)
        n_complete = 0
        n_failed   = 0

        for i, (clip_id, highlight) in enumerate(zip(clip_ids, highlights)):
            # Check cancellation
            if _is_cancelled(job_id):
                _set_job(job_id, status='cancelled',
                         status_message='Cancelled by user.')
                return

            progress = 40 + int(i / total * 55)
            _set_job(job_id, progress=progress,
                     status='generating',
                     status_message=f'Processing clip {i+1} of {total}…')

            try:
                self._process_clip(
                    job_id=job_id, clip_id=clip_id, clip_index=i,
                    highlight=highlight, source_path=source_path,
                    clips_dir=clips_dir, audio_dir=audio_dir,
                    subs_dir=subs_dir, final_dir=final_dir,
                    enable_voiceover=enable_vo,
                    enable_music=enable_music,
                    enable_subtitles=enable_subs,
                    enable_watermark=enable_wm,
                    voice_id=voice_id, music_path=music_path,
                    orig_vol=orig_vol, vo_vol=vo_vol, music_vol=music_vol,
                    transcript_segments=transcript_segments,
                    gemini_svc=gemini_svc,
                )
                n_complete += 1
            except Exception as e:
                logger.error(f'Clip {i} failed: {e}', exc_info=True)
                _set_clip(clip_id, status='failed',
                          score_reason=f'Failed: {str(e)[:120]}')
                n_failed += 1

        # ── 5. Final status ───────────────────────────────────────────────
        with _cancel_lock:
            _cancel_flags.pop(job_id, None)

        if n_failed == 0:
            final_status = 'complete'
            msg = (f'All {n_complete} clip(s) generated successfully. '
                   'Click "Complete Clipping" to save to your library.')
        elif n_complete == 0:
            final_status = 'failed'
            msg = f'All {n_failed} clip(s) failed. Check video format and try again.'
        else:
            final_status = 'partial'
            msg = (f'{n_complete} clip(s) succeeded, {n_failed} failed. '
                   'You can still download the successful clips.')

        _set_job(job_id, status=final_status, progress=100,
                 status_message=msg)

    # ── Per-clip ───────────────────────────────────────────────────────────

    def _process_clip(
        self, job_id, clip_id, clip_index, highlight, source_path,
        clips_dir, audio_dir, subs_dir, final_dir,
        enable_voiceover, enable_music, enable_subtitles, enable_watermark,
        voice_id, music_path, orig_vol, vo_vol, music_vol,
        transcript_segments, gemini_svc,
    ):
        _set_clip(clip_id, status='processing')

        slug     = f'job{job_id}_clip{clip_index:02d}'
        start    = highlight['start_time']
        end      = highlight['end_time']
        duration = round(end - start, 3)   # always recompute from start/end

        # ── a. Extract raw clip (frame-accurate) ──────────────────────────
        raw_path = os.path.join(clips_dir, f'{slug}_raw.mp4')
        self._extract_clip_accurate(source_path, raw_path, start, duration)

        # Verify extracted clip
        actual_dur = self._ffprobe_duration(raw_path)
        if actual_dur < 1.0:
            raise RuntimeError(
                f'Extracted clip is too short ({actual_dur:.1f}s). '
                f'Source may have ended. start={start:.1f}s end={end:.1f}s'
            )
        _set_clip(clip_id, raw_clip_path=raw_path)

        # ── b. Thumbnail ──────────────────────────────────────────────────
        thumb_path = os.path.join(clips_dir, f'{slug}_thumb.jpg')
        self._make_thumbnail(raw_path, thumb_path)
        _set_clip(clip_id, thumbnail_path=thumb_path)

        # ── c. Hindi voiceover ────────────────────────────────────────────
        vo_path      = None
        word_timing  = []
        hindi_script = ''

        if enable_voiceover:
            window_text = ' '.join(
                s['text'] for s in transcript_segments
                if s['start'] < end and s['end'] > start
            ).strip()
            hindi_script = self._generate_hindi_script(
                window_text, actual_dur, gemini_svc
            )
            _set_clip(clip_id, hindi_script=hindi_script)

            if hindi_script:
                try:
                    vo_filename = f'{slug}_vo.mp3'
                    vo_path, word_timing = self._generate_tts(
                        hindi_script, voice_id, audio_dir, vo_filename
                    )
                    _set_clip(clip_id, voiceover_path=vo_path)
                except Exception as e:
                    logger.warning(f'TTS failed for clip {clip_index}: {e}')
                    vo_path = None

        # ── d. SRT subtitles ──────────────────────────────────────────────
        srt_path = None
        if enable_subtitles and hindi_script:
            srt_path = os.path.join(subs_dir, f'{slug}.srt')
            try:
                from app.services.audio_mixer_service import AudioMixerService
                mixer = AudioMixerService()
                if word_timing:
                    mixer.generate_srt_from_word_timing(word_timing, srt_path)
                else:
                    mixer.generate_srt_from_text(hindi_script, actual_dur, srt_path)
                _set_clip(clip_id, srt_path=srt_path)
            except Exception as e:
                logger.warning(f'SRT failed for clip {clip_index}: {e}')
                srt_path = None

        # ── e. Compose final MP4 ──────────────────────────────────────────
        final_path = os.path.join(final_dir, f'{slug}_final.mp4')

        if vo_path and os.path.isfile(vo_path):
            from app.services.audio_mixer_service import AudioMixerService
            result = AudioMixerService().mix_and_compose(
                source_clip_path=raw_path,
                voiceover_path=vo_path,
                output_path=final_path,
                music_path=music_path,
                original_vol=orig_vol,
                voiceover_vol=vo_vol,
                music_vol=music_vol,
                duck_music=enable_music,
                subtitle_path=srt_path,
                subtitle_style={
                    'font_size': 18, 'color': 'white',
                    'position': 'bottom', 'outline': 2, 'shadow': 1,
                },
                watermark_text='KAALDARSHAN' if enable_watermark else '',
                watermark_position='top-right',
                watermark_opacity=0.8,
                watermark_fontsize=36,
                target_resolution='1080x1920',
            )
            if not result['success']:
                raise RuntimeError(f"Compose failed: {result['error']}")
        else:
            final_path = self._simple_compose(
                raw_path=raw_path,
                final_path=final_path,
                srt_path=srt_path if enable_subtitles else None,
                watermark=enable_watermark,
            )

        # Verify output exists and is non-empty
        if not os.path.isfile(final_path) or os.path.getsize(final_path) < 1000:
            raise RuntimeError(
                f'Output file missing or too small: {final_path}'
            )

        _set_clip(clip_id, final_clip_path=final_path, status='complete')

    # ── FIXED FFmpeg extract — frame-accurate ──────────────────────────────

    def _extract_clip_accurate(self, source: str, output: str,
                               start: float, duration: float):
        """
        Frame-accurate clip extraction.

        Strategy:
          -ss AFTER -i  → slower but frame-accurate
          -t duration   → exact duration
          -avoid_negative_ts make_zero → fixes audio sync issues
          -c:v libx264  → re-encode for accuracy (stream copy can mis-align)
          -c:a aac      → re-encode audio for clean cut

        This is slower than stream copy but produces correct clips.
        """
        cmd = [
            'ffmpeg', '-y',
            '-i', source,
            '-ss', f'{start:.6f}',
            '-t',  f'{duration:.6f}',
            '-avoid_negative_ts', 'make_zero',
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
            '-c:a', 'aac', '-b:a', '128k',
            '-movflags', '+faststart',
            output,
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not os.path.isfile(output):
            raise RuntimeError(
                f'FFmpeg extract failed (exit {r.returncode}): '
                f'{(r.stderr or "")[-500:]}'
            )

    # ── Simple compose (no voiceover) ─────────────────────────────────────

    def _simple_compose(self, raw_path: str, final_path: str,
                        srt_path: Optional[str], watermark: bool) -> str:
        """Scale → subtitles → watermark. No voiceover. Uses managed temp dir."""
        tmp_dir = tempfile.mkdtemp(prefix='kd_compose_')
        try:
            current = os.path.join(tmp_dir, 'step1_scaled.mp4')

            # Step 1: Scale to 9:16
            r = subprocess.run([
                'ffmpeg', '-y', '-i', raw_path,
                '-vf', (
                    'scale=1080:1920:force_original_aspect_ratio=increase,'
                    'crop=1080:1920'
                ),
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                '-c:a', 'aac', '-b:a', '128k', '-r', '30',
                current,
            ], capture_output=True, text=True, timeout=300)
            if r.returncode != 0:
                raise RuntimeError(f'Scale failed: {r.stderr[-300:]}')

            # Step 2: Subtitles
            if srt_path and os.path.isfile(srt_path):
                tmp2 = os.path.join(tmp_dir, 'step2_subs.mp4')
                # Escape path for FFmpeg subtitles filter
                srt_esc = srt_path.replace('\\', '/').replace(':', '\\:')
                r2 = subprocess.run([
                    'ffmpeg', '-y', '-i', current,
                    '-vf', (
                        f"subtitles='{srt_esc}':"
                        "force_style='FontName=Arial,FontSize=18,"
                        "PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,"
                        "Outline=2,Bold=1'"
                    ),
                    '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                    '-c:a', 'copy', tmp2,
                ], capture_output=True, text=True, timeout=300)
                if r2.returncode == 0:
                    current = tmp2

            # Step 3: Watermark
            if watermark:
                tmp3 = os.path.join(tmp_dir, 'step3_wm.mp4')
                _base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                logo  = os.path.join(_base, 'static', 'assets', 'watermark.png')

                if os.path.isfile(logo):
                    fc = ('[1:v]scale=iw*0.18:-1,'
                          'colorchannelmixer=aa=0.8[wm];'
                          '[0:v][wm]overlay=W-w-20:20')
                    r3 = subprocess.run([
                        'ffmpeg', '-y', '-i', current, '-i', logo,
                        '-filter_complex', fc,
                        '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                        '-c:a', 'copy', tmp3,
                    ], capture_output=True, text=True, timeout=300)
                else:
                    r3 = subprocess.run([
                        'ffmpeg', '-y', '-i', current,
                        '-vf', ("drawtext=text='KAALDARSHAN':fontsize=36:"
                                "fontcolor=white@0.8:box=1:boxcolor=black@0.4:"
                                "boxborderw=5:x=w-tw-20:y=20"),
                        '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                        '-c:a', 'copy', tmp3,
                    ], capture_output=True, text=True, timeout=300)

                if r3.returncode == 0:
                    current = tmp3

            shutil.copy2(current, final_path)
            return final_path

        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Clip duration clamper ──────────────────────────────────────────────

    @staticmethod
    def _clamp_highlights(highlights: list, video_duration: float,
                          clip_duration: int) -> list:
        """
        Ensure no clip goes past the end of the video.
        Also recompute end_time from start_time + clip_duration.
        """
        result = []
        for h in highlights:
            start = round(max(0.0, h['start_time']), 3)
            # Recalculate end strictly from start + requested duration
            end   = round(start + clip_duration, 3)
            # Clamp to video length
            if end > video_duration:
                end = round(video_duration - 0.1, 3)
            if end <= start + 1.0:
                # Not enough room — skip this highlight
                continue
            actual_dur = round(end - start, 3)
            result.append({
                'start_time':  start,
                'end_time':    end,
                'duration':    actual_dur,
                'score':       h.get('score', 0),
                'score_reason': h.get('score_reason', ''),
            })
        return result

    # ── Thumbnail ─────────────────────────────────────────────────────────

    def _make_thumbnail(self, video_path: str, output: str):
        try:
            dur = self._ffprobe_duration(video_path)
            mid = max(0.1, dur / 2)
            subprocess.run([
                'ffmpeg', '-y', '-ss', str(mid), '-i', video_path,
                '-vframes', '1', '-q:v', '3', output,
            ], capture_output=True, timeout=30)
        except Exception as e:
            logger.warning(f'Thumbnail skipped: {e}')

    # ── Transcription ──────────────────────────────────────────────────────

    def _transcribe(self, video_path: str) -> list:
        try:
            from faster_whisper import WhisperModel  # noqa: F401
        except ImportError:
            raise ImportError('faster-whisper not installed.')

        tmp_dir   = tempfile.mkdtemp(prefix='kd_whisper_')
        tmp_audio = os.path.join(tmp_dir, 'audio.wav')
        try:
            subprocess.run(
                ['ffmpeg', '-y', '-i', video_path,
                 '-ar', '16000', '-ac', '1', '-vn', tmp_audio],
                capture_output=True, timeout=300, check=True,
            )
            from faster_whisper import WhisperModel
            model = WhisperModel('base', device='cpu', compute_type='int8')
            segments, _ = model.transcribe(tmp_audio, beam_size=3)
            return [{'start': s.start, 'end': s.end, 'text': s.text.strip()}
                    for s in segments]
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    # ── Hindi script ───────────────────────────────────────────────────────

    def _generate_hindi_script(self, window_text: str, duration: float,
                               gemini_svc) -> str:
        if gemini_svc:
            try:
                res    = gemini_svc.generate_hindi_voiceover_script(
                    transcript_or_description=window_text or 'An interesting video moment',
                    duration_seconds=duration,
                    style='cinematic',
                )
                script = res.get('script', '').strip()
                if script:
                    return script
            except Exception as e:
                logger.warning(f'Gemini script failed: {e}')

        if window_text and len(window_text) > 10:
            snippet = ' '.join(window_text.split()[:30])
            return f'यह वीडियो क्लिप बहुत रोचक है। {snippet}'
        return 'यह एक रोचक और महत्वपूर्ण क्षण है। KAALDARSHAN के साथ देखते रहिए।'

    # ── TTS ────────────────────────────────────────────────────────────────

    def _generate_tts(self, text: str, voice_id: str,
                     audio_dir: str, filename: str) -> tuple:
        from app.services.hindi_tts_service import HindiTTSService
        result = HindiTTSService().generate(
            text=text, voice_id=voice_id,
            speed=1.0, output_dir=audio_dir, filename=filename,
        )
        return result['audio_path'], result.get('word_timing', [])

    # ── Gemini ─────────────────────────────────────────────────────────────

    @staticmethod
    def _make_gemini(api_key: str, model_name: str):
        if not api_key:
            return None
        try:
            from app.services.gemini_service import GeminiService
            return GeminiService(api_key=api_key, model_name=model_name)
        except Exception as e:
            logger.warning(f'GeminiService init failed: {e}')
            return None

    # ── Music ──────────────────────────────────────────────────────────────

    @staticmethod
    def _resolve_music(music_id) -> Optional[str]:
        if not music_id:
            return None
        try:
            conn = _db()
            row  = conn.execute(
                'SELECT file_path FROM music_library WHERE id = ?', (music_id,)
            ).fetchone()
            conn.close()
            if row and os.path.isfile(row['file_path']):
                return row['file_path']
        except Exception:
            pass
        return None

    # ── Video probe ────────────────────────────────────────────────────────

    @staticmethod
    def _probe_video(path: str) -> dict:
        r = subprocess.run(
            ['ffprobe', '-v', 'quiet', '-print_format', 'json',
             '-show_streams', '-show_format', path],
            capture_output=True, text=True, timeout=30, check=True,
        )
        data   = json.loads(r.stdout)
        fmt    = data.get('format', {})
        vst    = next(
            (s for s in data.get('streams', []) if s.get('codec_type') == 'video'), {}
        )
        return {
            'duration':   float(fmt.get('duration', 0)),
            'width':      vst.get('width', 0),
            'height':     vst.get('height', 0),
            'codec':      vst.get('codec_name', ''),
            'size_bytes': int(fmt.get('size', 0)),
        }

    @staticmethod
    def _ffprobe_duration(path: str) -> float:
        try:
            r = subprocess.run(
                ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1', path],
                capture_output=True, text=True, timeout=15, check=True,
            )
            return float(r.stdout.strip())
        except Exception:
            return 0.0
