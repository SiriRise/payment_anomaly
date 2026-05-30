# db.py
import os
from datetime import time, datetime

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from models import Document, User, Page, ValidationReport, AnomalyIndex, FormulaRule, FieldValidationRule, \
    ErrorDefinition
from sqlalchemy import func  # Не забудьте импортировать func вверху файла

load_dotenv()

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



def update_document_status(doc_id: int, status: str):
    with SessionLocal() as session:
        doc = session.query(Document).filter(Document.doc_id == doc_id).first()
        if doc:
            doc.status = status
            session.commit()


def get_document_status(doc_id: int) -> str:
    with SessionLocal() as session:
        doc = session.query(Document).filter(Document.doc_id == doc_id).first()
        return doc.status if doc else 'unknown'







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
    """Сохраняет или перезаписывает отчет о валидации для конкретного документа."""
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


# db.py (Добавьте в конец файла)

def save_anomaly_index(doc_id: int, payload: dict):
    """
    Парсит готовый отчет о валидации (payload) и записывает
    все обнаруженные аномалии в отдельную таблицу anomaly_index.
    """
    # Карта сопоставления типов ошибок с категориями для entity_ref
    ANOMALY_REF_MAP = {
        'header_missing_fields': 'шапка',
        'header_qr_mismatch': 'шапка',
        'table_qr_mismatch': 'таблица',
        'no_tables': 'таблица',
        'no_qr': 'qr',
        'no_table_match': 'таблица',
        'table_missing_fields': 'таблица',
        'qr_missing_fields': 'qr',
        'data_missing_field': 'шапка',
        'formula_mismatch': 'формула',
        'parse_mismatch': 'таблица'
    }

    with SessionLocal() as session:
        # 1. Очищаем старые аномалии для этого документа
        session.query(AnomalyIndex).filter(AnomalyIndex.doc_id == doc_id).delete()

        # 2. Извлекаем и записываем новые аномалии
        sub_docs = payload.get("sub_documents") or []
        for sub in sub_docs:

            # А) Обрабатываем расхождения (Discrepancies)
            discrepancies = sub.get("discrepancies") or []
            for d in discrepancies:
                anomaly_type = d.get("type")
                entity_ref = ANOMALY_REF_MAP.get(anomaly_type, 'таблица')

                anomaly = AnomalyIndex(
                    doc_id=doc_id,
                    page_num=d.get("page"),
                    anomaly_type=anomaly_type,

                    # === ЗАМЕНИТЬ С 'None' НА ЧТЕНИЕ ИЗ d ===
                    applied_field_rule_id=d.get("rule_id"),

                    applied_formula_rule_id=None,
                    entity_ref=entity_ref,
                    short_desc=d.get("msg")
                )
                session.add(anomaly)

            # Б) Обрабатываем формульные ошибки (Formula Errors)
            formula_errors = sub.get("formula_errors") or []
            for err_block in formula_errors:
                page_num = err_block.get("page")
                inner_errors = err_block.get("errors") or []
                for ie in inner_errors:
                    anomaly_type = ie.get("type")
                    entity_ref = ANOMALY_REF_MAP.get(anomaly_type, 'формула')

                    anomaly = AnomalyIndex(
                        doc_id=doc_id,
                        page_num=page_num,
                        anomaly_type=anomaly_type,
                        applied_field_rule_id=None,
                        applied_formula_rule_id=ie.get("rule_id"),
                        entity_ref=entity_ref,
                        short_desc=ie.get("msg")
                    )
                    session.add(anomaly)

        session.commit()




def get_document_checks_history(user_id: int) -> tuple[list, bool]:
    """
    Возвращает историю проверок документов, имя автора
    и агрегированную статистику найденных аномалий по категориям.
    """
    with SessionLocal() as session:
        # 1. Проверяем роль пользователя
        user = session.query(User).filter(User.id == user_id).first()
        if not user:
            return [], False

        is_admin = (user.role == 'admin')

        # 2. Выполняем JOIN документов и пользователей
        query = session.query(Document, User.login).join(
            User, Document.user_id == User.id
        )

        if not is_admin:
            query = query.filter(Document.user_id == user_id)

        results = query.order_by(Document.uploaded_at.desc()).all()

        # 3. Для каждого документа собираем статистику аномалий из таблицы anomaly_index
        final_list = []
        for doc, uploader_login in results:
            counts_query = session.query(
                AnomalyIndex.entity_ref,
                func.count(AnomalyIndex.anomaly_id)
            ).filter(
                AnomalyIndex.doc_id == doc.doc_id
            ).group_by(
                AnomalyIndex.entity_ref
            ).all()

            # Превращаем результаты запроса в словарь, например: {"таблица": 5, "формула": 2}
            anomaly_counts = {ref: count for ref, count in counts_query if ref}

            # Добавляем словарь третьим элементом в кортеж
            final_list.append((doc, uploader_login, anomaly_counts))

        return final_list, is_admin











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


# db.py (Добавьте в самый конец файла)

def get_formula_rules() -> list[dict]:
    """Возвращает список всех правил формул из базы данных."""
    with SessionLocal() as session:
        rules = session.query(FormulaRule).all()
        return [
            {
                "rule_id": r.rule_id,
                "table_type": r.table_type,
                "max_cols": r.max_cols,
                "target_col": r.target_col,
                "formula_expr": r.formula_expr
            }
            for r in rules
        ]


# db.py (Добавьте в конец файла)

def get_error_definitions() -> dict[str, dict]:
    """
    Возвращает весь справочник определений ошибок из базы данных
    в виде быстрого словаря для O(1) поиска.
    """
    with SessionLocal() as session:
        defs = session.query(ErrorDefinition).all()
        return {
            d.error_type: {
                "display_name": d.display_name,
                "default_severity": d.default_severity,
                "category": d.category,
                "is_active": d.is_active
            }
            for d in defs
        }

# db.py (Добавьте в самый конец файла)

# db.py

def get_field_validation_rules() -> dict[str, dict]:
    """
    Возвращает словарь активных правил проверки полей из БД.
    Формат: { 'шапка': { 'rule_id': ID, 'fields': [...] } }
    """
    with SessionLocal() as session:
        rules = (
            session.query(FieldValidationRule)
            .filter(FieldValidationRule.is_active == True)
            .all()
        )
        return {
            r.entity_type.strip().lower(): {
                "rule_id": r.rule_id,
                "fields": r.required_fields
            }
            for r in rules
        }


# db.py (Добавьте эту функцию в самый конец файла)

def get_user_by_id(user_id: int) -> User | None:
    """Возвращает объект пользователя по его уникальному ID."""
    with SessionLocal() as session:
        return session.query(User).filter(User.id == user_id).first()