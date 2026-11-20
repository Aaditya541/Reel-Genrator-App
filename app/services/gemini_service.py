import json
import time
import os
import re

# Use the current google-genai SDK. Fall back to the legacy google-generativeai
# if only that one is installed (older environments).
try:
    from google import genai as _genai_new
    _USE_NEW_SDK = True
except ImportError:
    import google.generativeai as genai  # noqa: F401 — legacy fallback
    _USE_NEW_SDK = False


class GeminiService:
    def __init__(self, api_key, model_name='gemini-1.5-flash'):
        self.api_key = api_key
        self.model_name = model_name
        self._client = None
        self._legacy_model = None

        if api_key:
            if _USE_NEW_SDK:
                self._client = _genai_new.Client(api_key=api_key)
            else:
                import google.generativeai as _legacy
                _legacy.configure(api_key=api_key)
                self._legacy_model = _legacy.GenerativeModel(model_name)

    # Keep a unified .model property so existing code paths still work
    @property
    def model(self):
        return self._legacy_model

    def _call_with_retry(self, prompt, max_retries=3):
        """Call Gemini with exponential back-off retry. Supports both SDKs."""
        if self._client is None and self._legacy_model is None:
            raise ValueError('Gemini API key not configured. Please set GEMINI_API_KEY in your .env file.')

        last_exception = None
        for attempt in range(max_retries):
            try:
                if _USE_NEW_SDK:
                    response = self._client.models.generate_content(
                        model=self.model_name,
                        contents=prompt,
                    )
                    text = response.text
                else:
                    response = self._legacy_model.generate_content(prompt)
                    text = response.text

                # Strip markdown code fences: ```json ... ``` or ``` ... ```
                text = re.sub(r'^```(?:json)?\s*', '', text.strip(), flags=re.MULTILINE)
                text = re.sub(r'\s*```$', '', text.strip(), flags=re.MULTILINE)
                return text.strip()

            except Exception as e:
                last_exception = e
                error_name = type(e).__name__

                # ResourceExhausted (429) → longer wait
                if 'ResourceExhausted' in error_name or '429' in str(e) or 'RESOURCE_EXHAUSTED' in str(e):
                    wait = (2 ** attempt) * 5
                else:
                    wait = (2 ** attempt) * 2

                if attempt < max_retries - 1:
                    time.sleep(wait)

        raise last_exception

    def _parse_json_response(self, text):
        """Parse JSON from a Gemini response string."""
        # First attempt: direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Second attempt: find the first { or [ and last } or ]
        start_brace = text.find('{')
        start_bracket = text.find('[')

        if start_brace == -1 and start_bracket == -1:
            raise ValueError(f'No JSON object found in Gemini response: {text[:200]}')

        # Choose the one that appears first
        if start_brace == -1:
            start = start_bracket
            end_char = ']'
        elif start_bracket == -1:
            start = start_brace
            end_char = '}'
        else:
            if start_brace < start_bracket:
                start = start_brace
                end_char = '}'
            else:
                start = start_bracket
                end_char = ']'

        end = text.rfind(end_char)
        if end == -1:
            raise ValueError(f'Malformed JSON in Gemini response: {text[:200]}')

        substring = text[start:end + 1]
        try:
            return json.loads(substring)
        except json.JSONDecodeError as exc:
            raise ValueError(f'Failed to parse JSON from Gemini response: {exc}. Raw: {text[:300]}')

    def generate_story(self, category, language, duration, custom_topic=None):
        """Generate a YouTube Shorts story and return parsed JSON dict."""
        custom_topic_instruction = f'Topic: {custom_topic}' if custom_topic else ''
        prompt = f'''Generate a {duration}-second YouTube Shorts story for the category "{category}" in {language} language.
The story should be engaging, cinematic, and suitable for kids and adults.
{custom_topic_instruction}

Return ONLY valid JSON in this exact format:
{{"title": "Story title here",
  "story": "Full story text here, written as a voiceover script",
  "hook": "First 3 seconds hook line",
  "moral": "Moral or key takeaway"}}'''
        text = self._call_with_retry(prompt)
        return self._parse_json_response(text)

    def generate_scenes(self, story_text, language, duration):
        """Divide a story into scenes and return parsed JSON dict."""
        if duration == 30:
            num_scenes = 3
            scene_durations = '10 seconds each'
        elif duration == 45:
            num_scenes = 3
            scene_durations = '15 seconds each'
        else:
            num_scenes = 4
            scene_durations = '15 seconds each'

        prompt = f'''Divide this story into {num_scenes} scenes for a {duration}-second YouTube Short. Each scene is {scene_durations}.
Story: {story_text}
Language: {language}

Return ONLY valid JSON with this structure:
{{
  "scenes": [
    {{"scene_number": 1,
      "title": "Scene title",
      "voiceover_script": "Exact words to speak",
      "visual_description": "What the viewer sees",
      "image_prompt": "Detailed cinematic image generation prompt, 9:16 vertical, photorealistic/cinematic style",
      "video_animation_prompt": "Animation/motion description for video generation",
      "camera_movement": "e.g. slow push in, pan left, drone aerial",
      "background_music": "Music style suggestion",
      "sound_effects": "Sound effects list",
      "subtitle_text": "On-screen text",
      "duration_seconds": 10}}
  ]
}}
Ensure character consistency across all scenes. All text in {language}.'''
        text = self._call_with_retry(prompt)
        return self._parse_json_response(text)

    def generate_image_prompt(self, scene_description, style):
        """Generate a detailed AI image prompt for a scene."""
        prompt = f'''Generate a highly detailed AI image generation prompt for this scene:
Scene: {scene_description}
Style: {style}
Aspect ratio: 9:16 vertical (portrait)

Return ONLY valid JSON:
{{
  "prompt": "Detailed positive prompt here",
  "negative_prompt": "Negative prompt elements to avoid",
  "style": "{style}",
  "dimensions": "1080x1920"
}}'''
        text = self._call_with_retry(prompt)
        return self._parse_json_response(text)

    def generate_seo(self, story_title, story_summary, language, category):
        """Generate YouTube SEO content and return parsed JSON dict."""
        prompt = f'''Generate YouTube SEO content for a Shorts video.
Title: {story_title}
Summary: {story_summary}
Language: {language}
Category: {category}

Return ONLY valid JSON:
{{"titles": ["Title option 1", "Title option 2", "Title option 3"],
  "description": "Full YouTube description 500-800 characters",
  "hashtags": ["#hashtag1", "#hashtag2", "#hashtag3", "#hashtag4", "#hashtag5",
               "#hashtag6", "#hashtag7", "#hashtag8", "#hashtag9", "#hashtag10",
               "#hashtag11", "#hashtag12", "#hashtag13", "#hashtag14", "#hashtag15",
               "#hashtag16", "#hashtag17", "#hashtag18", "#hashtag19", "#hashtag20"],
  "keywords": ["keyword1", "keyword2", "keyword3", "keyword4", "keyword5",
                "keyword6", "keyword7", "keyword8", "keyword9", "keyword10",
                "keyword11", "keyword12", "keyword13", "keyword14", "keyword15",
                "keyword16", "keyword17", "keyword18", "keyword19", "keyword20",
                "keyword21", "keyword22", "keyword23", "keyword24", "keyword25",
                "keyword26", "keyword27", "keyword28", "keyword29", "keyword30"],
  "thumbnail_prompt": "Detailed thumbnail image generation prompt",
  "pinned_comment": "Suggested pinned comment text"}}'''
        text = self._call_with_retry(prompt)
        return self._parse_json_response(text)

    def generate_hindi_voiceover_script(self, transcript_or_description, duration_seconds, style='cinematic'):
        """Generate a natural Hindi voiceover narration script for a video clip.

        Parameters
        ----------
        transcript_or_description : str
            Either the spoken transcript of the clip or a description of what happens in it.
        duration_seconds : float
            Duration of the clip in seconds (used to calibrate script length).
        style : str
            Narration style: 'cinematic', 'educational', 'energetic', 'devotional'.

        Returns a dict with keys: script, word_count, estimated_duration_seconds, style.
        """
        words_estimate = int(duration_seconds * 2.3)  # ~138 words/min Hindi speech
        prompt = f'''You are a professional Hindi YouTube Shorts narrator for the channel KAALDARSHAN.
Write a natural, engaging Hindi voiceover script for a {duration_seconds:.0f}-second video clip.

Clip content / transcript:
{transcript_or_description}

Narration style: {style}
Target word count: approximately {words_estimate} Hindi words.

Rules:
- Write ONLY in Hindi (Devanagari script). No English sentences.
- Use clear, simple, cinematic language suitable for all ages.
- Keep sentences short — ideal for text-to-speech.
- Do NOT include stage directions, [music], or scene notes.
- Do NOT number sentences.
- Output ONLY valid JSON:

{{
  "script": "पूरी हिंदी नैरेशन यहाँ लिखें।",
  "word_count": {words_estimate},
  "estimated_duration_seconds": {duration_seconds:.0f},
  "style": "{style}",
  "hook": "पहला वाक्य जो दर्शकों को बांधे।"
}}'''
        text = self._call_with_retry(prompt)
        return self._parse_json_response(text)

    def test_connection(self):
        """Test Gemini API connectivity. Returns dict with success, model, response."""
        if self._client is None and self._legacy_model is None:
            return {'success': False, 'model': self.model_name,
                    'response': 'API key not configured', 'error': 'GEMINI_API_KEY is not set'}

        start = time.time()
        try:
            if _USE_NEW_SDK:
                response = self._client.models.generate_content(
                    model=self.model_name, contents='Say hello in one word'
                )
            else:
                response = self._legacy_model.generate_content('Say hello in one word')
            latency_ms = int((time.time() - start) * 1000)
            return {
                'success': True,
                'model': self.model_name,
                'response': response.text.strip(),
                'latency_ms': latency_ms,
                'sdk': 'google-genai' if _USE_NEW_SDK else 'google-generativeai (legacy)',
            }
        except Exception as e:
            latency_ms = int((time.time() - start) * 1000)
            return {
                'success': False,
                'model': self.model_name,
                'response': str(e),
                'latency_ms': latency_ms,
                'error': str(e),
            }
