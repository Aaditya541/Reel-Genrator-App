"""
editor.py  (upgraded)
======================
Video Editor blueprint.

Existing routes kept intact:
  GET  /editor
  POST /api/editor/compose        (original compose pipeline)
  POST /api/editor/watermark
  GET  /api/editor/preview/<id>
  GET  /api/editor/status
  GET  /media/output/<filename>

New routes added:
  GET  /api/editor/library                   — scan media folder for all videos
  POST /api/editor/probe                     — get metadata for a video
  POST /api/editor/job/start                 — start background edit job
  GET  /api/editor/job/<id>                  — poll job status
  GET  /api/editor/jobs                      — list recent jobs
  GET  /api/editor/serve/<filename>          — serve any output file
  DELETE /api/editor/job/<id>                — delete job + output file
"""

import os
import subprocess
import shutil
import json
from flask import Blueprint, render_template, jsonify, request, current_app, send_file
from app.database import get_connection, rows_to_dicts
from app.services.ffmpeg_service import FFmpegService

editor_bp = Blueprint('editor', __name__)


def _ffmpeg():
    return FFmpegService()


def _editor_svc():
    from app.services.video_editor_service import VideoEditorService
    return VideoEditorService()


def _output_dir():
    return os.path.join(current_app.config['MEDIA_FOLDER'], 'output')


@editor_bp.route('/api/editor/resolve-url', methods=['POST'])
def resolve_serve_url():
    """
    Resolve a /api/editor/serve/<filename> or /api/autoclipper/output/<filename>
    or /api/autoclipper/serve_output/<filename> URL to its absolute disk path.
    Used by the autoclipper frontend to pass paths to the render APIs.
    """
    data     = request.get_json(force=True) or {}
    url      = data.get('url', '').strip()
    if not url:
        return jsonify({'success': False, 'error': 'url is required'}), 400

    media_root = current_app.config['MEDIA_FOLDER']
    filename   = url.split('/')[-1].split('?')[0]  # strip query string

    # Search in all known output locations
    search_dirs = [
        os.path.join(media_root, 'output'),
        os.path.join(media_root, 'autoclipper'),
        os.path.join(media_root, 'clips'),
        os.path.join(media_root, 'video'),
    ]

    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        for root, dirs, files in os.walk(d):
            if filename in files:
                full = os.path.join(root, filename)
                return jsonify({'success': True, 'path': full})

    return jsonify({'success': False, 'error': f'File not found: {filename}'}), 404


# ── Page ──────────────────────────────────────────────────────────────────

@editor_bp.route('/editor')
def editor_page():
    return render_template('editor.html')


# ── EXISTING ROUTES (unchanged) ───────────────────────────────────────────

