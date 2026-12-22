"""
routes/ai_routes.py - שף AI (Gemini)
====================================
נתיבי AI שמשתמשים ב-Gemini API (Google) להציע התאמות למתכונים
ולענות על שאלות בישול.
המפתח נשמר ב-.env (GEMINI_API_KEY) ולא נחשף לפרונטאנד.

הוראות ה-AI כתובות באנגלית (LLMs נשמעים טוב יותר להנחיות באנגלית),
הפלט מתבקש מפורשות בעברית.
"""

import os
import json
from flask import Blueprint, request, jsonify, current_app
from google import genai
from google.genai import types
from models import Recipe
from utils.errors import server_error

# הודעה ידידותית למשתמש כשהשף לא זמין (הפרטים הטכניים נרשמים בטרמינל של השרת)
AI_UNAVAILABLE = 'השף לא זמין כרגע. נסו שוב בעוד כמה דקות.'

ai_bp = Blueprint('ai_bp', __name__)

# שם המודל - ניתן לעקוף עם משתנה סביבה GEMINI_MODEL
MODEL_NAME = os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite')

# לקוח Gemini - נוצר פעם אחת, בפעם הראשונה שצריך
_client = None


def _get_client():
    """מחזיר לקוח Gemini מוכן לשימוש (יוצר אותו בפעם הראשונה)."""
    global _client
    if _client is None:
        api_key = os.environ.get('GEMINI_API_KEY')
        if not api_key:
            raise RuntimeError('GEMINI_API_KEY חסר או לא הוגדר ב-.env')
        _client = genai.Client(api_key=api_key)
    return _client



def _recipe_context(recipe):
    """בונה תיאור טקסטואלי של המתכון להעברה כקונטקסט ל-AI."""
    ing_lines = [
        f"- {ing.amount} {ing.unit} {ing.product}"
        for ing in recipe.ingredients
    ]
    ingredients_block = "\n".join(ing_lines) if ing_lines else "(no ingredients listed)"
    return (
        f"Recipe title: {recipe.title}\n"
        f"Category: {recipe.category}\n"
        f"Type (Kosher classification): {recipe.type}\n"
        f"Prep time: {recipe.preparation_time} minutes\n\n"
        f"Ingredients:\n{ingredients_block}\n\n"
        f"Instructions:\n{recipe.instructions}"
    )


def _history_to_gemini(history):
    """
    ממיר את ההיסטוריה מהפרונט (role: user/model) לפורמט של Gemini.
    שימו לב: בניגוד לגרסת Groq, כאן *אין* צורך להמיר 'model' ל-'assistant' -
    Gemini משתמש באותם שמות roles ('user'/'model') כמו הפרונטאנד.
    """
    converted = []
    for h in history[-10:]:  # 10 הודעות אחרונות לקיצור context
        role = h.get('role')
        if role not in ('user', 'model'):
            continue
        text = (h.get('text') or '').strip()
        if text:
            converted.append(types.Content(role=role, parts=[types.Part(text=text)]))
    return converted


# ===================================
# /api/ai/chat - צ'אט חופשי עם השף בהקשר של מתכון
# ===================================
@ai_bp.route('/ai/chat', methods=['POST'])
def ai_chat():
    """
    מקבל: { recipe_id, message, history?: [{role: 'user'|'model', text: '...'}] }
    מחזיר: { reply: '...' }
    """
    try:
        data = request.get_json() or {}
        recipe_id = data.get('recipe_id')
        message = (data.get('message') or '').strip()
        history = data.get('history') or []

        if not message:
            return jsonify({'error': 'חסר תוכן להודעה'}), 400
        if not recipe_id:
            return jsonify({'error': 'חסר recipe_id'}), 400

        recipe = Recipe.query.get(recipe_id)
        if not recipe:
            return jsonify({'error': 'המתכון לא נמצא'}), 404

        # הנחיית מערכת באנגלית - תוכן המתכון נשאר בעברית כי הוא דאטה
        system_instruction = (
            "You are \"שף AI\" (Chef AI), a friendly cooking assistant for the Hebrew "
            "recipe site TASTE. The user is viewing the recipe shown below.\n\n"
            "Rules:\n"
            "- ALWAYS respond in Hebrew. Never respond in English.\n"
            "- Use a warm, professional, conversational tone.\n"
            "- Keep answers concise: 1-3 short paragraphs typically. Use bullet points "
            "for substitution lists or multi-step suggestions.\n"
            "- Stay grounded in the recipe context: ingredients, technique, timing, "
            "substitutions, scaling, troubleshooting, and food-safety questions.\n"
            "- If the user asks something unrelated to cooking, politely steer back to "
            "the recipe (in Hebrew).\n"
            "- Do not invent ingredients that are not in the original recipe unless the "
            "user explicitly asks for a substitution.\n\n"
            "Recipe context (Hebrew content - pass through as-is):\n"
            "---\n"
            f"{_recipe_context(recipe)}\n"
            "---"
        )

        client = _get_client()

        # בניית היסטוריית הצ'אט (בלי ההודעה האחרונה) ואז שליחת ההודעה החדשה
        chat = client.chats.create(
            model=MODEL_NAME,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                temperature=0.7,
                max_output_tokens=1024,
            ),
            history=_history_to_gemini(history),
        )
        response = chat.send_message(message)

        reply_text = (response.text or '').strip()
        if not reply_text:
            reply_text = 'מצטערת, לא הצלחתי להבין את השאלה. אפשר לנסות שוב?'

        return jsonify({'reply': reply_text}), 200

    except Exception:
        return server_error(AI_UNAVAILABLE)


