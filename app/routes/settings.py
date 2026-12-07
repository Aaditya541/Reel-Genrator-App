"""
settings.py
===========
Settings page and configuration API.

NO PAID APIS ARE USED OR REQUIRED.
Only free tools are shown here.
"""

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
        ffmpeg_ok = shutil.which('ffmpeg') is not None

        # TTS status
        try:
            import edge_tts  # noqa: F401
            tts_provider = 'Edge-TTS (free, online)'
            tts_available = True
        except ImportError:
            try:
                from gtts import gTTS  # noqa: F401
                tts_provider = 'gTTS (free, Google)'
                tts_available = True
            except ImportError:
                tts_provider = 'None installed'
                tts_available = False

        # faster-whisper
        try:
            from faster_whisper import WhisperModel  # noqa: F401
            whisper_available = True
        except ImportError:
            whisper_available = False

        free_tools = [
            {
                'name': 'FFmpeg',
                'available': ffmpeg_ok,
                'description': 'Local video processing',
                'free': True,
            },
            {
                'name': 'Edge-TTS',
                'available': tts_available,
                'description': 'Free Hindi TTS (Microsoft)',
                'free': True,
            },
            {
                'name': 'faster-whisper',
                'available': whisper_available,
                'description': 'Local transcription (optional)',
                'free': True,
            },
            {
                'name': 'Gemini API',
                'available': bool(current_app.config.get('GEMINI_API_KEY', '').strip()),
                'description': 'AI script generation (free tier)',
                'free': True,
            },
        ]

        return jsonify({
            'success': True,
            'data': {
                'model': current_app.config['GEMINI_MODEL'],
                'tts_provider': tts_provider,
                'ffmpeg_available': ffmpeg_ok,
                'gemini_key_configured': bool(
                    current_app.config.get('GEMINI_API_KEY', '').strip()
                ),
                'free_tools': free_tools,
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
                    capture_output=True, text=True, timeout=10,
                )
                first_line = proc.stdout.splitlines()[0] if proc.stdout else ''
                version = first_line.split('Copyright')[0].strip() or 'Available'
            except Exception:
                version = 'Available (version unknown)'
        return jsonify({'available': available, 'version': version})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
