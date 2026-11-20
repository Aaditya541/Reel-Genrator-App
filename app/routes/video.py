import os
import time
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
                'error': f'File type not allowed. Allowed types: {", ".join(ALLOWED_EXTENSIONS)}',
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


@video_bp.route('/api/video/providers')
def video_providers():
    try:
        providers = [
            {
                'name': 'RunwayML',
                'configured': bool(os.environ.get('RUNWAYML_API_KEY', '').strip()),
                'description': 'Professional AI video generation (paid)',
            },
            {
                'name': 'Stability Video',
                'configured': bool(os.environ.get('STABILITY_VIDEO_API_KEY', '').strip()),
                'description': 'Stable Video Diffusion (paid)',
            },
            {
                'name': 'Pika Labs',
                'configured': bool(os.environ.get('PIKA_API_KEY', '').strip()),
                'description': 'AI video generation from images (paid)',
            },
        ]

        any_configured = any(p['configured'] for p in providers)

        return jsonify({
            'success': True,
            'data': {
                'providers': providers,
                'any_configured': any_configured,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@video_bp.route('/media/clips/<path:filename>')
def serve_clip(filename):
    clips_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'clips')
    file_path = os.path.join(clips_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    return send_file(file_path)
