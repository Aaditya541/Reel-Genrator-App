import os
import json
from flask import Blueprint, render_template, jsonify, request, current_app
from app.database import get_connection, rows_to_dicts

projects_bp = Blueprint('projects', __name__)


@projects_bp.route('/projects')
def projects_page():
    return render_template('projects.html')


@projects_bp.route('/api/projects')
def list_projects():
    try:
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 12))
        category = request.args.get('category', '').strip()
        language = request.args.get('language', '').strip()
        status = request.args.get('status', '').strip()

        offset = (page - 1) * per_page

        conditions = []
        params = []

        if category:
            conditions.append('category = ?')
            params.append(category)
        if language:
            conditions.append('language = ?')
            params.append(language)
        if status:
            conditions.append('status = ?')
            params.append(status)

        where_clause = ('WHERE ' + ' AND '.join(conditions)) if conditions else ''

        conn = get_connection()
        cursor = conn.cursor()

        total = cursor.execute(
            f'SELECT COUNT(*) FROM projects {where_clause}', params
        ).fetchone()[0]

        rows = cursor.execute(
            f'SELECT * FROM projects {where_clause} ORDER BY created_at DESC LIMIT ? OFFSET ?',
            params + [per_page, offset],
        ).fetchall()

        conn.close()

        pages = max(1, (total + per_page - 1) // per_page)

        return jsonify({
            'success': True,
            'data': {
                'projects': rows_to_dicts(rows),
                'total': total,
                'page': page,
                'pages': pages,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@projects_bp.route('/api/projects/<int:project_id>')
def get_project(project_id):
    try:
        conn = get_connection()
        cursor = conn.cursor()

        project_row = cursor.execute(
            'SELECT * FROM projects WHERE id = ?', (project_id,)
        ).fetchone()

        if not project_row:
            conn.close()
            return jsonify({'success': False, 'error': 'Project not found'}), 404

        scenes_rows = cursor.execute(
            'SELECT * FROM scenes WHERE project_id = ? ORDER BY scene_number', (project_id,)
        ).fetchall()

        assets_rows = cursor.execute(
            'SELECT * FROM assets WHERE project_id = ? ORDER BY created_at DESC', (project_id,)
        ).fetchall()

        seo_row = cursor.execute(
            'SELECT * FROM seo_data WHERE project_id = ? ORDER BY created_at DESC LIMIT 1',
            (project_id,),
        ).fetchone()

        conn.close()

        seo_dict = None
        if seo_row:
            seo_dict = dict(seo_row)
            # Deserialise JSON-encoded list fields
            for field in ('titles', 'hashtags', 'keywords'):
                if seo_dict.get(field):
                    try:
                        seo_dict[field] = json.loads(seo_dict[field])
                    except (json.JSONDecodeError, TypeError):
                        pass

        return jsonify({
            'success': True,
            'data': {
                'project': dict(project_row),
                'scenes': rows_to_dicts(scenes_rows),
                'assets': rows_to_dicts(assets_rows),
                'seo': seo_dict,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@projects_bp.route('/api/projects/<int:project_id>', methods=['DELETE'])
def delete_project(project_id):
    try:
        conn = get_connection()
        cursor = conn.cursor()

        # Collect file paths from assets before deletion
        asset_rows = cursor.execute(
            'SELECT file_path FROM assets WHERE project_id = ?', (project_id,)
        ).fetchall()

        # Delete from all tables
        cursor.execute('DELETE FROM scenes WHERE project_id = ?', (project_id,))
        cursor.execute('DELETE FROM assets WHERE project_id = ?', (project_id,))
        cursor.execute('DELETE FROM seo_data WHERE project_id = ?', (project_id,))
        cursor.execute('DELETE FROM projects WHERE id = ?', (project_id,))
        conn.commit()
        conn.close()

        # Remove files from disk (best effort)
        for row in asset_rows:
            file_path = row[0] if isinstance(row, tuple) else row['file_path']
            if file_path and os.path.isfile(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass

        return jsonify({'success': True, 'message': 'Project deleted'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
