from flask import Blueprint, render_template, jsonify, request, current_app
from app.services.gemini_service import GeminiService

image_prompt_bp = Blueprint('image_prompt', __name__)

VALID_STYLES = {
    'cinematic_realistic',
    '3d_animated',
    'devotional',
    'historical',
    'fantasy',
    'science_documentary',
}


def _get_gemini():
    return GeminiService(
        api_key=current_app.config['GEMINI_API_KEY'],
        model_name=current_app.config['GEMINI_MODEL'],
    )


@image_prompt_bp.route('/image-prompts')
def image_prompts_page():
    return render_template('image_prompt.html')


@image_prompt_bp.route('/api/image-prompt/generate', methods=['POST'])
def generate_image_prompt():
    try:
        data = request.get_json(force=True) or {}
        scene_description = data.get('scene_description', '').strip()
        style = data.get('style', 'cinematic_realistic').strip()
        aspect_ratio = data.get('aspect_ratio', '9:16')

        if not scene_description:
            return jsonify({'success': False, 'error': 'scene_description is required'}), 400

        if style not in VALID_STYLES:
            return jsonify({
                'success': False,
                'error': f'Invalid style. Choose from: {", ".join(sorted(VALID_STYLES))}',
            }), 400

        gemini = _get_gemini()
        result = gemini.generate_image_prompt(scene_description, style)

        return jsonify({
            'success': True,
            'data': {
                'prompt': result.get('prompt', ''),
                'negative_prompt': result.get('negative_prompt', ''),
                'style': result.get('style', style),
                'dimensions': result.get('dimensions', '1080x1920'),
                'aspect_ratio': aspect_ratio,
            },
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
