# auth.py
from typing import Optional
from db import SessionLocal, User

def authenticate(login: str, password: str) -> Optional[User]:
    """
    Проверяет логин и пароль по БД.
    Возвращает объект User в случае успеха или None.
    """
    with SessionLocal() as session:
        user = session.query(User).filter(User.login == login).first()
        # Простая проверка пароля (в продакшене используйте хэширование!)
        if user and user.password == password:
            return user
    return None