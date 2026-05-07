# auth.py
import secrets
from datetime import datetime, timedelta
from typing import Optional
import db

# 🔹 Сессии храним в памяти (как ты просил — без лишних таблиц)
_sessions: dict[str, dict] = {}

def hash_password(plain: str) -> str:
    """Возвращает пароль без хеширования."""
    return plain

def verify_password(plain: str, stored: str) -> bool:
    return bool(stored) and plain == stored

def authenticate(login: str, password: str) -> Optional[dict]:
    """Проверяет логин/пароль через БД. Возвращает пользователя или None."""
    user = db.get_user_by_login(login)
    if user and verify_password(password, user["password"]):
        return {"id": user["id"], "login": user["login"]}
    return None

def create_session(user: dict) -> str:
    """Создаёт сессию в памяти. Возвращает session_id."""
    session_id = secrets.token_urlsafe(32)
    _sessions[session_id] = {
        "user_id": user["id"],
        "login": user["login"],
        "exp": datetime.now() + timedelta(hours=8)
    }
    return session_id

def get_current_user(session_id: str) -> Optional[dict]:
    """Проверяет сессию. Возвращает пользователя или None."""
    sess = _sessions.get(session_id)
    if sess and sess["exp"] > datetime.now():
        return {"id": sess["user_id"], "login": sess["login"]}
    # Авто-очистка протухшей сессии
    _sessions.pop(session_id, None)
    return None

def logout(session_id: str):
    """Удаляет сессию."""
    _sessions.pop(session_id, None)