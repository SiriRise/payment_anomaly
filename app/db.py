# db.py
import os
import json
from dotenv import load_dotenv
import psycopg2
from psycopg2 import pool

load_dotenv()

_connection_pool = None


def ensure_tables() -> None:
    """Создает служебные таблицы, если их еще нет."""
    if not _connection_pool:
        return

    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS document_uploads (
                    id BIGSERIAL PRIMARY KEY,
                    employee_id BIGINT NOT NULL,
                    document_id TEXT NOT NULL,
                    uploaded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    document_path TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS document_validation_errors (
                    id BIGSERIAL PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    checked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    errors_json JSONB NOT NULL
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_document_uploads_document_id ON document_uploads(document_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_document_uploads_employee_id ON document_uploads(employee_id)"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_document_validation_errors_document_id ON document_validation_errors(document_id)"
            )
        conn.commit()
    finally:
        _connection_pool.putconn(conn)

def init_pool(min_conn: int = 1, max_conn: int = 5):
    """Инициализация пула. Вызывать один раз при старте."""
    global _connection_pool
    _connection_pool = pool.ThreadedConnectionPool(
        minconn=min_conn,
        maxconn=max_conn,
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASS"),
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432")
    )
    ensure_tables()
    return _connection_pool

def close_pool():
    """Закрыть пул при завершении приложения."""
    global _connection_pool
    if _connection_pool:
        _connection_pool.closeall()
        _connection_pool = None

def get_user_by_login(login: str) -> dict | None:
    """Получить пользователя по логину. Возвращает {'id', 'login', 'password_hash'} или None."""
    if not _connection_pool:
        return None
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, login, password FROM users WHERE login = %s", (login,))
            row = cur.fetchone()
            if row:
                return {"id": row[0], "login": row[1], "password": row[2]}
    finally:
        _connection_pool.putconn(conn)
    return None


def log_document_upload(employee_id: int, document_id: str, document_path: str) -> None:
    """Логирует загрузку документа сотрудником."""
    if not _connection_pool:
        return
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO document_uploads (employee_id, document_id, document_path)
                VALUES (%s, %s, %s)
                """,
                (employee_id, document_id, document_path),
            )
        conn.commit()
    finally:
        _connection_pool.putconn(conn)


def save_document_validation_errors(document_id: str, errors: dict | list) -> None:
    """Сохраняет JSON с ошибками валидации для документа."""
    if not _connection_pool:
        return
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO document_validation_errors (document_id, errors_json)
                VALUES (%s, %s::jsonb)
                """,
                (document_id, json.dumps(errors, ensure_ascii=False, default=str)),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _connection_pool.putconn(conn)


def get_validation_history() -> list[dict]:
    """Возвращает историю проверок для отображения плитками."""
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    u.document_id,
                    u.employee_id,
                    usr.login AS employee_login,
                    u.uploaded_at,
                    MAX(e.checked_at) AS last_checked_at,
                    COUNT(e.id) AS checks_count,
                    COALESCE(
                        EXTRACT(EPOCH FROM (MAX(e.checked_at) - u.uploaded_at)),
                        EXTRACT(EPOCH FROM (NOW() - u.uploaded_at))
                    ) AS duration_seconds
                FROM document_uploads u
                LEFT JOIN users usr ON usr.id = u.employee_id
                LEFT JOIN document_validation_errors e ON e.document_id = u.document_id
                GROUP BY u.document_id, u.employee_id, usr.login, u.uploaded_at
                ORDER BY u.uploaded_at DESC
                """
            )
            rows = cur.fetchall()
            return [
                {
                    "document_id": row[0],
                    "employee_id": row[1],
                    "employee_login": row[2],
                    "uploaded_at": row[3],
                    "last_checked_at": row[4],
                    "checks_count": int(row[5] or 0),
                    "duration_seconds": int(float(row[6] or 0)),
                }
                for row in rows
            ]
    finally:
        _connection_pool.putconn(conn)


def get_validation_errors_for_document(document_id: str) -> list[dict]:
    """Возвращает все сохраненные JSON ошибок для документа."""
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT checked_at, errors_json
                FROM document_validation_errors
                WHERE document_id = %s
                ORDER BY checked_at DESC
                """,
                (document_id,),
            )
            rows = cur.fetchall()
            return [
                {
                    "checked_at": row[0],
                    "errors_json": row[1],
                }
                for row in rows
            ]
    finally:
        _connection_pool.putconn(conn)