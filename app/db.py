# db.py
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import psycopg2
from psycopg2 import pool
from psycopg2.extras import RealDictCursor, Json

load_dotenv()

_connection_pool = None
_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "migrations" / "001_schema.sql"


def _run_schema(cur) -> None:
    if _SCHEMA_PATH.exists():
        cur.execute(_SCHEMA_PATH.read_text(encoding="utf-8"))


def ensure_tables() -> None:
    if not _connection_pool:
        return
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            _run_schema(cur)
        conn.commit()
        from kb_seed import ensure_table_type_profiles, seed_knowledge_base

        seed_knowledge_base(conn)
        ensure_table_type_profiles(conn)
    finally:
        _connection_pool.putconn(conn)


def init_pool(min_conn: int = 1, max_conn: int = 5):
    global _connection_pool
    _connection_pool = pool.ThreadedConnectionPool(
        minconn=min_conn,
        maxconn=max_conn,
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASS"),
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
    )
    ensure_tables()
    return _connection_pool


def close_pool():
    global _connection_pool
    if _connection_pool:
        _connection_pool.closeall()
        _connection_pool = None


def get_user_by_login(login: str) -> dict | None:
    if not _connection_pool:
        return None
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, login, password FROM users WHERE login = %s AND is_active = TRUE", (login,))
            row = cur.fetchone()
            if row:
                return {"id": row[0], "login": row[1], "password": row[2]}
    finally:
        _connection_pool.putconn(conn)
    return None


def log_document_upload(
    employee_id: int,
    document_id: str,
    *,
    original_filename: str = "document.pdf",
    pdf_path: str | None = None,
    images_path: str | None = None,
    use_gpu: bool = False,
) -> None:
    if not _connection_pool:
        return
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO documents (id, employee_id, original_filename, status, use_gpu)
                VALUES (%s::uuid, %s, %s, 'processing', %s)
                ON CONFLICT (id) DO UPDATE SET status = 'processing'
                """,
                (document_id, employee_id, original_filename, use_gpu),
            )
            if pdf_path:
                cur.execute(
                    """
                    INSERT INTO document_artifacts (document_id, artifact_type, file_path)
                    VALUES (%s::uuid, 'pdf_upload', %s)
                    ON CONFLICT (document_id, artifact_type) DO UPDATE SET file_path = EXCLUDED.file_path
                    """,
                    (document_id, pdf_path),
                )
            if images_path:
                cur.execute(
                    """
                    INSERT INTO document_artifacts (document_id, artifact_type, file_path)
                    VALUES (%s::uuid, 'images_dir', %s)
                    ON CONFLICT (document_id, artifact_type) DO UPDATE SET file_path = EXCLUDED.file_path
                    """,
                    (document_id, images_path),
                )
        conn.commit()
    finally:
        _connection_pool.putconn(conn)


def upsert_document_segment(document_id: str, doc_idx: int, page_from: int | None = None) -> int | None:
    if not _connection_pool:
        return None
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO document_segments (document_id, doc_idx, page_from)
                VALUES (%s::uuid, %s, %s)
                ON CONFLICT (document_id, doc_idx) DO UPDATE SET page_from = COALESCE(document_segments.page_from, EXCLUDED.page_from)
                RETURNING id
                """,
                (document_id, doc_idx, page_from),
            )
            seg_id = cur.fetchone()[0]
        conn.commit()
        return seg_id
    finally:
        _connection_pool.putconn(conn)


