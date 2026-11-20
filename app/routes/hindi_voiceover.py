"""
hindi_voiceover.py
==================
Blueprint for the Hindi AI Voiceover feature.

Endpoints
---------
GET  /hindi-voiceover                     — Dashboard page
GET  /api/voiceover/voices                — List available Hindi voices
POST /api/voiceover/generate-script       — Gemini: generate Hindi narration script
POST /api/voiceover/generate-audio        — TTS: convert script to audio
GET  /api/voiceover/preview-audio/<fn>    — Stream audio for in-browser preview
POST /api/voiceover/compose               — Full pipeline: mix + subtitles + watermark → MP4
GET  /api/voiceover/status/<job_id>       — Poll job status
GET  /api/voiceover/download/<job_id>     — Download final MP4
GET  /api/voiceover/download-srt/<job_id> — Download SRT subtitle file
GET  /api/music/list                      — List music library
GET  /api/music/preview/<int:music_id>    — Stream music preview
POST /api/music/upload                    — Upload custom music
DELETE /api/music/<int:music_id>          — Remove music entry
"""

import os
import time
import logging
from flask import (
    Blueprint, render_template, jsonify, request,
    current_app, send_file,
)
from app.database import get_connection, rows_to_dicts
from app.services.hindi_tts_service import HindiTTSService
from app.services.audio_mixer_service import AudioMixerService
from app.services.music_library_service import MusicLibraryService

logger = logging.getLogger(__name__)
hindi_voiceover_bp = Blueprint('hindi_voiceover', __name__)


# ── Helpers ────────────────────────────────────────────────────────────────

def _gemini():
    from app.services.gemini_service import GeminiService
    return GeminiService(
        api_key=current_app.config.get('GEMINI_API_KEY', ''),
        model_name=current_app.config.get('GEMINI_MODEL', 'gemini-1.5-flash'),
    )


def _music_svc():
    return MusicLibraryService(current_app.config['MUSIC_LIBRARY_FOLDER'])


def _audio_dir():
    return os.path.join(current_app.config['MEDIA_FOLDER'], 'audio')


def _output_dir():
    return os.path.join(current_app.config['MEDIA_FOLDER'], 'output')


def _subtitles_dir():
    return os.path.join(current_app.config['MEDIA_FOLDER'], 'subtitles')


def _update_job(job_id, **fields):
    """Update voiceover_jobs fields by id."""
    if not fields:
        return
    set_clause = ', '.join(f'{k} = ?' for k in fields)
    values = list(fields.values()) + [job_id]
    conn = get_connection()
    conn.execute(
        f'UPDATE voiceover_jobs SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
        values,
    )
    conn.commit()
    conn.close()


# ── Page route ─────────────────────────────────────────────────────────────

@hindi_voiceover_bp.route('/hindi-voiceover')
def hindi_voiceover_page():
    return render_template('hindi_voiceover.html', active_page='hindi_voiceover')


# ── Voices ─────────────────────────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/voiceover/voices')
def list_voices():
    """Return available Hindi TTS voices."""
    svc = HindiTTSService()
    voices = svc.list_voices()
    return jsonify({'success': True, 'data': voices})


# ── Script generation ──────────────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/voiceover/generate-script', methods=['POST'])
def generate_script():
    """Use Gemini to write a Hindi narration script for a clip."""
    data = request.get_json(force=True) or {}
    clip_description = data.get('clip_description', '').strip()
    duration_seconds = float(data.get('duration_seconds', 30))
    style = data.get('style', 'cinematic')
    project_id = data.get('project_id')

    if not clip_description:
        return jsonify({'success': False, 'error': 'clip_description is required'}), 400

    api_key = current_app.config.get('GEMINI_API_KEY', '')
    if not api_key:
        return jsonify({
            'success': False,
            'error': 'GEMINI_API_KEY is not configured. Please add it to your .env file.',
            'hint': 'Get a free API key at https://aistudio.google.com/',
        }), 400

    try:
        result = _gemini().generate_hindi_voiceover_script(
            transcript_or_description=clip_description,
            duration_seconds=duration_seconds,
            style=style,
        )
        return jsonify({'success': True, 'data': result})
    except Exception as e:
        logger.error(f'Script generation error: {e}')
        # Distinguish Gemini quota errors
        if '429' in str(e) or 'ResourceExhausted' in str(e):
            return jsonify({
                'success': False,
                'error': 'Gemini API free-tier quota exceeded. Please wait a minute and try again.',
                'quota_exceeded': True,
            }), 429
        return jsonify({'success': False, 'error': str(e)}), 500