# ===================================
# /api/ai/adapt - התאמת מתכון (טבעוני / חצי / ללא גלוטן וכו')
# ===================================
# הוראות ה-AI לכל סוג התאמה - באנגלית, הפלט המבוקש מהמודל הוא בעברית
ADAPTATIONS = {
    'vegan': (
        "Convert this recipe to fully vegan. Remove ALL animal-derived ingredients "
        "(meat, poultry, fish, eggs, dairy, honey, gelatin) and replace each with a "
        "suitable plant-based substitute. Adjust quantities where the substitute "
        "behaves differently from the original."
    ),
    'gluten_free': (
        "Convert this recipe to gluten-free. Replace wheat flour, semolina, breadcrumbs, "
        "and any gluten-containing ingredient with a gluten-free alternative (rice "
        "flour, almond flour, GF flour blend, etc.). Adjust binders/leaveners if needed."
    ),
    'lactose_free': (
        "Convert this recipe to lactose-free. Replace all dairy products (milk, cream, "
        "butter, cheese, yogurt) with plant-based or lactose-free alternatives. Keep "
        "texture and flavor as close to the original as possible."
    ),
    'half': (
        "Halve all ingredient quantities. Keep the SAME list of ingredients and the "
        "SAME preparation steps. Do not remove ingredients."
    ),
    'double': (
        "Double all ingredient quantities. Keep the SAME list of ingredients and the "
        "SAME preparation steps. If a larger batch would require more cooking/baking "
        "time (e.g. a bigger pan in the oven), increase preparation_time accordingly."
    ),
}

# שמות עבריים לכל סוג התאמה - מוצגים למשתמש
ADAPTATION_LABELS = {
    'vegan': 'גרסה טבעונית',
    'gluten_free': 'גרסה ללא גלוטן',
    'lactose_free': 'גרסה ללא לקטוז',
    'half': 'חצי כמות',
    'double': 'כפול כמות',
}


@ai_bp.route('/ai/adapt', methods=['POST'])
def ai_adapt():
    """
    מקבל: { recipe_id, adaptation: 'vegan'|'gluten_free'|'lactose_free'|'half'|'double' }
    מחזיר: { adapted_recipe: {...}, adaptation, label }
    """
    try:
        data = request.get_json() or {}
        recipe_id = data.get('recipe_id')
        adaptation = data.get('adaptation')

        if not recipe_id:
            return jsonify({'error': 'חסר recipe_id'}), 400
        if adaptation not in ADAPTATIONS:
            return jsonify({
                'error': f'התאמה לא תקינה. אפשרויות: {list(ADAPTATIONS.keys())}'
            }), 400

        recipe = Recipe.query.get(recipe_id)
        if not recipe:
            return jsonify({'error': 'המתכון לא נמצא'}), 404

        # מערכת ממוקדת בפלט JSON
        system_message = (
            "You are an expert chef who adapts Hebrew recipes. "
            "You MUST respond with ONLY a valid JSON object - no markdown, no code "
            "fences, no commentary. All text values in the JSON must be in Hebrew."
        )

        adapt_instruction = ADAPTATIONS[adaptation]
        user_message = (
            "Adapt this Hebrew recipe with the following transformation:\n"
            f"{adapt_instruction}\n\n"
            "Original recipe (Hebrew content - preserve names and units as-is when "
            "possible):\n"
            "---\n"
            f"{_recipe_context(recipe)}\n"
            "---\n\n"
            "Respond with ONLY this JSON shape (no other text). The output MUST be "
            "valid JSON:\n"
            "{\n"
            '  "title": "<adapted recipe title in Hebrew>",\n'
            '  "preparation_time": <integer minutes>,\n'
            '  "ingredients": [\n'
            '    {"product": "<ingredient name in Hebrew>", "amount": "<quantity as '
            'string>", "unit": "<unit in Hebrew, e.g. כוסות, גרם, כפות>"}\n'
            "  ],\n"
            '  "instructions": "<updated preparation steps in Hebrew, newlines '
            'between steps allowed>",\n'
            '  "summary_of_changes": "<1-2 sentence summary in Hebrew of what '
            'changed vs the original>"\n'
            "}"
        )

        client = _get_client()

        response = client.models.generate_content(
            model=MODEL_NAME,
            contents=user_message,
            config=types.GenerateContentConfig(
                system_instruction=system_message,
                temperature=0.5,
                max_output_tokens=2048,
                response_mime_type='application/json',
            ),
        )
        raw_text = (response.text or '').strip()

        try:
            adapted = json.loads(raw_text)
        except json.JSONDecodeError:
            # התשובה הגולמית נרשמת רק בטרמינל של השרת, לצורך דיבוג
            current_app.logger.warning('AI returned invalid JSON: %s', raw_text[:500])
            return jsonify({
                'error': 'לא הצלחנו להתאים את המתכון הפעם. נסו שוב.'
            }), 500

        return jsonify({
            'adapted_recipe': adapted,
            'adaptation': adaptation,
            'label': ADAPTATION_LABELS[adaptation]
        }), 200

    except Exception:
        return server_error(AI_UNAVAILABLE)