def save_validation_run(
    document_id: str,
    doc_idx: int,
    ui_payload: dict,
    *,
    segment_id: int | None = None,
    package_id: int | None = None,
    tables_checked: int = 0,
    rows_checked: int = 0,
    errors_count: int = 0,
    findings: list[dict] | None = None,
) -> int | None:
    if not _connection_pool:
        return None
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO validation_runs
                    (document_id, segment_id, doc_idx, package_id, tables_checked, rows_checked, errors_count, ui_payload)
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    document_id,
                    segment_id,
                    doc_idx,
                    package_id,
                    tables_checked,
                    rows_checked,
                    errors_count,
                    json.dumps(ui_payload, ensure_ascii=False, default=str),
                ),
            )
            run_id = cur.fetchone()[0]

            if findings:
                for f in findings:
                    cur.execute(
                        """
                        INSERT INTO validation_findings (
                            run_id, rule_definition_id, error_type, severity,
                            page, doc_idx, qr_idx, table_idx, row_num, col_num,
                            message, field_name, expected_value, actual_value,
                            qr_data, table_data, diffs, coords
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            run_id,
                            f.get("rule_definition_id"),
                            f.get("type") or f.get("error_type", "unknown"),
                            f.get("severity", 1),
                            f.get("page"),
                            f.get("doc_idx"),
                            f.get("qr_idx"),
                            f.get("table_idx"),
                            f.get("row"),
                            f.get("col"),
                            f.get("msg") or f.get("message"),
                            f.get("field_name"),
                            str(f.get("expected")) if f.get("expected") is not None else None,
                            str(f.get("actual")) if f.get("actual") is not None else None,
                            Json(f.get("qr_data")) if f.get("qr_data") else None,
                            Json(f.get("table_data")) if f.get("table_data") else None,
                            Json(f.get("diffs")) if f.get("diffs") else None,
                            Json(f.get("coords")) if f.get("coords") else None,
                        ),
                    )

            cur.execute(
                "UPDATE documents SET status = 'completed', completed_at = NOW() WHERE id = %s::uuid",
                (document_id,),
            )
        conn.commit()
        return run_id
    except Exception:
        conn.rollback()
        raise
    finally:
        _connection_pool.putconn(conn)


def save_document_validation_errors(document_id: str, errors: dict | list) -> None:
    """Совместимость: сохраняет прогон проверки."""
    if isinstance(errors, dict):
        doc_idx = errors.get("doc_idx", 1)
        pages = errors.get("pages", [])
        save_validation_run(
            document_id,
            doc_idx,
            errors,
            errors_count=sum(len(p.get("messages", [])) for p in pages if isinstance(p, dict)),
        )


def get_validation_history() -> list[dict]:
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    d.id::text AS document_id,
                    d.employee_id,
                    u.login AS employee_login,
                    d.uploaded_at,
                    MAX(vr.checked_at) AS last_checked_at,
                    COUNT(vr.id) AS checks_count,
                    COALESCE(
                        EXTRACT(EPOCH FROM (MAX(vr.checked_at) - d.uploaded_at)),
                        EXTRACT(EPOCH FROM (NOW() - d.uploaded_at))
                    ) AS duration_seconds
                FROM documents d
                LEFT JOIN users u ON u.id = d.employee_id
                LEFT JOIN validation_runs vr ON vr.document_id = d.id
                GROUP BY d.id, d.employee_id, u.login, d.uploaded_at
                ORDER BY d.uploaded_at DESC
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
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT checked_at, ui_payload
                FROM validation_runs
                WHERE document_id = %s::uuid
                ORDER BY checked_at DESC
                """,
                (document_id,),
            )
            rows = cur.fetchall()
            return [{"checked_at": row[0], "errors_json": row[1]} for row in rows]
    finally:
        _connection_pool.putconn(conn)


# ---------- Knowledge base ----------

def load_all_rules() -> dict:
    if not _connection_pool:
        return {"global_rules": [], "profile_rules": {}, "global_package_id": None, "profile_package_ids": {}}
    conn = _connection_pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id FROM rule_packages
                WHERE code = 'global_validation' AND status = 'published'
                ORDER BY version DESC LIMIT 1
                """
            )
            row = cur.fetchone()
            global_pkg_id = row["id"] if row else None

            cur.execute(
                """
                SELECT rd.id, rd.package_id, rd.rule_code, rd.rule_type, rd.definition,
                       rd.severity, rd.message_template, rp.tolerance
                FROM rule_definitions rd
                JOIN rule_packages rp ON rp.id = rd.package_id
                WHERE rd.is_active AND rp.status = 'published'
                  AND rp.code = 'global_validation'
                ORDER BY rd.sort_order, rd.id
                """
            )
            global_rules = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT a.table_type, a.max_col, a.package_id, rp.tolerance
                FROM rule_package_assignments a
                JOIN rule_packages rp ON rp.id = a.package_id
                WHERE rp.status = 'published'
                """
            )
            assignments = cur.fetchall()
            profile_rules: dict[tuple, list] = {}
            profile_package_ids = {}
            for a in assignments:
                key = (a["table_type"], a["max_col"])
                profile_package_ids[key] = a["package_id"]
                cur.execute(
                    """
                    SELECT rd.id, rd.package_id, rd.rule_code, rd.rule_type, rd.definition,
                           rd.severity, rd.message_template, %s AS tolerance
                    FROM rule_definitions rd
                    WHERE rd.package_id = %s AND rd.is_active
                    ORDER BY rd.sort_order, rd.id
                    """,
                    (float(a["tolerance"]), a["package_id"]),
                )
                profile_rules[key] = [dict(r) for r in cur.fetchall()]

            return {
                "global_rules": global_rules,
                "profile_rules": profile_rules,
                "global_package_id": global_pkg_id,
                "profile_package_ids": profile_package_ids,
            }
    finally:
        _connection_pool.putconn(conn)