# ── Audio generation ───────────────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/voiceover/generate-audio', methods=['POST'])
def generate_audio():
    """Convert Hindi script to MP3 using Edge-TTS or gTTS."""
    data = request.get_json(force=True) or {}
    text = data.get('text', '').strip()
    voice_id = data.get('voice_id') or None
    speed = float(data.get('speed', 1.0))
    project_id = data.get('project_id')
    job_id = data.get('job_id')

    if not text:
        return jsonify({'success': False, 'error': 'text is required'}), 400
    if len(text) > 5000:
        return jsonify({'success': False, 'error': 'text must be 5000 characters or fewer'}), 400

    # Clamp speed
    speed = max(0.5, min(2.0, speed))

    audio_dir = _audio_dir()
    os.makedirs(audio_dir, exist_ok=True)
    filename = f'hindi_vo_{int(time.time())}.mp3'

    svc = HindiTTSService()
    try:
        result = svc.generate(
            text=text,
            voice_id=voice_id,
            speed=speed,
            output_dir=audio_dir,
            filename=filename,
        )
    except Exception as e:
        logger.error(f'TTS generation error: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500

    # Save asset record
    if project_id:
        try:
            conn = get_connection()
            conn.execute(
                '''INSERT INTO assets (project_id, asset_type, file_path, file_name)
                   VALUES (?, 'audio', ?, ?)''',
                (project_id, result['audio_path'], result['file_name']),
            )
            conn.commit()
            conn.close()
        except Exception:
            pass

    # Update job record if provided
    if job_id:
        _update_job(job_id, tts_audio_path=result['audio_path'])

    return jsonify({
        'success': True,
        'data': {
            'audio_url': f'/api/voiceover/preview-audio/{result["file_name"]}',
            'file_name': result['file_name'],
            'audio_path': result['audio_path'],
            'provider': result['provider'],
            'voice_id': result['voice_id'],
            'duration_estimate': result.get('duration_estimate'),
            'word_timing': result.get('word_timing', []),
            'note': result.get('note'),
        },
    })


@hindi_voiceover_bp.route('/api/voiceover/preview-audio/<path:filename>')
def preview_audio(filename):
    """Stream audio file for in-browser preview."""
    audio_dir = _audio_dir()
    file_path = os.path.join(audio_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'Audio file not found'}), 404
    return send_file(file_path, mimetype='audio/mpeg', as_attachment=False)


