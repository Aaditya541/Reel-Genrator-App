from flask import Flask, jsonify, render_template, request
from flask_cors import CORS
from dotenv import load_dotenv
import os


def create_app():
    load_dotenv()

    app = Flask(__name__)

    # Load config
    from app.config import Config
    app.config.from_object(Config)

    # CORS – allow all origins on API routes
    CORS(app, resources={r'/api/*': {'origins': '*'}})

    # Initialise database
    from app.database import init_db
    with app.app_context():
        init_db()

    # Ensure media subdirectories exist
    for subdir in ['audio', 'video', 'clips', 'output', 'images', 'subtitles',
                   'music/Cinematic', 'music/Mystery', 'music/Suspense',
                   'music/Emotional', 'music/Devotional', 'music/Motivational',
                   'music/Documentary', 'autoclipper/uploads']:
        os.makedirs(os.path.join(app.config['MEDIA_FOLDER'], subdir), exist_ok=True)

    # Register blueprints
    from app.routes.dashboard import dashboard_bp
    from app.routes.story import story_bp
    from app.routes.scene import scene_bp
    from app.routes.image_prompt import image_prompt_bp
    from app.routes.video import video_bp
    from app.routes.voice import voice_bp
    from app.routes.editor import editor_bp
    from app.routes.seo import seo_bp
    from app.routes.projects import projects_bp
    from app.routes.settings import settings_bp
    from app.routes.hindi_voiceover import hindi_voiceover_bp
    from app.routes.autoclipper import autoclipper_bp

    app.register_blueprint(dashboard_bp)
    app.register_blueprint(story_bp)
    app.register_blueprint(scene_bp)
    app.register_blueprint(image_prompt_bp)
    app.register_blueprint(video_bp)
    app.register_blueprint(voice_bp)
    app.register_blueprint(editor_bp)
    app.register_blueprint(seo_bp)
    app.register_blueprint(projects_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(hindi_voiceover_bp)
    app.register_blueprint(autoclipper_bp)

    # ── Error handlers ──────────────────────────────────────────────────────────

    @app.errorhandler(404)
    def not_found(e):
        if request.path.startswith('/api/'):
            return jsonify({'success': False, 'error': 'Endpoint not found'}), 404
        try:
            return render_template('404.html'), 404
        except Exception:
            return '<h1>404 – Page Not Found</h1>', 404

    @app.errorhandler(500)
    def server_error(e):
        if request.path.startswith('/api/'):
            return jsonify({'success': False, 'error': 'Internal server error'}), 500
        try:
            return render_template('500.html'), 500
        except Exception:
            return '<h1>500 – Internal Server Error</h1>', 500

    return app
