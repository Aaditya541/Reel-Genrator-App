import sqlite3
import os

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def get_db_path():
    """Return absolute path to the SQLite database file."""
    return os.path.join(_BASE_DIR, 'data', 'kaaldarshan.db')


def get_connection():
    """Return a sqlite3 connection with row_factory set to sqlite3.Row."""
    db_path = get_db_path()
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create all tables if they don't exist."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.executescript('''
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            category TEXT,
            language TEXT,
            duration INTEGER,
            story_text TEXT,
            status TEXT DEFAULT 'draft',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS scenes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER REFERENCES projects(id),
            scene_number INTEGER,
            title TEXT,
            voiceover_script TEXT,
            visual_description TEXT,
            image_prompt TEXT,
            video_animation_prompt TEXT,
            camera_movement TEXT,
            background_music TEXT,
            sound_effects TEXT,
            subtitle_text TEXT,
            duration_seconds INTEGER,
            image_path TEXT,
            video_path TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER REFERENCES projects(id),
            asset_type TEXT,
            file_path TEXT,
            file_name TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS seo_data (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER REFERENCES projects(id),
            titles TEXT,
            description TEXT,
            hashtags TEXT,
            keywords TEXT,
            thumbnail_prompt TEXT,
            pinned_comment TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Hindi voiceover jobs: one row per Short clip being processed
        CREATE TABLE IF NOT EXISTS voiceover_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER REFERENCES projects(id),
            clip_index INTEGER DEFAULT 0,       -- which highlight clip (0-based)
            source_video_path TEXT,             -- path to the source clip
            hindi_script TEXT,                  -- Gemini-generated or user-edited script
            voice_name TEXT,                    -- Edge-TTS voice identifier
            voice_speed REAL DEFAULT 1.0,
            original_vol REAL DEFAULT 0.20,     -- volume of original video audio (0–1)
            voiceover_vol REAL DEFAULT 1.00,    -- volume of Hindi TTS audio (0–1)
            music_path TEXT,                    -- selected background music file path
            music_vol REAL DEFAULT 0.12,        -- background music volume (0–1)
            duck_music INTEGER DEFAULT 1,       -- 1 = auto-duck music during voiceover
            subtitle_font_size INTEGER DEFAULT 18,
            subtitle_color TEXT DEFAULT 'white',
            subtitle_position TEXT DEFAULT 'bottom',
            watermark_enabled INTEGER DEFAULT 1,
            watermark_position TEXT DEFAULT 'top-right',
            watermark_opacity REAL DEFAULT 0.8,
            tts_audio_path TEXT,                -- generated TTS audio file
            srt_path TEXT,                      -- generated SRT subtitle file
            output_path TEXT,                   -- final composed MP4
            status TEXT DEFAULT 'pending',      -- pending|generating_script|generating_voice|mixing|complete|failed
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Background music library entries
        CREATE TABLE IF NOT EXISTS music_library (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,     -- Cinematic|Mystery|Suspense|Emotional|Devotional|Motivational|Documentary
            file_path TEXT NOT NULL,
            file_name TEXT NOT NULL,
            duration_seconds REAL,
            is_user_uploaded INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- AutoClipper: one row per upload/job
        CREATE TABLE IF NOT EXISTS autoclipper_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_filename TEXT NOT NULL,
            source_path TEXT NOT NULL,
            video_duration REAL,
            num_clips INTEGER DEFAULT 5,
            clip_duration INTEGER DEFAULT 30,
            enable_voiceover INTEGER DEFAULT 1,
            enable_music INTEGER DEFAULT 0,
            enable_subtitles INTEGER DEFAULT 1,
            enable_watermark INTEGER DEFAULT 1,
            voice_id TEXT DEFAULT 'hi-IN-SwaraNeural',
            music_id INTEGER,
            original_vol REAL DEFAULT 0.20,
            voiceover_vol REAL DEFAULT 1.00,
            music_vol REAL DEFAULT 0.12,
            status TEXT DEFAULT 'pending',
            -- pending|detecting|transcribing|scoring|generating|complete|failed
            progress INTEGER DEFAULT 0,
            status_message TEXT DEFAULT '',
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- AutoClipper: one row per generated clip
        CREATE TABLE IF NOT EXISTS autoclipper_clips (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER REFERENCES autoclipper_jobs(id) ON DELETE CASCADE,
            clip_index INTEGER,
            start_time REAL,
            end_time REAL,
            duration REAL,
            score REAL DEFAULT 0,
            score_reason TEXT,
            raw_clip_path TEXT,
            final_clip_path TEXT,
            srt_path TEXT,
            voiceover_path TEXT,
            hindi_script TEXT,
            thumbnail_path TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        -- Video Editor render jobs
        CREATE TABLE IF NOT EXISTS editor_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_path TEXT NOT NULL,
            output_path TEXT,
            operation TEXT NOT NULL,
            params TEXT,
            status TEXT DEFAULT 'pending',
            progress INTEGER DEFAULT 0,
            status_message TEXT DEFAULT '',
            error_message TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    ''')

    conn.commit()
    conn.close()


def dict_from_row(row):
    """Convert a sqlite3.Row object to a plain dict."""
    if row is None:
        return None
    return dict(zip(row.keys(), tuple(row)))


def rows_to_dicts(rows):
    """Convert a list of sqlite3.Row objects to a list of dicts."""
    return [dict_from_row(r) for r in rows]
