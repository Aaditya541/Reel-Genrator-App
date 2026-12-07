import os

# Base directory is the parent of this file (the app/ directory's parent = project root)
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Config:
    SECRET_KEY = os.environ.get('FLASK_SECRET_KEY', 'kaaldarshan-dev-secret-2024')
    GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
    GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'models/gemini-3.5-flash-lite')

    DATABASE_PATH = os.path.join(_BASE_DIR, 'data', 'kaaldarshan.db')
    MEDIA_FOLDER  = os.path.join(_BASE_DIR, 'media')

    # Music library – stored inside media/music/
    MUSIC_LIBRARY_FOLDER = os.path.join(_BASE_DIR, 'media', 'music')

    MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100 MB

    # TTS provider: 'edge' (online, free) or 'gtts' (fallback)
    TTS_PROVIDER = os.environ.get('TTS_PROVIDER', 'edge')
