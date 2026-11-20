import json
from flask import Blueprint, render_template, jsonify, request, current_app
from app.database import get_connection
from app.services.gemini_service import GeminiService

seo_bp = Blueprint('seo', __name__)


def _get_gemini():
    return GeminiService(
        api_key=current_app.config['GEMINI_API_KEY'],
        model_name=current_app.config['GEMINI_MODEL'],
    )


@seo_bp.route('/seo')
def seo_page():
    return render_template('seo.html')


@seo_bp.route('/api/seo/generate', methods=['POST'])
def generate_seo():
    try:
        data = request.get_json(force=True) or {}
        story_title = data.get('story_title', '').strip()
        story_summary = data.get('story_summary', '').strip()
        language = data.get('language', 'hi').strip()
        category = data.get('category', '').strip()
        project_id = data.get('project_id')

        if not story_title:
            return jsonify({'success': False, 'error': 'story_title is required'}), 400
        if not story_summary:
            return jsonify({'success': False, 'error': 'story_summary is required'}), 400

        gemini = _get_gemini()
        result = gemini.generate_seo(story_title, story_summary, language, category)

        titles = result.get('titles', [])
        description = result.get('description', '')
        hashtags = result.get('hashtags', [])
        keywords = result.get('keywords', [])
        thumbnail_prompt = result.get('thumbnail_prompt', '')
        pinned_comment = result.get('pinned_comment', '')

        # Persist to seo_data table
        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
            '''INSERT INTO seo_data (project_id, titles, description, hashtags, keywords, thumbnail_prompt, pinned_comment)
               VALUES (?, ?, ?, ?, ?, ?, ?)''',
            (
                project_id,
                json.dumps(titles, ensure_ascii=False),
                description,
                json.dumps(hashtags, ensure_ascii=False),
                json.dumps(keywords, ensure_ascii=False),
                thumbnail_prompt,
                pinned_comment,
            ),
        )
        conn.commit()
        conn.close()

        return jsonify({
            'success': True,
            'data': {
                'titles': titles,
                'description': description,
                'hashtags': hashtags,
                'keywords': keywords,
                'thumbnail_prompt': thumbnail_prompt,
                'pinned_comment': pinned_comment,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
