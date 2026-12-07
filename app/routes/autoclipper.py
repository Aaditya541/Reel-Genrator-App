"""
autoclipper.py
==============
Blueprint for the AI AutoClipper feature.

GET  /autoclipper                           — Dashboard page
POST /api/autoclipper/upload                — Upload source video
POST /api/autoclipper/start                 — Start a clip generation job
GET  /api/autoclipper/job/<id>              — Poll job status + clips
GET  /api/autoclipper/jobs                  — List recent jobs
GET  /api/autoclipper/clip/<id>             — Get single clip info
GET  /api/autoclipper/output/<path>         — Serve generated MP4/thumbnail
GET  /api/autoclipper/download/clip/<id>    — Download final MP4
GET  /api/autoclipper/download/all/<job_id> — Download ZIP of all clips
DELETE /api/autoclipper/job/<id>            — Delete job + files
"""

import os
import time
import shutil
import zipfile
import logging
from flask import (
    Blueprint, render_template, jsonify, request,
    current_app, send_file,
)
from werkzeug.utils import secure_filename
from app.database import get_connection, rows_to_dicts

logger = logging.getLogger(__name__)
autoclipper_bp = Blueprint('autoclipper', __name__)

ALLOWED_EXTENSIONS = {'.mp4', '.mov', '.mkv', '.avi', '.webm'}
MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB


# ── Helpers ────────────────────────────────────────────────────────────────

def _uploads_dir():
    d = os.path.join(current_app.config['MEDIA_FOLDER'], 'autoclipper', 'uploads')
    os.makedirs(d, exist_ok=True)
    return d


def _autoclipper_dir():
    d = os.path.join(current_app.config['MEDIA_FOLDER'], 'autoclipper')
    os.makedirs(d, exist_ok=True)
    return d


def _allowed_file(filename):
    return os.path.splitext(filename)[1].lower() in ALLOWED_EXTENSIONS


def _probe_duration(path):
    import subprocess
    try:
        r = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', path],
            capture_output=True, text=True, timeout=30, check=True,
        )
        return float(r.stdout.strip())
    except Exception:
        return None


def _ffmpeg_available():
    return shutil.which('ffmpeg') is not None


# ── Page route ──────────────────────────────────────────────────────────────

@autoclipper_bp.route('/autoclipper')
def autoclipper_page():
    return render_template('autoclipper.html', active_page='autoclipper')


