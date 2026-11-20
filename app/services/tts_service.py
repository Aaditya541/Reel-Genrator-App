from gtts import gTTS
import os
import time


class TTSService:
    # Maps language codes used in the app to gTTS language codes
    LANG_MAP = {
        'hi': 'hi',
        'gu': 'gu',
        'en': 'en',
    }

    def generate(self, text, language='hi', speed=1.0, output_dir='media/audio', filename=None):
        """Generate an MP3 audio file from text using gTTS.

        Returns a dict with keys: audio_path, file_name, provider, note.
        """
        # Validate language
        lang_code = self.LANG_MAP.get(language, 'hi')

        # Ensure output directory exists
        os.makedirs(output_dir, exist_ok=True)

        # Generate filename if not provided
        if not filename:
            filename = f'{int(time.time())}.mp3'

        output_path = os.path.join(output_dir, filename)

        # gTTS does not support arbitrary speed; use slow=True when speed < 0.8
        slow = speed < 0.8

        tts = gTTS(text=text, lang=lang_code, slow=slow)
        tts.save(output_path)

        # Estimate duration: average speaking rate ~130 words/min normal, ~100 words/min slow
        word_count = len(text.split())
        wpm = 100 if slow else 130
        duration_estimate = round((word_count / wpm) * 60, 1)

        note = (
            'gTTS does not support gender selection. '
            'The voice is the default Google TTS voice for the selected language.'
        )

        return {
            'audio_path': os.path.abspath(output_path),
            'file_name': filename,
            'provider': 'gTTS',
            'duration_estimate': duration_estimate,
            'note': note,
        }
