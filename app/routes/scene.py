import json
from flask import Blueprint, render_template, jsonify, request, current_app
from app.database import get_connection, rows_to_dicts
from app.services.gemini_service import GeminiService

scene_bp = Blueprint('scene', __name__)


def _get_gemini():
    return GeminiService(
        api_key=current_app.config['GEMINI_API_KEY'],
        model_name=current_app.config['GEMINI_MODEL'],
    )


@scene_bp.route('/scene')
def scene_page():
    return render_template('scene.html')


@scene_bp.route('/api/scene/generate', methods=['POST'])
def generate_scenes():
    try:
        data = request.get_json(force=True) or {}
        story_text = data.get('story_text', '').strip()
        language = data.get('language', 'hi').strip()
        duration = data.get('duration', 60)
        project_id = data.get('project_id')

        if not story_text:
            return jsonify({'success': False, 'error': 'story_text is required'}), 400

        try:
            duration = int(duration)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'duration must be an integer'}), 400

        gemini = _get_gemini()
        result = gemini.generate_scenes(story_text, language, duration)
        scenes = result.get('scenes', [])

        conn = get_connection()
        cursor = conn.cursor()

        # Create a project record if no project_id was supplied
        if not project_id:
            cursor.execute(
                '''INSERT INTO projects (title, language, duration, story_text, status)
                   VALUES (?, ?, ?, ?, 'draft')''',
                ('Untitled Project', language, duration, story_text),
            )
            project_id = cursor.lastrowid

        # Persist scenes
        for scene in scenes:
            cursor.execute(
                '''INSERT INTO scenes (
                       project_id, scene_number, title, voiceover_script,
                       visual_description, image_prompt, video_animation_prompt,
                       camera_movement, background_music, sound_effects,
                       subtitle_text, duration_seconds
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    project_id,
                    scene.get('scene_number'),
                    scene.get('title', ''),
                    scene.get('voiceover_script', ''),
                    scene.get('visual_description', ''),
                    scene.get('image_prompt', ''),
                    scene.get('video_animation_prompt', ''),
                    scene.get('camera_movement', ''),
                    scene.get('background_music', ''),
                    scene.get('sound_effects', ''),
                    scene.get('subtitle_text', ''),
                    scene.get('duration_seconds', 0),
                ),
            )

        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'data': {
                'project_id': project_id,
                'scenes': scenes,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@scene_bp.route('/api/scene/project/<int:project_id>')
def get_project_scenes(project_id):
    try:
        conn = get_connection()
        cursor = conn.cursor()
        rows = cursor.execute(
            'SELECT * FROM scenes WHERE project_id = ? ORDER BY scene_number',
            (project_id,),
        ).fetchall()
        conn.close()
        return jsonify({'success': True, 'data': rows_to_dicts(rows)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