@autoclipper_bp.route('/autoclipper/job/<int:job_id>')
def job_detail_page(job_id):
    """Job detail page — opens in same tab from Recent Jobs View button."""
    conn = get_connection()
    job_row = conn.execute(
        'SELECT * FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not job_row:
        return render_template('404.html'), 404
    return render_template('autoclipper_job.html',
                           job=dict(job_row),
                           active_page='autoclipper')


@autoclipper_bp.route('/splitscreen')
def splitscreen_page():
    """Split-screen editor page."""
    return render_template('splitscreen.html', active_page='splitscreen')


# ── Upload ─────────────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/upload', methods=['POST'])
def upload_video():
    if not _ffmpeg_available():
        return jsonify({
            'success': False,
            'error': 'FFmpeg is not installed or not on PATH. Please install FFmpeg first.',
            'install_hint': 'Download from https://ffmpeg.org/download.html and add to PATH.',
        }), 400

    file = request.files.get('video')
    if not file or not file.filename:
        return jsonify({'success': False, 'error': 'No video file provided.'}), 400

    if not _allowed_file(file.filename):
        return jsonify({
            'success': False,
            'error': f'Unsupported format. Allowed: {", ".join(ALLOWED_EXTENSIONS)}',
        }), 400

    safe_name = secure_filename(file.filename)
    unique_name = f'{int(time.time())}_{safe_name}'
    dest = os.path.join(_uploads_dir(), unique_name)

    file.save(dest)

    # Verify file is a real video
    duration = _probe_duration(dest)
    if duration is None:
        os.remove(dest)
        return jsonify({
            'success': False,
            'error': 'File could not be read as a video. Make sure it is a valid MP4, MOV, or MKV file.',
        }), 400

    if duration < 30:
        os.remove(dest)
        return jsonify({
            'success': False,
            'error': f'Video is only {duration:.1f}s long. Minimum 30 seconds required.',
        }), 400

    file_size_mb = os.path.getsize(dest) / 1024 / 1024
    return jsonify({
        'success': True,
        'data': {
            'file_path': dest,
            'original_filename': file.filename,
            'duration': duration,
            'duration_formatted': _format_duration(duration),
            'file_size_mb': round(file_size_mb, 1),
        },
    })


# ── Start job ──────────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/start', methods=['POST'])
def start_job():
    data = request.get_json(force=True) or {}

    source_path = data.get('source_path', '').strip()
    original_filename = data.get('original_filename', 'video.mp4')
    num_clips = int(data.get('num_clips', 5))
    clip_duration = int(data.get('clip_duration', 30))
    enable_voiceover = bool(data.get('enable_voiceover', True))
    enable_music = bool(data.get('enable_music', False))
    enable_subtitles = bool(data.get('enable_subtitles', True))
    enable_watermark = bool(data.get('enable_watermark', True))
    voice_id = data.get('voice_id', 'hi-IN-SwaraNeural')
    music_id = data.get('music_id') or None
    original_vol = float(data.get('original_vol', 0.20))
    voiceover_vol = float(data.get('voiceover_vol', 1.00))
    music_vol = float(data.get('music_vol', 0.12))

    # Validate
    if not source_path:
        return jsonify({'success': False, 'error': 'source_path is required.'}), 400
    if not os.path.isfile(source_path):
        return jsonify({'success': False, 'error': 'Source video file not found.'}), 400
    if num_clips not in (5, 10, 15):
        return jsonify({'success': False, 'error': 'num_clips must be 5, 10, or 15.'}), 400
    if clip_duration not in (15, 30, 45, 60):
        return jsonify({'success': False, 'error': 'clip_duration must be 15, 30, 45, or 60.'}), 400

    # Create job record
    conn = get_connection()
    cur = conn.execute(
        '''INSERT INTO autoclipper_jobs
           (original_filename, source_path, num_clips, clip_duration,
            enable_voiceover, enable_music, enable_subtitles, enable_watermark,
            voice_id, music_id, original_vol, voiceover_vol, music_vol,
            status, status_message)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                   'pending', 'Job queued…')''',
        (original_filename, source_path, num_clips, clip_duration,
         int(enable_voiceover), int(enable_music),
         int(enable_subtitles), int(enable_watermark),
         voice_id, music_id, original_vol, voiceover_vol, music_vol),
    )
    conn.commit()
    job_id = cur.lastrowid
    conn.close()

    # Start background pipeline — capture app + config NOW while in request context
    from app.services.autoclipper_service import AutoClipperService
    from flask import current_app
    flask_app   = current_app._get_current_object()
    media_folder = current_app.config['MEDIA_FOLDER']
    gemini_key   = current_app.config.get('GEMINI_API_KEY', '')
    gemini_model = current_app.config.get('GEMINI_MODEL', 'gemini-1.5-flash')
    AutoClipperService().start_job(job_id, flask_app, media_folder, gemini_key, gemini_model)

    return jsonify({
        'success': True,
        'data': {'job_id': job_id},
    })


# ── Poll job status ────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/job/<int:job_id>')
def get_job(job_id):
    conn = get_connection()
    job_row = conn.execute(
        'SELECT * FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    if not job_row:
        conn.close()
        return jsonify({'success': False, 'error': 'Job not found.'}), 404

    job = dict(job_row)
    clips_rows = conn.execute(
        '''SELECT * FROM autoclipper_clips
           WHERE job_id = ? ORDER BY clip_index''', (job_id,)
    ).fetchall()
    conn.close()

    clips = []
    for c in clips_rows:
        cd = dict(c)
        # Build serving URLs for final clip + thumbnail
        if cd.get('final_clip_path') and os.path.isfile(cd['final_clip_path']):
            fn = os.path.basename(cd['final_clip_path'])
            cd['final_url'] = f'/api/autoclipper/output/{fn}'
            cd['download_url'] = f'/api/autoclipper/download/clip/{cd["id"]}'
        if cd.get('thumbnail_path') and os.path.isfile(cd['thumbnail_path']):
            cd['thumbnail_url'] = f'/api/autoclipper/output/{os.path.basename(cd["thumbnail_path"])}'
        clips.append(cd)

    return jsonify({
        'success': True,
        'data': {
            'job': job,
            'clips': clips,
            'clips_complete': sum(1 for c in clips if c['status'] == 'complete'),
            'clips_total': len(clips),
        },
    })


@autoclipper_bp.route('/api/autoclipper/jobs')
def list_jobs():
    conn = get_connection()
    rows = conn.execute(
        '''SELECT id, original_filename, num_clips, clip_duration,
                  status, progress, status_message, created_at
           FROM autoclipper_jobs ORDER BY created_at DESC LIMIT 20'''
    ).fetchall()
    conn.close()
    return jsonify({'success': True, 'data': rows_to_dicts(rows)})


# ── Serve media files ──────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/output/<path:filename>')
def serve_output(filename):
    """Serve any generated file from media/autoclipper/ tree."""
    base = _autoclipper_dir()
    # Security: walk the tree to find the file
    for root, dirs, files in os.walk(base):
        if filename in files:
            full_path = os.path.join(root, filename)
            mime = 'video/mp4' if filename.endswith('.mp4') else \
                   'image/jpeg' if filename.endswith('.jpg') else \
                   'application/octet-stream'
            return send_file(full_path, mimetype=mime)
    return jsonify({'success': False, 'error': 'File not found.'}), 404


# ── Download ───────────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/download/clip/<int:clip_id>')
def download_clip(clip_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT final_clip_path, clip_index FROM autoclipper_clips WHERE id = ?',
        (clip_id,)
    ).fetchone()
    conn.close()
    if not row or not row['final_clip_path']:
        return jsonify({'success': False, 'error': 'Clip not found.'}), 404
    path = row['final_clip_path']
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'File not on disk.'}), 404
    name = f'kaaldarshan_short_{row["clip_index"] + 1:02d}.mp4'
    return send_file(path, mimetype='video/mp4', as_attachment=True, download_name=name)


