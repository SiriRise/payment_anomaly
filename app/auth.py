import secrets
from datetime import datetime, timedelta
from typing import Optional
from db import SessionLocal, User

_sessions: dict[str, dict] = {}


def authenticate(login: str, password: str) -> Optional[dict]:
    # Создаем сессию через контекстный менеджер
    with SessionLocal() as session:
        user = session.query(User).filter(User.login == login).first()

        # Простая проверка пароля (в продакшене используй passlib!)
        if user and user.password == password:
            return {"id": user.id, "login": user.login}
    return None


def create_session(user: dict) -> str:
    session_id = secrets.token_urlsafe(32)
    _sessions[session_id] = {
        "user_id": user["id"],
        "login": user["login"],
        "exp": datetime.now() + timedelta(hours=8)
    }
    return session_id


def get_current_user(session_id: str) -> Optional[dict]:
    sess = _sessions.get(session_id)
    if sess and sess["exp"] > datetime.now():
        return {"id": sess["user_id"], "login": sess["login"]}
    _sessions.pop(session_id, None)
    return None


def logout(session_id: str):
    _sessions.pop(session_id, None)