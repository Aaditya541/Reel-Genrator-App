import os
import subprocess
import shutil
import time
from flask import Blueprint, render_template, jsonify, request, current_app
from app.services.gemini_service import GeminiService
from app.services.ffmpeg_service import FFmpegService

settings_bp = Blueprint('settings_bp', __name__)


def _get_gemini():
    return GeminiService(
        api_key=current_app.config['GEMINI_API_KEY'],
        model_name=current_app.config['GEMINI_MODEL'],
    )


@settings_bp.route('/settings')
def settings_page():
    return render_template('settings.html')


@settings_bp.route('/api/settings')
def get_settings():
    try:
        svc = FFmpegService()
        ffmpeg_available = svc.is_available()

        video_providers = [
            {
                'name': 'RunwayML',
                'configured': bool(current_app.config.get('RUNWAYML_API_KEY', '').strip()),
            },
            {
                'name': 'Stability Video',
                'configured': bool(current_app.config.get('STABILITY_VIDEO_API_KEY', '').strip()),
            },
            {
                'name': 'Pika Labs',
                'configured': bool(current_app.config.get('PIKA_API_KEY', '').strip()),
            },
        ]

        return jsonify({
            'success': True,
            'data': {
                'model': current_app.config['GEMINI_MODEL'],
                'tts_provider': 'gTTS',
                'ffmpeg_available': ffmpeg_available,
                'gemini_key_configured': bool(current_app.config.get('GEMINI_API_KEY', '').strip()),
                'video_providers': video_providers,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@settings_bp.route('/api/settings/test-gemini', methods=['POST'])
def test_gemini():
    try:
        start = time.time()
        gemini = _get_gemini()
        result = gemini.test_connection()
        latency_ms = result.get('latency_ms', int((time.time() - start) * 1000))

        return jsonify({
            'success': result['success'],
            'data': {
                'model': result.get('model', current_app.config['GEMINI_MODEL']),
                'response': result.get('response', ''),
                'latency_ms': latency_ms,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@settings_bp.route('/api/settings/ffmpeg-status')
def ffmpeg_status():
    try:
        svc = FFmpegService()
        available = svc.is_available()
        version = None

        if available:
            try:
                proc = subprocess.run(
                    ['ffmpeg', '-version'],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                # First line of output: "ffmpeg version X.Y.Z ..."
                first_line = proc.stdout.splitlines()[0] if proc.stdout else ''
                version = first_line.split('Copyright')[0].strip() if first_line else None
            except Exception:
                version = 'Available (version unknown)'

        return jsonify({'available': available, 'version': version})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
