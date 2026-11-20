import os
import subprocess
import shutil
from flask import Blueprint, render_template, jsonify, request, current_app, send_file
from app.database import get_connection, rows_to_dicts
from app.services.ffmpeg_service import FFmpegService

editor_bp = Blueprint('editor', __name__)


def _ffmpeg():
    return FFmpegService()


@editor_bp.route('/editor')
def editor_page():
    return render_template('editor.html')


@editor_bp.route('/api/editor/compose', methods=['POST'])
def compose_video():
    try:
        data = request.get_json(force=True) or {}
        project_id = data.get('project_id')
        clips = data.get('clips', [])
        audio_path = data.get('audio_path', '')
        subtitle_text = data.get('subtitle_text', '')
        watermark = data.get('watermark', {})

        if not project_id:
            return jsonify({'success': False, 'error': 'project_id is required'}), 400
        if not clips:
            return jsonify({'success': False, 'error': 'clips list is required'}), 400

        svc = _ffmpeg()
        if not svc.is_available():
            return jsonify({
                'success': False,
                'error': 'FFmpeg is not installed or not on PATH. Please install FFmpeg to use video composition.',
            }), 400

        output_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'output')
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

        output_path = result['output_path']
        output_filename = os.path.basename(output_path)

        # Save asset record
        try:
            conn = get_connection()
            cursor = conn.cursor()
            cursor.execute(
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
                'output_url': f'/media/output/{output_filename}',
                'ffmpeg_command': ffmpeg_cmd,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@editor_bp.route('/api/editor/watermark', methods=['POST'])
def apply_watermark():
    try:
        data = request.get_json(force=True) or {}
        video_path = data.get('video_path', '').strip()
        watermark = data.get('watermark', {})

        if not video_path:
            return jsonify({'success': False, 'error': 'video_path is required'}), 400
        if not os.path.isfile(video_path):
            return jsonify({'success': False, 'error': f'Video file not found: {video_path}'}), 404

        svc = _ffmpeg()
        if not svc.is_available():
            return jsonify({'success': False, 'error': 'FFmpeg is not installed or not on PATH'}), 400

        output_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'output')
        os.makedirs(output_dir, exist_ok=True)

        base = os.path.splitext(os.path.basename(video_path))[0]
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
                'output_url': f'/media/output/{output_filename}',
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
        cursor = conn.cursor()
        row = cursor.execute(
            '''SELECT file_path FROM assets
               WHERE project_id = ? AND asset_type = 'video'
               ORDER BY created_at DESC
               LIMIT 1''',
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
    output_dir = os.path.join(current_app.config['MEDIA_FOLDER'], 'output')
    file_path = os.path.join(output_dir, filename)
    if not os.path.isfile(file_path):
        return jsonify({'success': False, 'error': 'File not found'}), 404
    return send_file(file_path)