@autoclipper_bp.route('/api/autoclipper/download/all/<int:job_id>')
def download_all(job_id):
    conn = get_connection()
    rows = conn.execute(
        '''SELECT clip_index, final_clip_path, srt_path
           FROM autoclipper_clips
           WHERE job_id = ? AND status = 'complete'
           ORDER BY clip_index''', (job_id,)
    ).fetchall()
    conn.close()

    if not rows:
        return jsonify({'success': False, 'error': 'No completed clips to download.'}), 404

    zip_path = os.path.join(_autoclipper_dir(), f'job_{job_id}_shorts.zip')
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for row in rows:
            idx = row['clip_index'] + 1
            if row['final_clip_path'] and os.path.isfile(row['final_clip_path']):
                zf.write(row['final_clip_path'],
                         f'kaaldarshan_short_{idx:02d}.mp4')
            if row['srt_path'] and os.path.isfile(row['srt_path']):
                zf.write(row['srt_path'],
                         f'kaaldarshan_short_{idx:02d}.srt')

    return send_file(zip_path, mimetype='application/zip', as_attachment=True,
                     download_name=f'kaaldarshan_shorts_job{job_id}.zip')


# ── Delete job ─────────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/job/<int:job_id>', methods=['DELETE'])
def delete_job(job_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT status FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    if not row:
        conn.close()
        return jsonify({'success': False, 'error': 'Job not found.'}), 404
    if row['status'] in ('pending', 'detecting', 'transcribing', 'scoring', 'generating'):
        conn.close()
        return jsonify({
            'success': False,
            'error': 'Cannot delete a running job. Wait for it to complete or fail first.',
        }), 400

    # Delete output directory
    base = os.path.join(current_app.config['MEDIA_FOLDER'],
                        'autoclipper', f'job_{job_id}')
    if os.path.isdir(base):
        shutil.rmtree(base, ignore_errors=True)

    conn.execute('DELETE FROM autoclipper_clips WHERE job_id = ?', (job_id,))
    conn.execute('DELETE FROM autoclipper_jobs WHERE id = ?', (job_id,))
    conn.commit()
    conn.close()
    return jsonify({'success': True, 'message': f'Job {job_id} deleted.'})


# ── Cancel job ────────────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/job/<int:job_id>/cancel', methods=['POST'])
def cancel_job(job_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT status FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({'success': False, 'error': 'Job not found.'}), 404
    if row['status'] not in ('pending','detecting','transcribing','scoring','generating'):
        return jsonify({'success': False,
                        'error': f'Job is not running (status: {row["status"]}).'}), 400
    from app.services.autoclipper_service import AutoClipperService
    AutoClipperService().cancel_job(job_id)
    return jsonify({'success': True, 'message': 'Cancellation requested.'})


# ── Retry failed clip ──────────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/clip/<int:clip_id>/retry', methods=['POST'])
def retry_clip(clip_id):
    """Mark a failed clip as pending and re-trigger just that clip."""
    conn = get_connection()
    row = conn.execute(
        'SELECT * FROM autoclipper_clips WHERE id = ?', (clip_id,)
    ).fetchone()
    if not row:
        conn.close()
        return jsonify({'success': False, 'error': 'Clip not found.'}), 404
    if row['status'] != 'failed':
        conn.close()
        return jsonify({'success': False,
                        'error': f'Clip is not failed (status: {row["status"]}).'}), 400
    clip = dict(row)
    job_id = clip['job_id']

    # Get job info
    job_row = conn.execute(
        'SELECT * FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not job_row:
        return jsonify({'success': False, 'error': 'Parent job not found.'}), 404
    job = dict(job_row)

    # Reset clip status
    from app.database import get_connection as gc
    c2 = gc()
    c2.execute("UPDATE autoclipper_clips SET status='pending', score_reason='' WHERE id=?",
               (clip_id,))
    c2.execute("UPDATE autoclipper_jobs SET status='generating', "
               "status_message='Retrying clip…', updated_at=CURRENT_TIMESTAMP "
               "WHERE id=?", (job_id,))
    c2.commit()
    c2.close()

    # Re-run just this clip in a background thread
    from app.services.autoclipper_service import AutoClipperService
    svc = AutoClipperService()
    flask_app    = current_app._get_current_object()
    media_folder = current_app.config['MEDIA_FOLDER']
    gemini_key   = current_app.config.get('GEMINI_API_KEY', '')
    gemini_model = current_app.config.get('GEMINI_MODEL', '')

    import threading
    def _retry():
        import os
        with flask_app.app_context():
            try:
                base_dir  = os.path.join(media_folder, 'autoclipper', f'job_{job_id}')
                clips_dir = os.path.join(base_dir, 'clips')
                audio_dir = os.path.join(base_dir, 'audio')
                subs_dir  = os.path.join(base_dir, 'subs')
                final_dir = os.path.join(base_dir, 'final')
                for d in [clips_dir, audio_dir, subs_dir, final_dir]:
                    os.makedirs(d, exist_ok=True)
                highlight = {
                    'start_time':   clip['start_time'],
                    'end_time':     clip['end_time'],
                    'duration':     clip['duration'],
                    'score':        clip['score'],
                    'score_reason': 'retry',
                }
                gemini_svc = svc._make_gemini(gemini_key, gemini_model)
                svc._process_clip(
                    job_id=job_id, clip_id=clip_id,
                    clip_index=clip['clip_index'],
                    highlight=highlight,
                    source_path=job['source_path'],
                    clips_dir=clips_dir, audio_dir=audio_dir,
                    subs_dir=subs_dir, final_dir=final_dir,
                    enable_voiceover=bool(job['enable_voiceover']),
                    enable_music=bool(job['enable_music']),
                    enable_subtitles=bool(job['enable_subtitles']),
                    enable_watermark=bool(job['enable_watermark']),
                    voice_id=job['voice_id'] or 'hi-IN-SwaraNeural',
                    music_path=svc._resolve_music(job['music_id']),
                    orig_vol=float(job['original_vol']),
                    vo_vol=float(job['voiceover_vol']),
                    music_vol=float(job['music_vol']),
                    transcript_segments=[],
                    gemini_svc=gemini_svc,
                )
                from app.database import get_connection as _gc
                c3 = _gc()
                c3.execute("UPDATE autoclipper_jobs SET status='partial',"
                           "status_message='Retry complete.',updated_at=CURRENT_TIMESTAMP "
                           "WHERE id=?", (job_id,))
                c3.commit()
                c3.close()
            except Exception as e:
                from app.services.autoclipper_service import _set_clip
                _set_clip(clip_id, status='failed',
                          score_reason=f'Retry failed: {str(e)[:100]}')

    threading.Thread(target=_retry, daemon=True).start()
    return jsonify({'success': True, 'message': 'Retry started.'})


# ── Complete clipping (save to library) ───────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/job/<int:job_id>/complete', methods=['POST'])
def complete_job(job_id):
    """
    Verify all clips are done, save them to the assets table, mark job complete.
    """
    conn = get_connection()
    job_row = conn.execute(
        'SELECT * FROM autoclipper_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    if not job_row:
        conn.close()
        return jsonify({'success': False, 'error': 'Job not found.'}), 404

    clips_rows = conn.execute(
        'SELECT * FROM autoclipper_clips WHERE job_id = ? ORDER BY clip_index',
        (job_id,)
    ).fetchall()
    conn.close()

    clips = [dict(r) for r in clips_rows]

    # Check no clip is still processing
    running = [c for c in clips if c['status'] in ('pending', 'processing')]
    if running:
        return jsonify({
            'success': False,
            'error': f'{len(running)} clip(s) are still processing. '
                     'Wait for them to finish before completing.',
        }), 400

    # Collect successful clips
    good_clips = [
        c for c in clips
        if c['status'] == 'complete'
        and c.get('final_clip_path')
        and os.path.isfile(c['final_clip_path'])
    ]
    failed_clips = [c for c in clips if c['status'] == 'failed']

    if not good_clips:
        return jsonify({
            'success': False,
            'error': 'No successfully generated clips found. Nothing to save.',
        }), 400

    # Save to assets table (linked to a generic project record)
    saved = 0
    conn2 = get_connection()
    for clip in good_clips:
        try:
            fp   = clip['final_clip_path']
            fname = os.path.basename(fp)
            # Check if already saved
            exists = conn2.execute(
                "SELECT id FROM assets WHERE file_path=?", (fp,)
            ).fetchone()
            if not exists:
                conn2.execute(
                    "INSERT INTO assets (project_id, asset_type, file_path, file_name) "
                    "VALUES (NULL, 'autoclipper_short', ?, ?)",
                    (fp, fname),
                )
                saved += 1
        except Exception as e:
            logger.warning(f'Asset save failed for clip {clip["id"]}: {e}')

    # Mark job as finalized
    conn2.execute(
        "UPDATE autoclipper_jobs SET status='finalized', "
        "status_message=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (f'{len(good_clips)} clips saved to library.', job_id),
    )
    conn2.commit()
    conn2.close()

    return jsonify({
        'success': True,
        'data': {
            'saved_clips':  len(good_clips),
            'failed_clips': len(failed_clips),
            'message': (
                f'{len(good_clips)} clip(s) saved to your media library.'
                + (f' {len(failed_clips)} failed clip(s) were skipped.'
                   if failed_clips else '')
            ),
        },
    })


# ── Split-screen render ────────────────────────────────────────────────────

@autoclipper_bp.route('/api/splitscreen/render', methods=['POST'])
def splitscreen_render():
    """
    Render a split-screen vertical Short from two video files using FFmpeg.

    JSON body:
    {
      "top_path":    "/abs/path/top.mp4",
      "bottom_path": "/abs/path/bottom.mp4",
      "layout":      "50_50" | "60_40" | "70_30" | "pip",
      "top_start":   0.0,
      "bottom_start": 0.0,
      "duration":    30.0,
      "top_mute":    false,
      "bottom_mute": false,
      "audio_source": "top" | "bottom" | "both",
      "bg_color":    "black",
      "subtitle_text": "",
      "watermark":   true
    }
    """
    import threading
    data = request.get_json(force=True) or {}

    top_path    = data.get('top_path', '').strip()
    bottom_path = data.get('bottom_path', '').strip()
    layout      = data.get('layout', '50_50')
    top_start   = float(data.get('top_start', 0))
    bot_start   = float(data.get('bottom_start', 0))
    duration    = float(data.get('duration', 30))
    top_mute    = bool(data.get('top_mute', False))
    bot_mute    = bool(data.get('bottom_mute', False))
    audio_src   = data.get('audio_source', 'both')
    bg_color    = data.get('bg_color', 'black')
    watermark   = bool(data.get('watermark', True))

    if not top_path or not os.path.isfile(top_path):
        return jsonify({'success': False, 'error': 'Top video not found.'}), 400
    if not bottom_path or not os.path.isfile(bottom_path):
        return jsonify({'success': False, 'error': 'Bottom video not found.'}), 400
    if not _ffmpeg_available():
        return jsonify({'success': False, 'error': 'FFmpeg not available.'}), 400

    # Create job record
    conn = get_connection()
    cur = conn.execute(
        '''INSERT INTO editor_jobs
           (source_path, operation, params, status, progress, status_message)
           VALUES (?, 'splitscreen', ?, 'pending', 0, 'Queued…')''',
        (top_path, __import__('json').dumps(data)),
    )
    conn.commit()
    job_id = cur.lastrowid
    conn.close()

    # Start background render
    flask_app    = current_app._get_current_object()
    media_folder = current_app.config['MEDIA_FOLDER']

    def _render():
        with flask_app.app_context():
            from app.services.splitscreen_service import SplitScreenService
            SplitScreenService().render(
                job_id=job_id,
                top_path=top_path,
                bottom_path=bottom_path,
                layout=layout,
                top_start=top_start,
                bot_start=bot_start,
                duration=duration,
                top_mute=top_mute,
                bot_mute=bot_mute,
                audio_src=audio_src,
                bg_color=bg_color,
                watermark=watermark,
                output_dir=os.path.join(media_folder, 'output'),
            )
    threading.Thread(target=_render, daemon=True).start()

    return jsonify({'success': True, 'data': {'job_id': job_id}})


@autoclipper_bp.route('/api/splitscreen/job/<int:job_id>')
def splitscreen_job_status(job_id):
    """Poll split-screen render job status."""
    conn = get_connection()
    row = conn.execute(
        'SELECT * FROM editor_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({'success': False, 'error': 'Job not found.'}), 404
    d = dict(row)
    if d.get('output_path') and os.path.isfile(d['output_path']):
        d['output_url']      = f'/api/autoclipper/serve_output/{os.path.basename(d["output_path"])}'
        d['output_filename'] = os.path.basename(d['output_path'])
    return jsonify({'success': True, 'data': d})


@autoclipper_bp.route('/api/autoclipper/serve_output/<path:filename>')
def serve_any_output(filename):
    """Serve any file from media/output/ folder."""
    output_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'output')
    path = os.path.join(output_dir, filename)
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'File not found.'}), 404
    mime = 'video/mp4' if filename.endswith('.mp4') else 'application/octet-stream'
    return send_file(path, mimetype=mime)


# ── YouTube download endpoints ─────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/youtube/info', methods=['POST'])
def youtube_info():
    """Fetch YouTube video metadata without downloading."""
    data = request.get_json(force=True) or {}
    url  = data.get('url', '').strip()

    if not url:
        return jsonify({'success': False, 'error': 'URL is required.'}), 400

    from app.services.youtube_service import YouTubeService
    svc = YouTubeService()

    if not svc.is_youtube_url(url):
        return jsonify({
            'success': False,
            'error': 'This does not look like a YouTube URL. '
                     'Please paste a valid YouTube link.',
        }), 400

    info = svc.get_video_info(url)
    if info.get('error'):
        return jsonify({'success': False, 'error': info['error']}), 400

    return jsonify({'success': True, 'data': info})


@autoclipper_bp.route('/api/autoclipper/youtube/download', methods=['POST'])
def youtube_download():
    """
    Start YouTube download in background, return dl_id for polling.
    """
    data = request.get_json(force=True) or {}
    url  = data.get('url', '').strip()

    if not url:
        return jsonify({'success': False, 'error': 'URL is required.'}), 400

    from app.services.youtube_service import YouTubeService
    svc = YouTubeService()

    if not svc.is_youtube_url(url):
        return jsonify({'success': False, 'error': 'Invalid YouTube URL.'}), 400

    if not _ffmpeg_available():
        return jsonify({
            'success': False,
            'error': 'FFmpeg is required for downloading YouTube videos.',
        }), 400

    output_dir = _uploads_dir()
    dl_id      = svc.start_download(url, output_dir)

    return jsonify({'success': True, 'data': {'dl_id': dl_id}})


@autoclipper_bp.route('/api/autoclipper/youtube/progress/<dl_id>')
def youtube_download_progress(dl_id):
    """Poll background YouTube download progress."""
    from app.services.youtube_service import YouTubeService
    svc  = YouTubeService()
    prog = svc.get_progress(dl_id)

    if prog.get('status') == 'not_found':
        return jsonify({'success': False, 'error': 'Download not found.'}), 404

    response = {
        'success': True,
        'data': {
            'status':  prog['status'],
            'percent': prog.get('percent', 0),
            'speed':   prog.get('speed', ''),
            'eta':     prog.get('eta', ''),
            'error':   prog.get('error'),
        },
    }

    if prog['status'] == 'complete' and prog.get('result'):
        r          = prog['result']
        duration   = _probe_duration(r['file_path']) or r.get('duration', 0)
        response['data']['file'] = {
            'file_path':          r['file_path'],
            'original_filename':  r['filename'],
            'title':              r['title'],
            'duration':           duration,
            'duration_formatted': _format_duration(duration),
            'file_size_mb':       r['file_size_mb'],
        }
        # Cleanup in-memory state
        svc.cleanup(dl_id)

    return jsonify(response)


@autoclipper_bp.route('/api/autoclipper/download/subtitle/<int:clip_id>')
def download_subtitle(clip_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT srt_path, clip_index FROM autoclipper_clips WHERE id = ?',
        (clip_id,)
    ).fetchone()
    conn.close()
    if not row or not row['srt_path']:
        return jsonify({'success': False, 'error': 'No subtitle found for this clip.'}), 404
    path = row['srt_path']
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'Subtitle file missing from disk.'}), 404
    name = f'kaaldarshan_short_{row["clip_index"] + 1:02d}.srt'
    return send_file(path, mimetype='text/plain', as_attachment=True, download_name=name)


# ── Music list (reuse music_library) ───────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/music')
def music_list():
    conn = get_connection()
    rows = conn.execute(
        "SELECT id, name, category FROM music_library ORDER BY category, name"
    ).fetchall()
    conn.close()
    return jsonify({'success': True, 'data': rows_to_dicts(rows)})


# ── Voices (reuse Hindi TTS) ────────────────────────────────────────────────

@autoclipper_bp.route('/api/autoclipper/voices')
def voices():
    from app.services.hindi_tts_service import HindiTTSService
    return jsonify({'success': True, 'data': HindiTTSService().list_voices()})


# ── Utilities ──────────────────────────────────────────────────────────────

def _format_duration(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    if h:
        return f'{h}h {m}m {s}s'
    return f'{m}m {s}s'
