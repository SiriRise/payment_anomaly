# db.py
import os
from datetime import time, datetime

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from models import Document, User, Page, ValidationReport

load_dotenv()

# Настройки подключения к PostgreSQL
USER = os.getenv("DB_USER")
PASS = os.getenv("DB_PASS")
HOST = os.getenv("DB_HOST")
PORT = os.getenv("DB_PORT")
NAME = os.getenv("DB_NAME")

DB_URL = f"postgresql://{USER}:{PASS}@{HOST}:{PORT}/{NAME}"
engine = create_engine(DB_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()


# === 1. РАБОТА С ДОКУМЕНТАМИ ===

def create_document(user_id: int, filename: str, path: str) -> int:
    """Создает первичную запись о документе при его загрузке."""
    with SessionLocal() as session:
        new_doc = Document(
            user_id=user_id,
            filename=filename,
            storage_path=path,
            status='uploaded'
        )
        session.add(new_doc)
        session.commit()
        session.refresh(new_doc)
        return new_doc.doc_id


def update_document_completion(doc_id: int, status: str, total_pages: int, elapsed_seconds: int):
    """Обновляет статус, количество страниц и время выполнения анализа документа."""
    mins, secs = divmod(elapsed_seconds, 60)
    hrs, mins = divmod(mins, 60)
    hrs = min(hrs, 23)  # Ограничение SQLAlchemy для Time
    duration_time = time(hrs, mins, secs)

    with SessionLocal() as session:
        doc = session.query(Document).filter(Document.doc_id == doc_id).first()
        if doc:
            doc.status = status
            doc.total_pages = total_pages
            doc.completed_at = datetime.utcnow()
            doc.processing_sec = duration_time
            session.commit()


# === 2. РАБОТА СО СТРАНИЦАМИ ===

def create_page_record(
    doc_id: int,
    page_num: int,
    image_path: str,
    ocr_payload: dict = None,
    ner_payload: dict = None
) -> int:
    """Записывает извлеченные ocr/ner данные конкретной страницы в БД."""
    if ocr_payload is None:
        ocr_payload = {}
    if ner_payload is None:
        ner_payload = {}

    with SessionLocal() as session:
        new_page = Page(
            doc_id=doc_id,
            page_num=page_num,
            image_path=image_path,
            ocr_payload=ocr_payload,
            ner_payload=ner_payload
        )
        session.add(new_page)
        session.commit()
        session.refresh(new_page)
        return new_page.page_id


# === 3. РАБОТА С ОТЧЕТАМИ ВАЛИДАЦИИ ===

def save_validation_report(doc_id: int, payload: dict):
    """Сохраняет или перезаписывает агрегированный JSON-отчет по документу."""
    with SessionLocal() as session:
        report = session.query(ValidationReport).filter(ValidationReport.doc_id == doc_id).first()
        if report:
            report.report_payload = payload
        else:
            report = ValidationReport(
                doc_id=doc_id,
                report_payload=payload
            )
            session.add(report)
        session.commit()


# === 4. ВЫБОРКА ИСТОРИИ И ПРАВА ДОСТУПА (API & ИНТЕРФЕЙС) ===

def get_document_checks_history(user_id: int) -> tuple[list, bool]:

    with SessionLocal() as session:
        user = session.query(User).filter(User.id == user_id).first()
        if not user:
            return [], False

        is_admin = (user.role == 'admin')

        query = session.query(Document, User.login).join(
            User, Document.user_id == User.id
        )

        if not is_admin:
            query = query.filter(Document.user_id == user_id)

        return query.order_by(Document.uploaded_at.desc()).all(), is_admin


def get_document_compiled_view(doc_id: int, user_id: int) -> dict | None:

    from views import _build_validation_view

    with SessionLocal() as session:
        # 1. Проверяем пользователя
        user = session.query(User).filter(User.id == user_id).first()
        if not user:
            return None

        # 2. Проверяем документ
        doc = session.query(Document).filter(Document.doc_id == doc_id).first()
        if not doc:
            return None

        # 3. Безопасность: администратор видит все, оператор — только свои документы
        is_admin = (user.role == 'admin')
        if not is_admin and doc.user_id != user_id:
            return None

        # 4. Извлекаем страницы и отчет
        pages = session.query(Page).filter(Page.doc_id == doc_id).order_by(Page.page_num).all()
        report = session.query(ValidationReport).filter(ValidationReport.doc_id == doc_id).first()

    if not pages:
        return None

    # Агрегируем сущности NER со всех страниц документа
    tables = []
    qr_codes = []
    headers = []
    for p in pages:
        payload = p.ner_payload or {}
        tables.extend(payload.get("tables") or [])
        qr_codes.extend(payload.get("qr_codes") or [])
        headers.extend(payload.get("headers") or [])

    ner_data = {
        "tables": tables,
        "qr_codes": qr_codes,
        "headers": headers
    }

    # Собираем все расхождения и ошибки формул из сохраненного отчета
    discrepancies = []
    formula_errors = []
    if report and report.report_payload:
        sub_docs = report.report_payload.get("sub_documents") or []
        for sub in sub_docs:
            discrepancies.extend(sub.get("discrepancies") or [])
            formula_errors.extend(sub.get("formula_errors") or [])

    formula_result = {"errors": formula_errors}

    # Генерируем Highlights-разметку страниц
    view = _build_validation_view(
        ner_data=ner_data,
        discrepancies=discrepancies,
        formula_result=formula_result,
        job_id=str(doc_id),
        image_version=""
    )

    view_pages = view.get("pages") or []
    view_pages_map = {p["page"]: p for p in view_pages}

    final_pages = []
    for p in pages:
        p_num = p.page_num
        p_view = view_pages_map.get(p_num) or {
            "page": p_num,
            "highlights": [],
            "messages": []
        }
        p_view["image_url"] = f"/output-images/{doc_id}/page_{p_num}_original.jpg"
        final_pages.append(p_view)

    return {
        "filename": doc.filename,
        "pages": final_pages
    }