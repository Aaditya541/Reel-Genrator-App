"""
hindi_tts_service.py
====================
Hindi Text-to-Speech service with two providers:

1. Edge-TTS (primary) — Microsoft's free online TTS.
   Requires internet. No API key needed. Supports high-quality Hindi voices.
   pip package: edge-tts

2. gTTS (fallback) — Google Text-to-Speech.
   Requires internet. No API key needed. Simpler quality.

Usage notes
-----------
- Edge-TTS is async internally; we wrap it in asyncio.run() for sync callers.
- Neither provider requires a paid subscription.
- Neither provider guarantees unlimited usage; both are rate-limited by their
  respective services. This is clearly documented in the returned metadata.
"""

import os
import time
import asyncio
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Available Hindi voices (Edge-TTS short names)
# These are confirmed available voices. Do NOT hard-code a voice that may not exist.
# ---------------------------------------------------------------------------
EDGE_TTS_HINDI_VOICES = [
    {
        'id': 'hi-IN-SwaraNeural',
        'name': 'Swara (Female, Natural)',
        'gender': 'female',
        'style': 'natural',
        'recommended': True,
    },
    {
        'id': 'hi-IN-MadhurNeural',
        'name': 'Madhur (Male, Natural)',
        'gender': 'male',
        'style': 'natural',
        'recommended': True,
    },
]

# Default voice when user has not selected one
DEFAULT_HINDI_VOICE = 'hi-IN-SwaraNeural'


