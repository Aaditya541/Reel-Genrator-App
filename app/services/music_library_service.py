"""
music_library_service.py
========================
Manages the background music library stored in media/music/.

Music categories:
  Cinematic, Mystery, Suspense, Emotional, Devotional, Motivational, Documentary

IMPORTANT LICENSE NOTE
----------------------
This service manages music files YOU provide or upload.
No copyrighted music is bundled with this application.
Only use music that you own or that is licensed for your intended use
(e.g., Creative Commons, royalty-free, self-composed).
"""

import os
import subprocess
import logging
from app.database import get_connection, rows_to_dicts

logger = logging.getLogger(__name__)

VALID_CATEGORIES = [
    'Cinematic', 'Mystery', 'Suspense', 'Emotional',
    'Devotional', 'Motivational', 'Documentary',
]

VALID_EXTENSIONS = {'.mp3', '.wav', '.ogg', '.m4a'}


class MusicLibraryService:

    def __init__(self, library_root):
        """
        Parameters
        ----------
        library_root : str
            Absolute path to media/music/. Created if it does not exist.
        """
        self.library_root = library_root
        # Create one subfolder per category
        for cat in VALID_CATEGORIES:
            os.makedirs(os.path.join(library_root, cat), exist_ok=True)

    # ------------------------------------------------------------------
    # Read operations
    # ------------------------------------------------------------------

    def list_all(self):
        """Return all music entries from the database, grouped by category."""
        conn = get_connection()
        rows = conn.execute(
            'SELECT * FROM music_library ORDER BY category, name'
        ).fetchall()
        conn.close()
        items = rows_to_dicts(rows)

        # Also include an explicit "None" option
        grouped = {'None': [{'id': None, 'name': 'No Background Music', 'category': 'None', 'file_path': None}]}
        for item in items:
            cat = item.get('category', 'Other')
            grouped.setdefault(cat, []).append(item)
        return grouped

    def list_by_category(self, category):
        """Return music entries for a specific category."""
        conn = get_connection()
        rows = conn.execute(
            'SELECT * FROM music_library WHERE category = ? ORDER BY name',
            (category,),
        ).fetchall()
        conn.close()
        return rows_to_dicts(rows)

    def get_by_id(self, music_id):
        """Return a single music entry by ID."""
        conn = get_connection()
        row = conn.execute(
            'SELECT * FROM music_library WHERE id = ?', (music_id,)
        ).fetchone()
        conn.close()
        if row is None:
            return None
        return dict(row)

    # ------------------------------------------------------------------
    # Write operations
    # ------------------------------------------------------------------

    def register_file(self, file_path, name, category, is_user_uploaded=False):
        """Add a music file to the library database.

        The file must already exist on disk at file_path.
        """
        if not os.path.isfile(file_path):
            raise FileNotFoundError(f'Music file not found: {file_path}')

        ext = os.path.splitext(file_path)[1].lower()
        if ext not in VALID_EXTENSIONS:
            raise ValueError(f'Unsupported audio format: {ext}. Use mp3, wav, ogg, or m4a.')

        if category not in VALID_CATEGORIES:
            raise ValueError(f'Invalid category. Choose from: {", ".join(VALID_CATEGORIES)}')

        duration = self._get_duration(file_path)
        file_name = os.path.basename(file_path)

        conn = get_connection()
        cursor = conn.cursor()
        cursor.execute(
            '''INSERT INTO music_library (name, category, file_path, file_name, duration_seconds, is_user_uploaded)
               VALUES (?, ?, ?, ?, ?, ?)''',
            (name, category, file_path, file_name, duration, int(is_user_uploaded)),
        )
        conn.commit()
        music_id = cursor.lastrowid
        conn.close()
        return music_id

    def save_uploaded_file(self, file_storage, name, category):
        """Save a werkzeug FileStorage object to the music library.

        Parameters
        ----------
        file_storage : werkzeug.datastructures.FileStorage
        name : str  Display name for this track.
        category : str  One of VALID_CATEGORIES.

        Returns int music_id.
        """
        ext = os.path.splitext(file_storage.filename)[1].lower()
        if ext not in VALID_EXTENSIONS:
            raise ValueError(f'Unsupported format: {ext}')

        if category not in VALID_CATEGORIES:
            raise ValueError(f'Invalid category.')

        dest_dir = os.path.join(self.library_root, category)
        os.makedirs(dest_dir, exist_ok=True)

        # Sanitise filename
        safe_name = ''.join(c if c.isalnum() or c in '._- ' else '_'
                            for c in file_storage.filename)
        dest_path = os.path.join(dest_dir, safe_name)

        file_storage.save(dest_path)
        return self.register_file(dest_path, name, category, is_user_uploaded=True)

    def delete_music(self, music_id):
        """Remove a music entry from the DB (and optionally from disk if user-uploaded)."""
        entry = self.get_by_id(music_id)
        if not entry:
            return False

        conn = get_connection()
        conn.execute('DELETE FROM music_library WHERE id = ?', (music_id,))
        conn.commit()
        conn.close()

        # Only delete the file if it was user-uploaded (never delete bundled files)
        if entry.get('is_user_uploaded') and os.path.isfile(entry['file_path']):
            try:
                os.remove(entry['file_path'])
            except OSError as e:
                logger.warning(f'Could not delete music file {entry["file_path"]}: {e}')
        return True

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _get_duration(file_path):
        """Return duration of an audio file in seconds using ffprobe."""
        try:
            result = subprocess.run(
                [
                    'ffprobe', '-v', 'error',
                    '-show_entries', 'format=duration',
                    '-of', 'default=noprint_wrappers=1:nokey=1',
                    file_path,
                ],
                capture_output=True, text=True, timeout=10,
            )
            return float(result.stdout.strip())
        except Exception:
            return None