# ── Full composition pipeline ───────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/voiceover/compose', methods=['POST'])
def compose_short():
    """Full pipeline: source clip + voiceover + music → final MP4 Short.

    Expected JSON body:
    {
      "project_id": 1,
      "source_clip_path": "/abs/path/to/clip.mp4",
      "voiceover_audio_path": "/abs/path/to/hindi_vo.mp3",
      "music_id": 3,              // null for no music
      "original_vol": 0.20,
      "voiceover_vol": 1.00,
      "music_vol": 0.12,
      "duck_music": true,
      "word_timing": [...],       // from generate-audio response (optional)
      "hindi_script": "...",      // used to build SRT if no word_timing
      "duration_seconds": 30,
      "subtitle_style": {
        "font_size": 18, "color": "white", "position": "bottom",
        "outline": 2, "shadow": 1
      },
      "watermark_text": "KAALDARSHAN",
      "watermark_position": "top-right",
      "watermark_opacity": 0.8,
      "watermark_fontsize": 36
    }
    """
    data = request.get_json(force=True) or {}
    project_id = data.get('project_id')
    source_path = data.get('source_clip_path', '').strip()
    voiceover_path = data.get('voiceover_audio_path', '').strip()
    music_id = data.get('music_id')
    original_vol = float(data.get('original_vol', 0.20))
    voiceover_vol = float(data.get('voiceover_vol', 1.00))
    music_vol = float(data.get('music_vol', 0.12))
    duck_music = bool(data.get('duck_music', True))
    word_timing = data.get('word_timing', [])
    hindi_script = data.get('hindi_script', '').strip()
    duration_seconds = float(data.get('duration_seconds', 30))
    subtitle_style = data.get('subtitle_style', {})
    wm_text = data.get('watermark_text', 'KAALDARSHAN')
    wm_pos = data.get('watermark_position', 'top-right')
    wm_opacity = float(data.get('watermark_opacity', 0.8))
    wm_fontsize = int(data.get('watermark_fontsize', 36))
    watermark_enabled = bool(data.get('watermark_enabled', True))

    # Validate required fields
    if not source_path:
        return jsonify({'success': False, 'error': 'source_clip_path is required'}), 400
    if not os.path.isfile(source_path):
        return jsonify({'success': False, 'error': f'Source clip not found: {source_path}'}), 400
    if not voiceover_path:
        return jsonify({'success': False, 'error': 'voiceover_audio_path is required'}), 400
    if not os.path.isfile(voiceover_path):
        return jsonify({'success': False, 'error': f'Voiceover audio not found: {voiceover_path}'}), 400

    # Resolve music path
    music_path = None
    if music_id:
        entry = _music_svc().get_by_id(music_id)
        if entry and entry.get('file_path') and os.path.isfile(entry['file_path']):
            music_path = entry['file_path']
        else:
            logger.warning(f'Music ID {music_id} not found or file missing. Proceeding without music.')

    # Create a job record
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        '''INSERT INTO voiceover_jobs
           (project_id, source_video_path, hindi_script, music_path,
            original_vol, voiceover_vol, music_vol, duck_music,
            watermark_enabled, watermark_position, watermark_opacity,
            subtitle_font_size, subtitle_color, subtitle_position,
            status)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'mixing')''',
        (
            project_id, source_path, hindi_script, music_path,
            original_vol, voiceover_vol, music_vol, int(duck_music),
            int(watermark_enabled), wm_pos, wm_opacity,
            subtitle_style.get('font_size', 18),
            subtitle_style.get('color', 'white'),
            subtitle_style.get('position', 'bottom'),
        ),
    )
    conn.commit()
    job_id = cursor.lastrowid
    conn.close()

    # ── Build SRT ──────────────────────────────────────────────────────────
    subs_dir = _subtitles_dir()
    os.makedirs(subs_dir, exist_ok=True)
    srt_path = os.path.join(subs_dir, f'job_{job_id}.srt')

    mixer = AudioMixerService()
    if word_timing:
        mixer.generate_srt_from_word_timing(word_timing, srt_path)
    elif hindi_script:
        mixer.generate_srt_from_text(hindi_script, duration_seconds, srt_path)
    else:
        srt_path = None  # No subtitles

    # ── Compose ────────────────────────────────────────────────────────────
    out_dir = _output_dir()
    os.makedirs(out_dir, exist_ok=True)
    output_filename = f'short_job{job_id}_{int(time.time())}.mp4'
    output_path = os.path.join(out_dir, output_filename)

    result = mixer.mix_and_compose(
        source_clip_path=source_path,
        voiceover_path=voiceover_path,
        output_path=output_path,
        music_path=music_path,
        original_vol=original_vol,
        voiceover_vol=voiceover_vol,
        music_vol=music_vol,
        duck_music=duck_music,
        subtitle_path=srt_path,
        subtitle_style=subtitle_style,
        watermark_text=wm_text if watermark_enabled else '',
        watermark_position=wm_pos,
        watermark_opacity=wm_opacity,
        watermark_fontsize=wm_fontsize,
    )

    if result['success']:
        _update_job(job_id,
                    status='complete',
                    output_path=output_path,
                    srt_path=srt_path or '',
                    tts_audio_path=voiceover_path)
        # Save asset record
        if project_id:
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

        return jsonify({
            'success': True,
            'data': {
                'job_id': job_id,
                'output_url': f'/media/output/{output_filename}',
                'output_path': output_path,
                'srt_path': srt_path,
                'download_url': f'/api/voiceover/download/{job_id}',
                'download_srt_url': f'/api/voiceover/download-srt/{job_id}',
            },
        })
    else:
        _update_job(job_id, status='failed', error_message=result['error'])
        return jsonify({'success': False, 'error': result['error']}), 500