def list_rule_packages() -> list[dict]:
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, code, name, table_type, max_col, version, status, tolerance
                FROM rule_packages ORDER BY code, version DESC
                """
            )
            return [dict(r) for r in cur.fetchall()]
    finally:
        _connection_pool.putconn(conn)


def get_package_with_rules(package_id: int) -> dict | None:
    if not _connection_pool:
        return None
    conn = _connection_pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM rule_packages WHERE id = %s", (package_id,))
            pkg = cur.fetchone()
            if not pkg:
                return None
            cur.execute(
                """
                SELECT id, rule_code, rule_type, definition, severity, message_template, sort_order, is_active
                FROM rule_definitions WHERE package_id = %s ORDER BY sort_order, id
                """,
                (package_id,),
            )
            rules = [dict(r) for r in cur.fetchall()]
            return {"package": dict(pkg), "rules": rules}
    finally:
        _connection_pool.putconn(conn)


def list_kb_fields() -> list[dict]:
    if not _connection_pool:
        return []
    conn = _connection_pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT id, code, label_ru, source FROM kb_fields ORDER BY source, code")
            return [dict(r) for r in cur.fetchall()]
    finally:
        _connection_pool.putconn(conn)


def create_rule_definition(
    package_id: int,
    rule_code: str,
    rule_type: str,
    definition: dict,
    *,
    severity: int = 4,
    message_template: str = "",
    sort_order: int = 50,
) -> int:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rule_definitions
                    (package_id, rule_code, rule_type, definition, severity, message_template, sort_order)
                VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s)
                RETURNING id
                """,
                (package_id, rule_code, rule_type, json.dumps(definition, ensure_ascii=False), severity, message_template, sort_order),
            )
            rid = cur.fetchone()[0]
        conn.commit()
        return rid
    except Exception:
        conn.rollback()
        raise
    finally:
        _connection_pool.putconn(conn)


def update_rule_definition(rule_id: int, definition: dict, message_template: str | None = None, is_active: bool | None = None) -> None:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            if message_template is not None and is_active is not None:
                cur.execute(
                    "UPDATE rule_definitions SET definition = %s::jsonb, message_template = %s, is_active = %s WHERE id = %s",
                    (json.dumps(definition, ensure_ascii=False), message_template, is_active, rule_id),
                )
            elif definition:
                cur.execute(
                    "UPDATE rule_definitions SET definition = %s::jsonb WHERE id = %s",
                    (json.dumps(definition, ensure_ascii=False), rule_id),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _connection_pool.putconn(conn)


def delete_rule_definition(rule_id: int) -> None:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM rule_definitions WHERE id = %s", (rule_id,))
        conn.commit()
    finally:
        _connection_pool.putconn(conn)


def create_rule_package(
    code: str,
    name: str,
    table_type: str | None = None,
    max_col: int | None = None,
    tolerance: float = 0.5,
) -> int:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rule_packages (code, name, table_type, max_col, status, tolerance, published_at)
                VALUES (%s, %s, %s, %s, 'published', %s, NOW())
                RETURNING id
                """,
                (code, name, table_type, max_col, tolerance),
            )
            pid = cur.fetchone()[0]
        conn.commit()
        return pid
    finally:
        _connection_pool.putconn(conn)


def assign_package(table_type: str, max_col: int, package_id: int) -> None:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO rule_package_assignments (table_type, max_col, package_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (table_type, max_col) DO UPDATE SET package_id = EXCLUDED.package_id
                """,
                (table_type, max_col, package_id),
            )
        conn.commit()
    finally:
        _connection_pool.putconn(conn)


def publish_package(package_id: int, user_id: int | None = None) -> None:
    conn = _connection_pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE rule_packages SET status = 'published', published_at = NOW(), published_by = %s
                WHERE id = %s
                """,
                (user_id, package_id),
            )
        conn.commit()
    finally:
        _connection_pool.putconn(conn)
