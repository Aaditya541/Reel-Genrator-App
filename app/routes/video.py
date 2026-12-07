"""
video.py
========
Video Generator page and clip upload endpoint.

NO PAID APIS ARE USED OR REQUIRED.
This page shows the status of free local tools only:
  - FFmpeg (local, open-source)
  - AI AutoClipper (local FFmpeg processing)
  - Clip upload for the Video Editor
"""

import os
import time
import shutil
from flask import Blueprint, render_template, jsonify, request, current_app, send_file
from werkzeug.utils import secure_filename

video_bp = Blueprint('video', __name__)

ALLOWED_EXTENSIONS = {'mp4', 'mov', 'avi', 'webm'}


def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


@video_bp.route('/video')
def video_page():
    return render_template('video.html')


@video_bp.route('/api/video/upload-clip', methods=['POST'])
def upload_clip():
    try:
        if 'clip' not in request.files:
            return jsonify({'success': False, 'error': 'No file part named "clip" in the request'}), 400

        file = request.files['clip']
        if file.filename == '':
            return jsonify({'success': False, 'error': 'No file selected'}), 400
        if not _allowed_file(file.filename):
            return jsonify({
                'success': False,
                'error': f'File type not allowed. Allowed: {", ".join(ALLOWED_EXTENSIONS)}',
            }), 400

        clips_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'clips')
        os.makedirs(clips_dir, exist_ok=True)

        safe_name = secure_filename(file.filename)
        timestamped_name = f'{int(time.time())}_{safe_name}'
        save_path = os.path.join(clips_dir, timestamped_name)
        file.save(save_path)

        return jsonify({
            'success': True,
            'data': {
                'filename': timestamped_name,
                'path': save_path,
                'url': f'/media/clips/{timestamped_name}',
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@video_bp.route('/api/video/tools-status')
def tools_status():
    """Return status of free local tools — no paid APIs."""
    ffmpeg_ok = shutil.which('ffmpeg') is not None
    ffprobe_ok = shutil.which('ffprobe') is not None

    # Check edge-tts
    try:
        import edge_tts  # noqa: F401
        edge_tts_ok = True
    except ImportError:
        edge_tts_ok = False

    # Check gtts
    try:
        from gtts import gTTS  # noqa: F401
        gtts_ok = True
    except ImportError:
        gtts_ok = False

    # Check faster-whisper (optional transcription)
    try:
        from faster_whisper import WhisperModel  # noqa: F401
        whisper_ok = True
    except ImportError:
        whisper_ok = False

    tools = [
        {
            'name': 'FFmpeg',
            'status': 'available' if ffmpeg_ok else 'missing',
            'description': 'Local video processing — required',
            'free': True,
            'install': 'https://ffmpeg.org/download.html' if not ffmpeg_ok else None,
        },
        {
            'name': 'FFprobe',
            'status': 'available' if ffprobe_ok else 'missing',
            'description': 'Video metadata reader — required',
            'free': True,
            'install': 'https://ffmpeg.org/download.html' if not ffprobe_ok else None,
        },
        {
            'name': 'Edge-TTS',
            'status': 'available' if edge_tts_ok else 'missing',
            'description': 'Free Hindi TTS — Microsoft (online)',
            'free': True,
            'install': 'pip install edge-tts' if not edge_tts_ok else None,
        },
        {
            'name': 'gTTS (fallback)',
            'status': 'available' if gtts_ok else 'missing',
            'description': 'Free Hindi TTS — Google (online)',
            'free': True,
            'install': 'pip install gTTS' if not gtts_ok else None,
        },
        {
            'name': 'faster-whisper',
            'status': 'available' if whisper_ok else 'not installed',
            'description': 'Local audio transcription — optional',
            'free': True,
            'install': 'pip install faster-whisper' if not whisper_ok else None,
        },
    ]

    all_required = ffmpeg_ok and ffprobe_ok
    return jsonify({
        'success': True,
        'data': {
            'tools': tools,
            'all_required_available': all_required,
            'message': (
                'All required tools are available. Ready to process videos.'
                if all_required else
                'FFmpeg is not installed. Please install it to use video features.'
            ),
        },
    })


# Keep old /api/video/providers endpoint redirecting to new one for compatibility
@video_bp.route('/api/video/providers')
def video_providers():
    """Legacy endpoint — returns free tools status (no paid providers)."""
    return tools_status()


@video_bp.route('/media/clips/<path:filename>')
def serve_clip(filename):
    clips_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'clips')
    file_path = os.path.join(clips_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    return send_file(file_path)
