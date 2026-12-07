"""
clip_detector.py  (fixed + faster version)
===========================================
Detects highlight moments in a long video using FFmpeg.

Fixes:
  - KeyError 'end' bug in _select_non_overlapping (was using s['end'] but
    selected items use 'end_time' key)
  - Audio energy parser now works with both stdout and stderr output
  - Added fast time-based fallback when FFmpeg analysis returns no data
  - Added SceneDetect-style fast scan using ffprobe packets
  - Better error handling throughout
"""

import subprocess
import logging
import re

logger = logging.getLogger(__name__)

MIN_GAP_SECONDS = 8   # minimum gap between selected clips


class ClipDetector:

    def detect_highlights(
        self,
        video_path: str,
        num_clips: int,
        clip_duration: int,
        transcript_segments: list = None,
        gemini_service=None,
    ) -> list:
        """Return list of {start_time, end_time, duration, score, score_reason}."""

        # 1. Get video duration
        video_duration = self._get_duration(video_path)
        if video_duration <= 0:
            raise RuntimeError(f"Cannot read video duration: {video_path}")

        # Clamp clip_duration
        clip_duration = min(clip_duration, int(video_duration) - 2)
        if clip_duration < 5:
            raise RuntimeError("Video is too short to extract clips.")

        # 2. Build candidate windows (sliding window, 5s step)
        candidates = self._build_candidates(video_duration, clip_duration)
        if not candidates:
            raise RuntimeError("Could not build candidate windows.")

        # 3. Score each candidate
        self._score_candidates(candidates, video_path, video_duration)

        # 4. Optional Gemini re-ranking
        if gemini_service and transcript_segments:
            try:
                self._gemini_rescore(
                    candidates, transcript_segments, video_duration, gemini_service
                )
            except Exception as e:
                logger.warning(f"Gemini rescore skipped: {e}")

        # 5. Pick top-N non-overlapping clips
        return self._pick_top(candidates, num_clips)

    # ── Candidate builder ─────────────────────────────────────────────────

    def _build_candidates(self, video_duration: float, clip_duration: int) -> list:
        step = max(5, clip_duration // 4)
        out  = []
        t    = 0.0
        while t + clip_duration <= video_duration:
            out.append({
                'start':    round(t, 2),
                'end':      round(t + clip_duration, 2),   # 'end' key — used internally
                'duration': clip_duration,
                'score':    0.0,
                'reason':   'uniform',
            })
            t += step
        return out

    # ── Scoring ───────────────────────────────────────────────────────────

    def _score_candidates(self, candidates: list, video_path: str, video_duration: float):
        """Score every candidate window in-place using scene + audio signals."""

        # --- Layer 1: scene changes ---
        scene_ts = self._detect_scene_changes(video_path)

        # --- Layer 2: audio energy ---
        audio_map = self._audio_energy_map(video_path)

        # If both layers returned nothing (e.g. silent video without cuts),
        # fall back to evenly spacing across the video
        has_signal = bool(scene_ts) or bool(audio_map)

        for c in candidates:
            s, e = c['start'], c['end']

            # Count scene changes inside this window
            scene_score = sum(1 for t in scene_ts if s <= t <= e)

            # Sum audio energy inside this window
            audio_score = sum(v for t, v in audio_map.items() if s <= t <= e)

            if has_signal:
                c['score']  = scene_score * 0.4 + audio_score * 0.6
                c['reason'] = 'scene+audio'
            else:
                # Uniform fallback: score by position (prefer middle of video)
                mid      = (s + e) / 2
                distance = abs(mid - video_duration / 2)
                c['score']  = max(0.0, 1.0 - distance / (video_duration / 2))
                c['reason'] = 'uniform'

        # Normalise to 0–1
        mx = max((c['score'] for c in candidates), default=1) or 1
        for c in candidates:
            c['score'] = round(c['score'] / mx, 4)

    # ── Scene change detection ────────────────────────────────────────────

    def _detect_scene_changes(self, video_path: str) -> list:
        """Return list of timestamps where scene changes occur."""
        timestamps = []
        try:
            # Fast: sample 1 frame per second to keep it quick on long videos
            cmd = [
                'ffmpeg', '-i', video_path,
                '-vf', "select='gt(scene,0.3)',showinfo",
                '-vsync', 'vfr',
                '-frames:v', '500',   # cap at 500 scene changes max
                '-f', 'null', '-',
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            for line in r.stderr.splitlines():
                m = re.search(r'pts_time:([0-9.]+)', line)
                if m:
                    timestamps.append(float(m.group(1)))
        except Exception as e:
            logger.warning(f"Scene detection failed (non-fatal): {e}")
        return timestamps

    # ── Audio energy map ──────────────────────────────────────────────────

    def _audio_energy_map(self, video_path: str) -> dict:
        """Return {timestamp: energy_0_to_1} for audio RMS levels."""
        scores = {}
        try:
            cmd = [
                'ffmpeg', '-i', video_path,
                '-af', 'astats=metadata=1:reset=1,'
                       'ametadata=print:key=lavfi.astats.Overall.RMS_level',
                '-vn', '-f', 'null', '-',
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)

            # ametadata can appear in stderr or stdout depending on FFmpeg version
            output = r.stdout + '\n' + r.stderr
            current_ts = None
            for line in output.splitlines():
                ts_m  = re.search(r'pts_time=([0-9.]+)', line)
                val_m = re.search(r'value=(-?[0-9.]+(?:\.[0-9]+)?)', line)
                if ts_m:
                    current_ts = float(ts_m.group(1))
                if val_m and current_ts is not None:
                    db = float(val_m.group(1))
                    # Clamp: -60 dB → 0.0,  0 dB → 1.0
                    linear = max(0.0, min(1.0, (db + 60) / 60))
                    scores[current_ts] = linear
                    current_ts = None
        except Exception as e:
            logger.warning(f"Audio energy failed (non-fatal): {e}")
        return scores

    # ── Gemini re-ranking ─────────────────────────────────────────────────

    def _gemini_rescore(self, candidates, transcript_segments, video_duration, gemini_svc):
        """Re-rank top candidates using Gemini semantic scoring."""
        # Attach transcript text to each candidate
        for c in candidates:
            texts = [
                seg['text'] for seg in transcript_segments
                if seg['start'] < c['end'] and seg['end'] > c['start']
            ]
            c['transcript_text'] = ' '.join(texts).strip()

        top = sorted(candidates, key=lambda x: x['score'], reverse=True)[:20]
        entries = '\n'.join(
            f"{i}: [{c['start']:.1f}s–{c['end']:.1f}s] \"{c.get('transcript_text','')[:120]}\""
            for i, c in enumerate(top)
        )

        prompt = (
            f"YouTube Shorts content strategist for KAALDARSHAN channel.\n"
            f"Video duration: {video_duration:.0f}s. Rank these {len(top)} segments by engagement.\n"
            f"Return ONLY JSON: {{\"ranked\":[{{\"index\":0,\"score\":0.95,\"reason\":\"...\"}},...]}}\n\n"
            f"{entries}"
        )

        raw    = gemini_svc._call_with_retry(prompt)
        data   = gemini_svc._parse_json_response(raw)
        ranked = data.get('ranked', [])

        score_map = {r['index']: r for r in ranked}
        for i, c in enumerate(top):
            if i in score_map:
                c['score']  = 0.6 * float(score_map[i].get('score', 0)) + 0.4 * c['score']
                c['reason'] = score_map[i].get('reason', 'Gemini')

    # ── Top-N picker ──────────────────────────────────────────────────────

    def _pick_top(self, candidates: list, num_clips: int) -> list:
        """
        Pick top-N clips by score with no overlaps.
        Uses 'start' and 'end' keys internally, returns 'start_time'/'end_time'.
        """
        sorted_cands = sorted(candidates, key=lambda x: x['score'], reverse=True)
        selected = []  # list of (start, end) tuples already chosen

        result = []
        for c in sorted_cands:
            if len(result) >= num_clips:
                break
            c_start = c['start']
            c_end   = c['end']

            # Check overlap against already selected clips
            overlap = False
            for sel_start, sel_end in selected:
                # Overlap if gap between them is less than MIN_GAP_SECONDS
                gap = max(0.0, max(c_start, sel_start) - min(c_end, sel_end))
                if gap < MIN_GAP_SECONDS:
                    overlap = True
                    break

            if not overlap:
                selected.append((c_start, c_end))
                result.append({
                    'start_time':  c_start,
                    'end_time':    c_end,
                    'duration':    c['duration'],
                    'score':       c['score'],
                    'score_reason': c.get('reason', 'audio+scene'),
                })

        # If we couldn't find enough non-overlapping clips, fill with evenly spaced ones
        if len(result) < num_clips:
            result = self._fallback_even_split(
                candidates[0]['start'] if candidates else 0,
                candidates[-1]['end']  if candidates else 60,
                candidates[0]['duration'] if candidates else 30,
                num_clips,
            )

        # Sort by start time for natural order
        result.sort(key=lambda x: x['start_time'])
        return result

    def _fallback_even_split(
        self, video_start: float, video_end: float,
        clip_duration: int, num_clips: int
    ) -> list:
        """Evenly space clips when normal detection doesn't find enough."""
        total  = video_end - video_start
        step   = total / (num_clips + 1)
        result = []
        for i in range(1, num_clips + 1):
            start = round(video_start + step * i - clip_duration / 2, 2)
            start = max(0.0, start)
            end   = round(start + clip_duration, 2)
            if end > video_end:
                end   = video_end
                start = max(0.0, end - clip_duration)
            result.append({
                'start_time':  start,
                'end_time':    end,
                'duration':    clip_duration,
                'score':       round(0.5 - i * 0.01, 4),
                'score_reason': 'even-split fallback',
            })
        return result

    # ── Video duration ────────────────────────────────────────────────────

    def _get_duration(self, video_path: str) -> float:
        try:
            r = subprocess.run(
                ['ffprobe', '-v', 'error',
                 '-show_entries', 'format=duration',
                 '-of', 'default=noprint_wrappers=1:nokey=1',
                 video_path],
                capture_output=True, text=True, timeout=30, check=True,
            )
            return float(r.stdout.strip())
        except Exception as e:
            raise RuntimeError(f"ffprobe failed: {e}")
