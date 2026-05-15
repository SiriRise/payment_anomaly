# auth.py
import os
import secrets
from datetime import datetime, timedelta
from typing import Optional

_sessions: dict[str, dict] = {}

# Логин без БД: переменные окружения или admin / admin
_DEFAULT_LOGIN = os.getenv("AUTH_LOGIN", "admin")
_DEFAULT_PASSWORD = os.getenv("AUTH_PASSWORD", "admin")


def verify_password(plain: str, stored: str) -> bool:
    return bool(stored) and plain == stored


def authenticate(login: str, password: str) -> Optional[dict]:
    if login == _DEFAULT_LOGIN and verify_password(password, _DEFAULT_PASSWORD):
        return {"id": 1, "login": login}
    return None


def create_session(user: dict) -> str:
    session_id = secrets.token_urlsafe(32)
    _sessions[session_id] = {
        "user_id": user["id"],
        "login": user["login"],
        "exp": datetime.now() + timedelta(hours=8),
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