class HindiTTSService:
    """Generate Hindi audio files from Devanagari text.

    Provider selection order:
    1. Try Edge-TTS (if edge_tts package is importable and internet is reachable).
    2. Fall back to gTTS.
    3. If both fail, raise RuntimeError with a clear message.
    """

    def list_voices(self):
        """Return list of available Hindi voices with metadata."""
        voices = list(EDGE_TTS_HINDI_VOICES)  # copy
        # Annotate with provider availability
        edge_available = self._edge_tts_available()
        for v in voices:
            v['provider'] = 'Edge-TTS'
            v['available'] = edge_available
        # Always add gTTS as a generic option
        voices.append({
            'id': 'gtts-hi',
            'name': 'Google TTS (Hindi, generic)',
            'gender': 'female',
            'style': 'generic',
            'provider': 'gTTS',
            'available': True,
            'recommended': False,
        })
        return voices

    # ------------------------------------------------------------------
    # Main generate() method
    # ------------------------------------------------------------------

    def generate(self, text, voice_id=None, speed=1.0, output_dir='media/audio', filename=None):
        """Generate an MP3 audio file from Hindi text.

        Parameters
        ----------
        text : str
            Hindi text in Devanagari script.
        voice_id : str, optional
            Edge-TTS voice short name (e.g. 'hi-IN-SwaraNeural') or 'gtts-hi'.
            Defaults to DEFAULT_HINDI_VOICE.
        speed : float
            Playback speed multiplier (0.5–2.0). Edge-TTS supports ±50%.
        output_dir : str
            Directory to save the MP3 file.
        filename : str, optional
            Output filename. Auto-generated if None.

        Returns
        -------
        dict with keys:
            audio_path, file_name, provider, voice_id, duration_estimate,
            note, word_timing (list of {word, start, end} if available else [])
        """
        if not text or not text.strip():
            raise ValueError('Text cannot be empty.')

        os.makedirs(output_dir, exist_ok=True)

        if not filename:
            filename = f'hindi_{int(time.time())}.mp3'
        output_path = os.path.join(output_dir, filename)

        voice_id = voice_id or DEFAULT_HINDI_VOICE

        # Choose provider based on voice_id
        if voice_id == 'gtts-hi':
            return self._generate_gtts(text, output_path, filename, speed)
        else:
            # Try Edge-TTS first, fall back to gTTS
            if self._edge_tts_available():
                try:
                    return self._generate_edge_tts(text, voice_id, speed, output_path, filename)
                except Exception as e:
                    logger.warning(f'Edge-TTS failed: {e}. Falling back to gTTS.')
                    return self._generate_gtts(text, output_path, filename, speed,
                                               fallback_note=f'Edge-TTS failed ({e}). Used gTTS fallback.')
            else:
                return self._generate_gtts(text, output_path, filename, speed,
                                           fallback_note='edge-tts package not installed. Used gTTS.')

    # ------------------------------------------------------------------
    # Edge-TTS provider
    # ------------------------------------------------------------------

    def _edge_tts_available(self):
        """Return True if edge_tts package is importable."""
        try:
            import edge_tts  # noqa: F401
            return True
        except ImportError:
            return False

    def _generate_edge_tts(self, text, voice_id, speed, output_path, filename):
        """Generate audio using Edge-TTS. Runs async internally."""
        import edge_tts

        # Edge-TTS rate is expressed as ±percentage or +0%
        # speed 1.0 → '+0%', 1.2 → '+20%', 0.8 → '-20%'
        rate_percent = int((speed - 1.0) * 100)
        rate_str = f'+{rate_percent}%' if rate_percent >= 0 else f'{rate_percent}%'

        word_boundaries = []

        async def _run():
            communicate = edge_tts.Communicate(text, voice_id, rate=rate_str)
            with open(output_path, 'wb') as f:
                async for chunk in communicate.stream():
                    if chunk['type'] == 'audio':
                        f.write(chunk['data'])
                    elif chunk['type'] == 'WordBoundary':
                        # offset and duration are in 100-nanosecond units
                        word_boundaries.append({
                            'word': chunk['text'],
                            'start': chunk['offset'] / 10_000_000,
                            'end': (chunk['offset'] + chunk['duration']) / 10_000_000,
                        })

        # Run the async coroutine from sync context
        try:
            loop = asyncio.get_event_loop()
            if loop.is_running():
                # If we're inside an already-running event loop (e.g. some frameworks),
                # create a new loop in a thread
                import concurrent.futures
                with concurrent.futures.ThreadPoolExecutor() as pool:
                    future = pool.submit(asyncio.run, _run())
                    future.result()
            else:
                loop.run_until_complete(_run())
        except RuntimeError:
            asyncio.run(_run())

        # Estimate duration from word boundaries or word count
        if word_boundaries:
            duration_estimate = round(word_boundaries[-1]['end'], 2)
        else:
            word_count = len(text.split())
            duration_estimate = round((word_count / 130) * 60, 1)

        return {
            'audio_path': os.path.abspath(output_path),
            'file_name': filename,
            'provider': 'Edge-TTS',
            'voice_id': voice_id,
            'duration_estimate': duration_estimate,
            'word_timing': word_boundaries,
            'note': (
                'Generated with Microsoft Edge-TTS (free online service). '
                'No API key required. Subject to Microsoft fair-use rate limits.'
            ),
        }

    # ------------------------------------------------------------------
    # gTTS fallback provider
    # ------------------------------------------------------------------

    def _generate_gtts(self, text, output_path, filename, speed, fallback_note=None):
        """Generate audio using gTTS (Google TTS) as fallback."""
        from gtts import gTTS

        slow = speed < 0.8
        tts = gTTS(text=text, lang='hi', slow=slow)
        tts.save(output_path)

        word_count = len(text.split())
        wpm = 100 if slow else 130
        duration_estimate = round((word_count / wpm) * 60, 1)

        note = (
            'Generated with gTTS (Google Text-to-Speech, free online service). '
            'Voice is the default Google TTS Hindi voice. '
            'Gender selection is not supported by gTTS.'
        )
        if fallback_note:
            note = fallback_note + ' ' + note

        return {
            'audio_path': os.path.abspath(output_path),
            'file_name': filename,
            'provider': 'gTTS',
            'voice_id': 'gtts-hi',
            'duration_estimate': duration_estimate,
            'word_timing': [],  # gTTS does not provide word-level timing
            'note': note,
        }
