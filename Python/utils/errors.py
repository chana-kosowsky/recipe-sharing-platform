"""
utils/errors.py - טיפול אחיד בשגיאות שרת
========================================
המשתמש מקבל הודעה ידידותית בעברית, והפרטים הטכניים המלאים
(כולל ה-traceback) נרשמים רק בטרמינל של השרת - לא נחשפים לדפדפן.
"""

from flask import jsonify, current_app


def server_error(user_message):
    """
    יש לקרוא לפונקציה מתוך בלוק except.
    רושמת את השגיאה המלאה בלוג השרת ומחזירה למשתמש תשובת 500 עם הודעה ידידותית.
    """
    current_app.logger.exception(user_message)
    return jsonify({'error': user_message}), 500