# ── Status & Download ───────────────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/voiceover/status/<int:job_id>')
def job_status(job_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT * FROM voiceover_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not row:
        return jsonify({'success': False, 'error': 'Job not found'}), 404
    job = dict(row)
    output_filename = os.path.basename(job.get('output_path') or '')
    return jsonify({
        'success': True,
        'data': {
            'job_id': job_id,
            'status': job['status'],
            'error_message': job.get('error_message'),
            'output_url': f'/media/output/{output_filename}' if output_filename else None,
        },
    })


@hindi_voiceover_bp.route('/api/voiceover/download/<int:job_id>')
def download_short(job_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT output_path FROM voiceover_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not row or not row['output_path']:
        return jsonify({'success': False, 'error': 'Job output not found'}), 404
    path = row['output_path']
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'Output file missing from disk'}), 404
    return send_file(path, mimetype='video/mp4', as_attachment=True,
                     download_name=os.path.basename(path))


@hindi_voiceover_bp.route('/api/voiceover/download-srt/<int:job_id>')
def download_srt(job_id):
    conn = get_connection()
    row = conn.execute(
        'SELECT srt_path FROM voiceover_jobs WHERE id = ?', (job_id,)
    ).fetchone()
    conn.close()
    if not row or not row['srt_path']:
        return jsonify({'success': False, 'error': 'SRT not found for this job'}), 404
    path = row['srt_path']
    if not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'SRT file missing from disk'}), 404
    return send_file(path, mimetype='text/plain', as_attachment=True,
                     download_name=os.path.basename(path))


# ── Music library endpoints ─────────────────────────────────────────────────

@hindi_voiceover_bp.route('/api/music/list')
def music_list():
    svc = _music_svc()
    grouped = svc.list_all()
    return jsonify({'success': True, 'data': grouped})


@hindi_voiceover_bp.route('/api/music/preview/<int:music_id>')
def music_preview(music_id):
    entry = _music_svc().get_by_id(music_id)
    if not entry:
        return jsonify({'success': False, 'error': 'Music not found'}), 404
    path = entry.get('file_path')
    if not path or not os.path.isfile(path):
        return jsonify({'success': False, 'error': 'Music file not on disk'}), 404

    ext = os.path.splitext(path)[1].lower()
    mime = 'audio/mpeg' if ext == '.mp3' else 'audio/wav' if ext == '.wav' else 'audio/ogg'
    return send_file(path, mimetype=mime, as_attachment=False)


@hindi_voiceover_bp.route('/api/music/upload', methods=['POST'])
def upload_music():
    name = request.form.get('name', '').strip()
    category = request.form.get('category', '').strip()
    file = request.files.get('file')

    if not name:
        return jsonify({'success': False, 'error': 'name is required'}), 400
    if not category:
        return jsonify({'success': False, 'error': 'category is required'}), 400
    if not file or not file.filename:
        return jsonify({'success': False, 'error': 'file is required'}), 400

    try:
        svc = _music_svc()
        music_id = svc.save_uploaded_file(file, name, category)
        entry = svc.get_by_id(music_id)
        return jsonify({'success': True, 'data': entry})
    except (ValueError, FileNotFoundError) as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.error(f'Music upload error: {e}')
        return jsonify({'success': False, 'error': str(e)}), 500


@hindi_voiceover_bp.route('/api/music/<int:music_id>', methods=['DELETE'])
def delete_music(music_id):
    try:
        deleted = _music_svc().delete_music(music_id)
        if not deleted:
            return jsonify({'success': False, 'error': 'Music entry not found'}), 404
        return jsonify({'success': True, 'message': f'Music {music_id} deleted.'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