@editor_bp.route('/api/editor/compose', methods=['POST'])
def compose_video():
    try:
        data        = request.get_json(force=True) or {}
        project_id  = data.get('project_id')
        clips       = data.get('clips', [])
        audio_path  = data.get('audio_path', '')
        subtitle_text = data.get('subtitle_text', '')
        watermark   = data.get('watermark', {})

        if not project_id:
            return jsonify({'success': False, 'error': 'project_id is required'}), 400
        if not clips:
            return jsonify({'success': False, 'error': 'clips list is required'}), 400

        svc = _ffmpeg()
        if not svc.is_available():
            return jsonify({'success': False,
                            'error': 'FFmpeg is not installed or not on PATH.'}), 400

        output_dir = _output_dir()
        result = svc.compose_video(
            project_id=project_id,
            clips=clips,
            audio_path=audio_path or None,
            subtitle_text=subtitle_text,
            watermark_settings=watermark,
            output_dir=output_dir,
        )

        if not result['success']:
            return jsonify({'success': False, 'error': result['error']}), 500

        output_path     = result['output_path']
        output_filename = os.path.basename(output_path)

        try:
            conn = get_connection()
            conn.execute(
                '''INSERT INTO assets (project_id, asset_type, file_path, file_name)
                   VALUES (?, 'video', ?, ?)''',
                (project_id, output_path, output_filename),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

        ffmpeg_cmd = svc.build_ffmpeg_preview_command(project_id, clips, audio_path, watermark)
        return jsonify({
            'success': True,
            'data': {
                'output_path': output_path,
                'output_url':  f'/media/output/{output_filename}',
                'ffmpeg_command': ffmpeg_cmd,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/watermark', methods=['POST'])
def apply_watermark():
    try:
        data       = request.get_json(force=True) or {}
        video_path = data.get('video_path', '').strip()
        watermark  = data.get('watermark', {})

        if not video_path:
            return jsonify({'success': False, 'error': 'video_path is required'}), 400
        if not os.path.isfile(video_path):
            return jsonify({'success': False, 'error': f'Video file not found: {video_path}'}), 404

        svc = _ffmpeg()
        if not svc.is_available():
            return jsonify({'success': False, 'error': 'FFmpeg is not installed'}), 400

        output_dir = _output_dir()
        os.makedirs(output_dir, exist_ok=True)
        base       = os.path.splitext(os.path.basename(video_path))[0]
        output_path = os.path.join(output_dir, f'{base}_watermarked.mp4')

        svc.add_watermark(
            video_path=video_path,
            output_path=output_path,
            text=watermark.get('text', 'KAALDARSHAN'),
            position=watermark.get('position', 'top-right'),
            opacity=float(watermark.get('opacity', 0.8)),
            fontsize=int(watermark.get('fontsize', 36)),
        )
        output_filename = os.path.basename(output_path)
        return jsonify({
            'success': True,
            'data': {
                'output_path': output_path,
                'output_url':  f'/media/output/{output_filename}',
            },
        })
    except subprocess.CalledProcessError as e:
        return jsonify({'success': False, 'error': e.stderr or str(e)}), 500
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/preview/<int:project_id>')
def preview_video(project_id):
    try:
        conn = get_connection()
        row  = conn.execute(
            '''SELECT file_path FROM assets
               WHERE project_id=? AND asset_type='video'
               ORDER BY created_at DESC LIMIT 1''',
            (project_id,),
        ).fetchone()
        conn.close()

        if not row:
            return jsonify({'success': False, 'error': 'No video found for this project'}), 404
        file_path = row['file_path']
        if not os.path.isfile(file_path):
            return jsonify({'success': False, 'error': 'Video file missing from disk'}), 404
        return send_file(file_path, mimetype='video/mp4')
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/status')
def editor_status():
    svc = _ffmpeg()
    return jsonify({'ffmpeg_available': svc.is_available()})


@editor_bp.route('/media/output/<path:filename>')
def serve_output(filename):
    output_dir = _output_dir()
    file_path  = os.path.join(output_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    return send_file(file_path)


# ── NEW ROUTES ─────────────────────────────────────────────────────────────

@editor_bp.route('/api/editor/library')
def media_library():
    """Scan all media folders and return list of existing video files."""
    try:
        svc    = _editor_svc()
        videos = svc.scan_media_library(current_app.config['MEDIA_FOLDER'])
        return jsonify({'success': True, 'data': videos, 'count': len(videos)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/probe', methods=['POST'])
def probe_video():
    """Return metadata for a video file path."""
    data = request.get_json(force=True) or {}
    path = data.get('path', '').strip()
    if not path:
        return jsonify({'success': False, 'error': 'path is required'}), 400
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': f'File not found: {path}'}), 404
    try:
        svc  = _editor_svc()
        info = svc.probe(path)
        return jsonify({'success': True, 'data': info})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/job/start', methods=['POST'])
def start_job():
    """Start a background video editing job."""
    data      = request.get_json(force=True) or {}
    path      = data.get('path', '').strip()
    operation = data.get('operation', '').strip()
    params    = data.get('params', {})

    if not path:
        return jsonify({'success': False, 'error': 'path is required'}), 400
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': f'Source file not found: {path}'}), 404
    if not operation:
        return jsonify({'success': False, 'error': 'operation is required'}), 400

    VALID_OPS = {'trim', 'ratio', 'rotate', 'speed', 'mute',
                 'extract_audio', 'watermark', 'compose'}
    if operation not in VALID_OPS:
        return jsonify({'success': False,
                        'error': f'Unknown operation. Valid: {", ".join(VALID_OPS)}'}), 400

    if not _ffmpeg().is_available():
        return jsonify({'success': False, 'error': 'FFmpeg is not installed'}), 400

    try:
        svc    = _editor_svc()
        output_dir = _output_dir()
        job_id = svc.start_job(path, operation, params, output_dir)
        return jsonify({'success': True, 'data': {'job_id': job_id}})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/job/<int:job_id>')
def get_job(job_id):
    """Poll status of a background edit job."""
    try:
        svc = _editor_svc()
        job = svc.get_job(job_id)
        if not job:
            return jsonify({'success': False, 'error': 'Job not found'}), 404
        return jsonify({'success': True, 'data': job})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/jobs')
def list_jobs():
    """List recent editor jobs."""
    try:
        svc  = _editor_svc()
        jobs = svc.list_jobs()
        return jsonify({'success': True, 'data': jobs})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/serve/<path:filename>')
def serve_edit_output(filename):
    """Serve any file from the output directory."""
    output_dir = _output_dir()
    file_path  = os.path.join(output_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    mime = 'video/mp4' if filename.endswith('.mp4') else \
           'audio/mpeg' if filename.endswith('.mp3') else \
           'application/octet-stream'
    return send_file(file_path, mimetype=mime, as_attachment=False)


@editor_bp.route('/api/editor/probe_serve')
def probe_serve():
    """Serve any video file by absolute path (security: media folder only)."""
    path = request.args.get('path', '').strip()
    if not path:
        return jsonify({'success': False, 'error': 'path required'}), 400
    # Security: file must be inside the configured media folder
    media_root = os.path.realpath(current_app.config['MEDIA_FOLDER'])
    real_path  = os.path.realpath(path)
    if not real_path.startswith(media_root):
        return jsonify({'success': False, 'error': 'Access denied'}), 403
    if not os.path.isfile(real_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    return send_file(real_path, mimetype='video/mp4')


@editor_bp.route('/api/editor/job/<int:job_id>', methods=['DELETE'])
def delete_job(job_id):
    """Delete a completed job and its output file."""
    try:
        conn = get_connection()
        row  = conn.execute(
            'SELECT status, output_path FROM editor_jobs WHERE id=?', (job_id,)
        ).fetchone()
        if not row:
            conn.close()
            return jsonify({'success': False, 'error': 'Job not found'}), 404
        if row['status'] == 'running':
            conn.close()
            return jsonify({'success': False,
                            'error': 'Cannot delete a running job'}), 400
        if row['output_path'] and os.path.isfile(row['output_path']):
            os.remove(row['output_path'])
        conn.execute('DELETE FROM editor_jobs WHERE id=?', (job_id,))
        conn.commit()
        conn.close()
        return jsonify({'success': True, 'message': f'Job {job_id} deleted.'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
