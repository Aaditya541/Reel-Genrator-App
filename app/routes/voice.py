import os
from flask import Blueprint, render_template, jsonify, request, current_app, send_file
from app.database import get_connection, rows_to_dicts
from app.services.tts_service import TTSService

voice_bp = Blueprint('voice', __name__)


@voice_bp.route('/voice')
def voice_page():
    return render_template('voice.html')


@voice_bp.route('/api/voice/generate', methods=['POST'])
def generate_voice():
    try:
        data = request.get_json(force=True) or {}
        text = data.get('text', '').strip()
        language = data.get('language', 'hi').strip()
        gender = data.get('gender', 'female')   # noted but not used by gTTS
        speed = float(data.get('speed', 1.0))
        project_id = data.get('project_id')

        if not text:
            return jsonify({'success': False, 'error': 'text is required'}), 400
        if len(text) > 2000:
            return jsonify({'success': False, 'error': 'text must be 2000 characters or fewer'}), 400

        valid_languages = {'hi', 'gu', 'en'}
        if language not in valid_languages:
            return jsonify({'success': False, 'error': f'language must be one of: {", ".join(valid_languages)}'}), 400

        audio_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'audio')
        tts = TTSService()
        result = tts.generate(text=text, language=language, speed=speed, output_dir=audio_dir)

        # Save asset record if project_id was given
        if project_id:
            try:
                conn = get_connection()
                cursor = conn.cursor()
                cursor.execute(
                    '''INSERT INTO assets (project_id, asset_type, file_path, file_name)
                       VALUES (?, 'audio', ?, ?)''',
                    (project_id, result['audio_path'], result['file_name']),
                )
                conn.commit()
                conn.close()
            except Exception:
                pass  # Non-fatal: asset record failure should not block the response

        return jsonify({
            'success': True,
            'data': {
                'audio_url': f'/api/voice/download/{result["file_name"]}',
                'duration_estimate': result.get('duration_estimate'),
                'file_path': result['audio_path'],
                'provider': result['provider'],
                'note': result['note'],
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@voice_bp.route('/api/voice/download/<path:filename>')
def download_voice(filename):
    audio_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'audio')
    file_path = os.path.join(audio_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'Audio file not found'}), 404
    return send_file(file_path, mimetype='audio/mpeg', as_attachment=False)


@voice_bp.route('/api/voice/list')
def list_voices():
    try:
        conn = get_connection()
        cursor = conn.cursor()
        rows = cursor.execute(
            '''SELECT * FROM assets
               WHERE asset_type = 'audio'
               ORDER BY created_at DESC
               LIMIT 20'''
        ).fetchall()
        conn.close()
        return jsonify({'success': True, 'data': rows_to_dicts(rows)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
