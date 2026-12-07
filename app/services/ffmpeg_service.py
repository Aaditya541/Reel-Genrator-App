import subprocess
import os
import shutil
import tempfile


class FFmpegService:
    def is_available(self):
        """Return True if ffmpeg is installed and on PATH."""
        return shutil.which('ffmpeg') is not None

    def get_video_duration(self, path):
        """Return video duration in seconds as a float using ffprobe."""
        try:
            result = subprocess.run(
                [
                    'ffprobe', '-v', 'error',
                    '-show_entries', 'format=duration',
                    '-of', 'default=noprint_wrappers=1:nokey=1',
                    path,
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            return float(result.stdout.strip())
        except (subprocess.CalledProcessError, ValueError, FileNotFoundError) as e:
            raise RuntimeError(f'ffprobe failed for {path}: {e}')

    def _scale_clip(self, input_path, output_path):
        """Scale a single clip to 1080x1920, letterboxing/pillarboxing as needed."""
        subprocess.run(
            [
                'ffmpeg', '-y', '-i', input_path,
                '-vf', (
                    'scale=1080:1920:force_original_aspect_ratio=decrease,'
                    'pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=black'
                ),
                '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                '-c:a', 'aac', '-b:a', '128k',
                output_path,
            ],
            capture_output=True,
            text=True,
            check=True,
        )

    def concatenate_clips(self, clip_paths, output_path):
        """Concatenate video clips, scaling each to 1080x1920. Returns output_path."""
        if not clip_paths:
            raise ValueError('No clips provided for concatenation.')

        scaled_dir = tempfile.mkdtemp()
        scaled_paths = []

        try:
            # Scale every clip to uniform dimensions first
            for idx, clip in enumerate(clip_paths):
                scaled = os.path.join(scaled_dir, f'scaled_{idx}.mp4')
                self._scale_clip(clip, scaled)
                scaled_paths.append(scaled)

            # Write concat list file
            list_file = os.path.join(scaled_dir, 'concat_list.txt')
            with open(list_file, 'w', encoding='utf-8') as f:
                for sp in scaled_paths:
                    # ffmpeg concat demuxer requires forward slashes and escaped paths
                    f.write(f"file '{sp.replace(os.sep, '/')}'\n")

            os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

            subprocess.run(
                [
                    'ffmpeg', '-y',
                    '-f', 'concat', '-safe', '0',
                    '-i', list_file,
                    '-c', 'copy',
                    output_path,
                ],
                capture_output=True,
                text=True,
                check=True,
            )
        finally:
            # Clean up temp scaled clips
            shutil.rmtree(scaled_dir, ignore_errors=True)

        return output_path

    def add_audio(self, video_path, audio_path, output_path, volume=1.0):
        """Replace the audio track on a video. Returns output_path."""
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        volume_filter = f'volume={volume}'
        subprocess.run(
            [
                'ffmpeg', '-y',
                '-i', video_path,
                '-i', audio_path,
                '-filter:a', volume_filter,
                '-c:v', 'copy',
                '-map', '0:v',
                '-map', '1:a',
                '-shortest',
                output_path,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return output_path

    def add_watermark(self, video_path, output_path, text='KAALDARSHAN',
                      position='top-right', opacity=0.8, fontsize=36):
        """Burn KAALDARSHAN logo image watermark onto a video.
        Falls back to text watermark if logo PNG is not found."""

        import os as _os
        # Path to logo watermark PNG
        _base = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        logo_path = _os.path.join(_base, 'app', 'static', 'assets', 'watermark.png')

        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

        if _os.path.isfile(logo_path):
            # ── Image watermark overlay ───────────────────────────────────
            # Scale logo to reasonable size (200px wide for 1080 video)
            # Position map for overlay filter
            position_map = {
                'top-right':    'W-w-20:20',
                'top-left':     '20:20',
                'bottom-right': 'W-w-20:H-h-20',
                'bottom-left':  '20:H-h-20',
                'center':       '(W-w)/2:(H-h)/2',
            }
            pos_expr = position_map.get(position, position_map['top-right'])

            # Scale watermark width to ~18% of video width, keep aspect ratio
            # Apply opacity via colorchannelmixer alpha
            filter_complex = (
                f"[1:v]scale=iw*0.18:-1,"
                f"colorchannelmixer=aa={opacity}[wm];"
                f"[0:v][wm]overlay={pos_expr}"
            )
            subprocess.run(
                [
                    'ffmpeg', '-y',
                    '-i', video_path,
                    '-i', logo_path,
                    '-filter_complex', filter_complex,
                    '-codec:a', 'copy',
                    output_path,
                ],
                capture_output=True, text=True, check=True,
            )
        else:
            # ── Text watermark fallback ───────────────────────────────────
            position_map = {
                'top-right':    'x=w-tw-20:y=20',
                'top-left':     'x=20:y=20',
                'bottom-right': 'x=w-tw-20:y=h-th-20',
                'bottom-left':  'x=20:y=h-th-20',
                'center':       'x=(w-tw)/2:y=(h-th)/2',
            }
            pos_expr = position_map.get(position, position_map['top-right'])
            drawtext = (
                f"drawtext=text='{text}':"
                f"fontsize={fontsize}:"
                f"fontcolor=white@{opacity}:"
                f"box=1:boxcolor=black@{opacity * 0.5}:boxborderw=5:"
                f"{pos_expr}"
            )
            subprocess.run(
                [
                    'ffmpeg', '-y',
                    '-i', video_path,
                    '-vf', drawtext,
                    '-codec:a', 'copy',
                    output_path,
                ],
                capture_output=True, text=True, check=True,
            )
        return output_path

    def compose_video(self, project_id, clips, audio_path, subtitle_text,
                      watermark_settings, output_dir):
        """Full composition pipeline: concatenate → add audio → watermark → output.

        Returns dict with keys: output_path, success, error.
        """
        os.makedirs(output_dir, exist_ok=True)
        temp_dir = tempfile.mkdtemp()

        try:
            step1 = os.path.join(temp_dir, 'step1_concat.mp4')
            step2 = os.path.join(temp_dir, 'step2_audio.mp4')
            final_output = os.path.join(output_dir, f'{project_id}_final.mp4')

            # Step 1: Concatenate clips
            self.concatenate_clips(clips, step1)

            # Step 2: Add audio if provided
            if audio_path and os.path.isfile(audio_path):
                self.add_audio(step1, audio_path, step2)
                after_audio = step2
            else:
                after_audio = step1

            # Step 3: Add watermark
            wm = watermark_settings or {}
            self.add_watermark(
                video_path=after_audio,
                output_path=final_output,
                text=wm.get('text', 'KAALDARSHAN'),
                position=wm.get('position', 'top-right'),
                opacity=float(wm.get('opacity', 0.8)),
                fontsize=int(wm.get('fontsize', 36)),
            )

            return {'output_path': final_output, 'success': True, 'error': None}

        except subprocess.CalledProcessError as e:
            error_msg = e.stderr if e.stderr else str(e)
            return {'output_path': None, 'success': False, 'error': error_msg}
        except Exception as e:
            return {'output_path': None, 'success': False, 'error': str(e)}
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def build_ffmpeg_preview_command(self, project_id, clips, audio_path, watermark_settings):
        """Return the ffmpeg command string that would compose this project."""
        wm = watermark_settings or {}
        wm_text = wm.get('text', 'KAALDARSHAN')
        wm_pos = wm.get('position', 'top-right')
        wm_opacity = wm.get('opacity', 0.8)
        wm_fontsize = wm.get('fontsize', 36)

        position_map = {
            'top-right':    'x=w-tw-20:y=20',
            'top-left':     'x=20:y=20',
            'bottom-right': 'x=w-tw-20:y=h-th-20',
            'bottom-left':  'x=20:y=h-th-20',
            'center':       'x=(w-tw)/2:y=(h-th)/2',
        }
        pos_expr = position_map.get(wm_pos, position_map['top-right'])

        clip_inputs = ' '.join([f'-i "{c}"' for c in clips])
        audio_input = f'-i "{audio_path}"' if audio_path else ''
        drawtext = (
            f"drawtext=text='{wm_text}':fontsize={wm_fontsize}:"
            f"fontcolor=white@{wm_opacity}:box=1:boxcolor=black@{wm_opacity * 0.5}:"
            f"boxborderw=5:{pos_expr}"
        )

        cmd = (
            f'ffmpeg {clip_inputs} {audio_input} '
            f'-filter_complex "concat=n={len(clips)}:v=1:a=0[v];[v]{drawtext}[vout]" '
            f'-map "[vout]" -map "1:a" -c:v libx264 -c:a aac -shortest '
            f'media/output/{project_id}_final.mp4'
        )
        return cmd.strip()
