"""
audio_mixer_service.py
======================
Mixes three audio tracks for a YouTube Short using FFmpeg:

  Track A — Original video audio  (default 20% volume)
  Track B — Hindi AI voiceover    (default 100% volume)
  Track C — Background music      (default 12% volume, ducked while B plays)

Audio ducking
-------------
When ducking is enabled the background music volume is automatically reduced
to 20% of its set level during voiceover segments, then restored.
This is achieved with FFmpeg's sidechaincompress filter.

The final mix is loudness-normalised to -16 LUFS (broadcast standard).
"""

import os
import subprocess
import tempfile
import shutil
import logging

logger = logging.getLogger(__name__)


class AudioMixerService:

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def mix_and_compose(
        self,
        source_clip_path,
        voiceover_path,
        output_path,
        music_path=None,
        original_vol=0.20,
        voiceover_vol=1.00,
        music_vol=0.12,
        duck_music=True,
        subtitle_path=None,
        subtitle_style=None,
        watermark_text='KAALDARSHAN',
        watermark_position='top-right',
        watermark_opacity=0.8,
        watermark_fontsize=36,
        target_resolution='1080x1920',
    ):
        """Full pipeline: crop → mix audio → subtitles → watermark → export.

        Parameters
        ----------
        source_clip_path : str   Path to source video clip (any resolution).
        voiceover_path   : str   Path to Hindi TTS MP3/WAV.
        output_path      : str   Destination MP4 path.
        music_path       : str|None  Background music MP3/WAV (None = no music).
        original_vol     : float Original audio volume 0–1.
        voiceover_vol    : float Voiceover volume 0–1.
        music_vol        : float Music volume 0–1.
        duck_music       : bool  Auto-reduce music during voiceover.
        subtitle_path    : str|None  SRT file to burn in.
        subtitle_style   : dict|None {font_size, color, position, outline, shadow}.
        watermark_text   : str
        watermark_position : str top-right|top-left|bottom-right|bottom-left
        watermark_opacity  : float 0–1
        watermark_fontsize : int
        target_resolution  : str WxH, e.g. '1080x1920'

        Returns
        -------
        dict: {success, output_path, error}
        """
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        tmp = tempfile.mkdtemp()

        try:
            w, h = target_resolution.split('x')
            w, h = int(w), int(h)

            step1 = os.path.join(tmp, 'step1_scaled.mp4')
            step2 = os.path.join(tmp, 'step2_audio.mp4')
            step3 = os.path.join(tmp, 'step3_subs.mp4')

            # ── 1. Scale/crop to 9:16 ──────────────────────────────────────
            self._scale_to_vertical(source_clip_path, step1, w, h)

            # ── 2. Mix audio tracks ────────────────────────────────────────
            self._mix_audio(
                video_path=step1,
                voiceover_path=voiceover_path,
                music_path=music_path,
                output_path=step2,
                original_vol=original_vol,
                voiceover_vol=voiceover_vol,
                music_vol=music_vol,
                duck_music=duck_music and (music_path is not None),
            )

            # ── 3. Burn subtitles ──────────────────────────────────────────
            if subtitle_path and os.path.isfile(subtitle_path):
                self._burn_subtitles(step2, subtitle_path, step3, subtitle_style or {})
                after_subs = step3
            else:
                after_subs = step2

            # ── 4. Add watermark ───────────────────────────────────────────
            self._add_watermark(
                video_path=after_subs,
                output_path=output_path,
                text=watermark_text,
                position=watermark_position,
                opacity=watermark_opacity,
                fontsize=watermark_fontsize,
            )

            return {'success': True, 'output_path': output_path, 'error': None}

        except subprocess.CalledProcessError as e:
            err = e.stderr or str(e)
            logger.error(f'FFmpeg error in mix_and_compose: {err[:500]}')
            return {'success': False, 'output_path': None, 'error': err[:500]}
        except Exception as e:
            logger.error(f'mix_and_compose error: {e}')
            return {'success': False, 'output_path': None, 'error': str(e)}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # Generate SRT from word-timing list (from Edge-TTS)
    # ------------------------------------------------------------------

    def generate_srt_from_word_timing(self, word_timing, output_path, words_per_line=6):
        """Write an SRT file from Edge-TTS word boundary data.

        Parameters
        ----------
        word_timing : list of {word, start, end}  (times in seconds)
        output_path : str
        words_per_line : int  Max words per subtitle line.
        """
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        def _fmt_time(seconds):
            h = int(seconds // 3600)
            m = int((seconds % 3600) // 60)
            s = int(seconds % 60)
            ms = int((seconds % 1) * 1000)
            return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'

        entries = []
        idx = 1
        i = 0
        while i < len(word_timing):
            chunk = word_timing[i: i + words_per_line]
            if not chunk:
                break
            start = chunk[0]['start']
            end = chunk[-1]['end']
            text = ' '.join(w['word'] for w in chunk)
            entries.append(f'{idx}\n{_fmt_time(start)} --> {_fmt_time(end)}\n{text}\n')
            idx += 1
            i += words_per_line

        with open(output_path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(entries))

        return output_path

    def generate_srt_from_text(self, text, duration_seconds, output_path, words_per_line=6):
        """Generate a simple evenly-spaced SRT when word timing is unavailable.

        Distributes words evenly across the duration.
        """
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        words = text.split()
        if not words:
            return output_path

        # Build fake word timing (evenly spaced)
        total_words = len(words)
        per_word = duration_seconds / total_words
        fake_timing = []
        for i, w in enumerate(words):
            fake_timing.append({
                'word': w,
                'start': round(i * per_word, 3),
                'end': round((i + 1) * per_word, 3),
            })

        return self.generate_srt_from_word_timing(fake_timing, output_path, words_per_line)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _scale_to_vertical(self, input_path, output_path, w=1080, h=1920):
        """Scale and center-crop to target vertical resolution."""
        # Strategy: scale so the width fills 1080, then crop height to 1920.
        # If the source is already wider than tall, scale height to 1920 instead.
        vf = (
            f'scale={w}:{h}:force_original_aspect_ratio=increase,'
            f'crop={w}:{h}'
        )
        cmd = [
            'ffmpeg', '-y', '-i', input_path,
            '-vf', vf,
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
            '-c:a', 'aac', '-b:a', '128k',
            '-r', '30',
            output_path,
        ]
        self._run(cmd)

    def _mix_audio(self, video_path, voiceover_path, music_path,
                   output_path, original_vol, voiceover_vol, music_vol, duck_music):
        """Mix original video audio + voiceover + optional music.

        Uses FFmpeg filter_complex for precise volume and ducking control.
        """

        # Check whether source video has an audio track
        has_original_audio = self._has_audio_stream(video_path)

        inputs = ['-i', video_path, '-i', voiceover_path]
        if music_path:
            inputs += ['-i', music_path]

        # Build filter_complex
        filters = []

        # ── Voiceover chain ────────────────────────────────────────────────
        # Input 1 = voiceover
        filters.append(f'[1:a]volume={voiceover_vol:.4f}[vo]')

        if has_original_audio:
            # Input 0 = original video audio
            filters.append(f'[0:a]volume={original_vol:.4f}[orig]')

        if music_path:
            music_input_idx = 2
            if duck_music:
                # Side-chain compress: music ducks when voiceover is loud
                # [vo] is the sidechain, [music_raw] is the signal to compress
                filters.append(
                    f'[{music_input_idx}:a]volume={music_vol:.4f}[music_raw]'
                )
                filters.append(
                    '[music_raw][vo]sidechaincompress='
                    'threshold=0.015:ratio=4:attack=200:release=1000[music_ducked]'
                )
                music_label = '[music_ducked]'
            else:
                filters.append(
                    f'[{music_input_idx}:a]volume={music_vol:.4f}[music_ducked]'
                )
                music_label = '[music_ducked]'
        else:
            music_label = None

        # ── Final mix ──────────────────────────────────────────────────────
        mix_inputs = []
        if has_original_audio:
            mix_inputs.append('[orig]')
        mix_inputs.append('[vo]')
        if music_label:
            mix_inputs.append(music_label)

        num_inputs = len(mix_inputs)
        mix_str = ''.join(mix_inputs)
        # Normalize final mix to -16 LUFS
        filters.append(
            f'{mix_str}amix=inputs={num_inputs}:duration=first:normalize=0,'
            f'loudnorm=I=-16:TP=-1.5:LRA=11[aout]'
        )

        filter_complex = ';'.join(filters)

        cmd = [
            'ffmpeg', '-y',
            *inputs,
            '-filter_complex', filter_complex,
            '-map', '0:v',
            '-map', '[aout]',
            '-c:v', 'copy',
            '-c:a', 'aac', '-b:a', '128k',
            '-shortest',
            output_path,
        ]
        self._run(cmd)

    def _burn_subtitles(self, video_path, srt_path, output_path, style):
        """Burn SRT subtitles into video using FFmpeg."""
        font_size = style.get('font_size', 18)
        color = style.get('color', 'white')
        position = style.get('position', 'bottom')  # 'bottom' or 'top'
        outline = style.get('outline', 2)
        shadow = style.get('shadow', 1)

        # Map color names to ASS hex format (&HAABBGGRR — alpha=00 means opaque)
        color_map = {
            'white': '&H00FFFFFF',
            'yellow': '&H0000FFFF',
            'gold': '&H0037AFD4',
        }
        ass_color = color_map.get(color, '&H00FFFFFF')

        # Alignment: 2 = bottom center, 8 = top center
        alignment = 2 if position == 'bottom' else 8

        # Escape the path for FFmpeg subtitles filter (Windows backslashes need escaping)
        srt_escaped = srt_path.replace('\\', '/').replace(':', '\\:')

        force_style = (
            f'FontName=Arial,'
            f'FontSize={font_size},'
            f'PrimaryColour={ass_color},'
            f'OutlineColour=&H00000000,'
            f'Outline={outline},'
            f'Shadow={shadow},'
            f'Alignment={alignment},'
            f'Bold=1'
        )

        cmd = [
            'ffmpeg', '-y', '-i', video_path,
            '-vf', f"subtitles='{srt_escaped}':force_style='{force_style}'",
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
            '-c:a', 'copy',
            output_path,
        ]
        self._run(cmd)

    def _add_watermark(self, video_path, output_path, text, position, opacity, fontsize):
        """Burn KAALDARSHAN logo image watermark. Falls back to text if PNG missing."""
        logo_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            'static', 'assets', 'watermark.png'
        )
        if os.path.isfile(logo_path):
            pos_map = {
                'top-right':    'W-w-20:20',
                'top-left':     '20:20',
                'bottom-right': 'W-w-20:H-h-20',
                'bottom-left':  '20:H-h-20',
            }
            pos_expr = pos_map.get(position, 'W-w-20:20')
            fc = (
                f"[1:v]scale=iw*0.18:-1,"
                f"colorchannelmixer=aa={opacity}[wm];"
                f"[0:v][wm]overlay={pos_expr}"
            )
            cmd = [
                'ffmpeg', '-y', '-i', video_path, '-i', logo_path,
                '-filter_complex', fc,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                '-c:a', 'copy', output_path,
            ]
        else:
            pos_map_txt = {
                'top-right':    'x=w-tw-20:y=20',
                'top-left':     'x=20:y=20',
                'bottom-right': 'x=w-tw-20:y=h-th-20',
                'bottom-left':  'x=20:y=h-th-20',
            }
            pos_expr = pos_map_txt.get(position, 'x=w-tw-20:y=20')
            drawtext = (
                f"drawtext=text='{text}':"
                f"fontsize={fontsize}:"
                f"fontcolor=white@{opacity}:"
                f"box=1:boxcolor=black@{opacity * 0.4}:boxborderw=5:"
                f"{pos_expr}"
            )
            cmd = [
                'ffmpeg', '-y', '-i', video_path,
                '-vf', drawtext,
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                '-c:a', 'copy', output_path,
            ]
        self._run(cmd)

    def _has_audio_stream(self, video_path):
        """Return True if the video file has at least one audio stream."""
        try:
            result = subprocess.run(
                [
                    'ffprobe', '-v', 'error',
                    '-select_streams', 'a',
                    '-show_entries', 'stream=index',
                    '-of', 'csv=p=0',
                    video_path,
                ],
                capture_output=True, text=True, timeout=15,
            )
            return bool(result.stdout.strip())
        except Exception:
            return False

    @staticmethod
    def _run(cmd):
        """Run an FFmpeg command, raise CalledProcessError on failure."""
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            raise subprocess.CalledProcessError(
                result.returncode, cmd, result.stdout, result.stderr
            )
        return result
