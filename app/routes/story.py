from flask import Blueprint, render_template, jsonify, request, current_app
from app.database import get_connection, rows_to_dicts
from app.services.gemini_service import GeminiService

story_bp = Blueprint('story', __name__)


def _get_gemini():
    return GeminiService(
        api_key=current_app.config['GEMINI_API_KEY'],
        model_name=current_app.config['GEMINI_MODEL'],
    )


@story_bp.route('/story')
def story_page():
    return render_template('story.html')


@story_bp.route('/api/story/generate', methods=['POST'])
def generate_story():
    try:
        data = request.get_json(force=True) or {}
        category = data.get('category', '').strip()
        language = data.get('language', '').strip()
        duration = data.get('duration')
        custom_topic = data.get('custom_topic', '').strip() or None

        if not category:
            return jsonify({'success': False, 'error': 'category is required'}), 400
        if not language:
            return jsonify({'success': False, 'error': 'language is required'}), 400
        if not duration:
            return jsonify({'success': False, 'error': 'duration is required'}), 400

        try:
            duration = int(duration)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'duration must be an integer'}), 400

        gemini = _get_gemini()
        result = gemini.generate_story(category, language, duration, custom_topic)

        title = result.get('title', 'Untitled Story')
        story_text = result.get('story', '')

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
            '''INSERT INTO projects (title, category, language, duration, story_text, status)
               VALUES (?, ?, ?, ?, ?, 'draft')''',
            (title, category, language, duration, story_text),
        )
        project_id = cursor.lastrowid
        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'data': {
                'project_id': project_id,
                'title': title,
                'story': story_text,
                'hook': result.get('hook', ''),
                'moral': result.get('moral', ''),
                'language': language,
                'category': category,
                'duration': duration,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@story_bp.route('/api/story/list')
def list_stories():
    try:
        conn = get_connection()
        cursor = conn.cursor()
        rows = cursor.execute(
            '''SELECT id, title, category, language, duration, status, created_at
               FROM projects
               ORDER BY created_at DESC
               LIMIT 10'''
        ).fetchall()
        conn.close()
        return jsonify({'success': True, 'data': rows_to_dicts(rows)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
