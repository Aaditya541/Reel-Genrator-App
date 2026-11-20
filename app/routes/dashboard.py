from flask import Blueprint, render_template, jsonify
from app.database import get_connection, rows_to_dicts

dashboard_bp = Blueprint('dashboard', __name__)


@dashboard_bp.route('/')
def index():
    return render_template('dashboard.html')


@dashboard_bp.route('/api/dashboard/stats')
def stats():
    try:
        conn = get_connection()
        cursor = conn.cursor()

        total_projects = cursor.execute('SELECT COUNT(*) FROM projects').fetchone()[0]
        stories_generated = cursor.execute(
            "SELECT COUNT(*) FROM projects WHERE story_text IS NOT NULL AND story_text != ''"
        ).fetchone()[0]
        videos_created = cursor.execute(
            "SELECT COUNT(*) FROM assets WHERE asset_type = 'video'"
        ).fetchone()[0]
        voice_files = cursor.execute(
            "SELECT COUNT(*) FROM assets WHERE asset_type = 'audio'"
        ).fetchone()[0]

        recent_rows = cursor.execute(
            '''SELECT id, title, category, language, status, created_at
               FROM projects
               ORDER BY created_at DESC
               LIMIT 5'''
        ).fetchall()

        conn.close()

        return jsonify({
            'success': True,
            'data': {
                'total_projects': total_projects,
                'stories_generated': stories_generated,
                'videos_created': videos_created,
                'voice_files': voice_files,
                'recent_projects': rows_to_dicts(recent_rows),
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
