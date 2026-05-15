import logging
import os
import shutil
import sys
import uuid
import json
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from typing import Any
import anyio
from fastapi.responses import StreamingResponse
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse

from ocr_extract import enrich_structures_with_ocr, get_easyocr_reader
#from validate_2 import validate_qr_vs_tables, check_table_formulas, finalize_formula_validation
# Импортируем оркестратор вместо старой монолитной функции
from validate_3 import run_full_validation, check_table_formulas, finalize_formula_validation
from search_structure import process_pdf
from rules_routes import create_rules_router
from rule_engine import reload_rules

import db
import auth
from dotenv import load_dotenv
load_dotenv()



from app_types import (
    EventType,
    HighlightItem,
    MessageItem,
    PagePayload,
    StreamErrorPayload,
    CoordsDict,
    TableDataDict,
    QRCodeDict,
)
from views import _build_validation_view
from state import DocProcessingState

SERVICE_ROOT = Path(__file__).resolve().parents[1]  # pdf_markup_service/
PROJECT_ROOT = SERVICE_ROOT.parents[0]

UPLOADS_DIR = SERVICE_ROOT / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

TEMPLATES_DIR = SERVICE_ROOT / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
REPORTS_DIR = SERVICE_ROOT / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_IMAGES_DIR = SERVICE_ROOT / "output_images"
OUTPUT_IMAGES_DIR.mkdir(parents=True, exist_ok=True)


file_handler = logging.FileHandler("app.log", encoding='utf-8')
file_handler.setLevel(logging.INFO)
file_formatter = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
file_handler.setFormatter(file_formatter)

root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.addHandler(file_handler)

console_handler = logging.StreamHandler(sys.stdout)
console_handler.setLevel(logging.INFO)
console_formatter = logging.Formatter('%(message)s')
console_handler.setFormatter(console_formatter)
root_logger.addHandler(console_handler)

uvicorn_access = logging.getLogger("uvicorn.access")
uvicorn_access.handlers = [file_handler, console_handler]
uvicorn_access.propagate = False

uvicorn_error = logging.getLogger("uvicorn.error")
uvicorn_error.handlers = [file_handler, console_handler]
uvicorn_error.propagate = False

logger = logging.getLogger(__name__)




def json_line(event_type: EventType, page: int = None, step: str = None, msg: str = None, data: dict = None, message: str = None) -> str:
    """Вспомогательная функция для формирования JSON-строки события"""
    payload = {"type": event_type}
    if page is not None:
        payload["page"] = page
    if step:
        payload["step"] = step
    if msg:
        payload["msg"] = msg
    if data is not None:
        payload["data"] = data
    if message:
        payload["message"] = message
    return json.dumps(payload) + "\n"


def ensure_project_root() -> None:
    import sys

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))


def warm_spacy() -> None:
    from ner_5_server import warm_spacy

    warm_spacy()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await anyio.to_thread.run_sync(partial(get_easyocr_reader, use_gpu=True))
    await anyio.to_thread.run_sync(warm_spacy)
    # 🔹 Инициализация БД
    db.init_pool()
    reload_rules()

    yield

    # 🔹 Закрытие БД
    db.close_pool()


app = FastAPI(title="PDF Markup Service", lifespan=lifespan)
app.mount("/output-images", StaticFiles(directory=str(OUTPUT_IMAGES_DIR)), name="output-images")

_static_dir = Path(__file__).parent / "static"
if _static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

app.include_router(create_rules_router(templates))


def is_pdf(filename: str, content_type: str | None) -> bool:
    if content_type and content_type.lower() == "application/pdf":
        return True
    return filename.lower().endswith(".pdf")



def run_search(pdf_path: str, output_dir: Path, job_id: str) -> Any:
    ensure_project_root()
    return process_pdf(pdf_path, output_dir, job_id)


def get_job_images_dir(job_id: str) -> Path:
    job_dir = OUTPUT_IMAGES_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir


def run_ner(pages: list) -> dict:
    from ner_5_server import ner_from_pages

    return ner_from_pages(pages)


def run_extract(img_folder: str, structures: Any, *, use_gpu: bool) -> Any:
    if not isinstance(structures, list):
        return structures
    return enrich_structures_with_ocr(
        structures, images_folder=str(img_folder), max_workers=4, use_gpu=use_gpu
    )



def finalize_all_documents(state: DocProcessingState, job_id: str, image_version: str) -> list[dict]:
    payloads = []
    if state.doc_idx > 0 and (state.pending_totals or state.tables_cache):
        late_errors = finalize_formula_validation(state.to_validation_context())
        if late_errors and isinstance(late_errors, list) and len(late_errors) > 0:
            # ✅ Присваиваем doc_idx последнего документа
            for t in state.tables_cache:
                t["doc_idx"] = state.doc_idx
            late_view = _build_validation_view(
                ner_data={"tables": state.tables_cache},
                discrepancies=[],
                formula_result={"errors": late_errors, "stats": {}},
                job_id=job_id,
                image_version=image_version
            )
            page_data = late_view.get("pages", [{}])[0]
            payloads.append({
                "type": EventType.PAGE_RESULT,
                "data": page_data
            })
    return payloads


def process_single_page(
    page_enriched: dict,
    ner_page: dict,
    state: DocProcessingState,
    job_id: str,
    image_version: str
) -> dict:
    current_page_num = page_enriched.get("page", 0)

    # 1. Шапка
    found_headers = ner_page.get("headers", [])
    if found_headers:
        state.update_header(found_headers[0])

    # 2. QR vs Tables
    page_ner_for_validation = {
        "tables": ner_page.get("tables", []),
        "qr_codes": ner_page.get("qr_codes", []),
        "headers": [state.header] if state.header else []
    }
    discrepancies, _ = run_full_validation({"ner": page_ner_for_validation})
    state.add_tables(ner_page.get("tables", []))

    # 3. Формулы + трекинг страницы с итогом
    check_table_formulas(ner_page.get("tables", []), state)
    if state.pending_totals:
        state.page_with_total = int(state.pending_totals[-1].get("page", 0))

    # 4. Фильтруем ошибки только для текущей страницы
    current_page_formula_errors = [
        e for e in state.errors if str(e.get("page", "")) == str(current_page_num)
    ]
    current_formula_result = {"errors": current_page_formula_errors, "stats": state.stats}

    # 5. Строим payload
    view = _build_validation_view(
        ner_page, discrepancies, current_formula_result, job_id=job_id, image_version=image_version
    )
    page_payload = next(
        (p for p in view["pages"] if p.get("page") == current_page_num),
        {"page": current_page_num, "highlights": [], "messages": []}
    )
    page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"
    return page_payload



def flush_document_buffer(
    buffer: list[dict],
    state: DocProcessingState,
    job_id: str,
    image_version: str
) -> list[str]:
    """Финализирует документ, внедряет ошибки итогов и возвращает список JSON-строк"""
    if not buffer:
        return []

    # 2. Внедряем ошибки строго в нужную страницу
    if state.pending_totals or state.tables_cache:
        # 🔑 СОХРАНЯЕМ target_page ДО вызова finalize_formula_validation!
        pt = state.pending_totals[0].get("page")
        target_page = int(pt) if str(pt).isdigit() else None
    else:
        target_page = None

    # Вызываем финализацию (она очистит pending_totals!)
    late_errors = []
    if state.pending_totals or state.tables_cache:
        late_errors = finalize_formula_validation(state.to_validation_context())

    # Внедряем ошибки, если они есть
    if late_errors and target_page is not None:
        err_view = _build_validation_view(
            ner_data={"tables": state.tables_cache},
            discrepancies=[],
            formula_result={"errors": late_errors, "stats": {}},
            job_id=job_id,
            image_version=image_version
        )
        logger.debug(f"💉 Внедряем итоговую ошибку в страницу #{target_page}")

        for p in buffer:
            if int(p.get("page", 0)) == target_page:
                for err_p in err_view.get("pages", []):
                    p["highlights"].extend(err_p.get("highlights", []))
                    p["messages"].extend(err_p.get("messages", []))
                break

    # 3. Явно добавляем doc_idx в каждую страницу для фронтенда
    for p in buffer:
        p["doc_idx"] = state.doc_idx

    # 4. Сохраняем прогон проверки в БД
    ui_payload = {
        "job_id": job_id,
        "doc_idx": state.doc_idx,
        "pages": [
            {
                "page": p.get("page"),
                "messages": p.get("messages", []),
                "highlights": p.get("highlights", []),
            }
            for p in buffer
            if p.get("messages") or p.get("highlights")
        ],
    }
    try:
        seg_id = db.upsert_document_segment(job_id, state.doc_idx)
        db.save_validation_run(
            job_id,
            state.doc_idx,
            ui_payload,
            segment_id=seg_id,
            tables_checked=state.stats.get("tables_checked", 0),
            rows_checked=state.stats.get("rows_checked", 0),
            errors_count=state.stats.get("errors_count", 0),
        )
    except Exception as e:
        logger.exception("Не удалось сохранить validation_run: %s", e)

    # 5. Возвращаем по одной JSON-строке
    return [json_line(EventType.PAGE_RESULT, data=p) for p in buffer]


def stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
    job_img_dir = get_job_images_dir(job_id)
    state = DocProcessingState()
    doc_buffer: list[dict] = []

    try:
        for page_data in run_search(pdf_path, job_img_dir, job_id):
            page_num = page_data.get("page")
            doc_idx = page_data.get("doc_idx", 0)
            is_new = page_data.get("is_new_doc", False)

            # 🆕 1. Сначала проверяем — не начался ли новый документ
            if is_new and state.doc_idx > 0 and doc_buffer:
                # ✅ Финализируем СТАРЫЙ документ ДО обработки новой страницы
                logger.debug(f"📦 Документ #{state.doc_idx} закончился. Отправляем {len(doc_buffer)} страниц.")
                for payload_json in flush_document_buffer(doc_buffer, state, job_id, report_filename):
                    yield payload_json
                doc_buffer.clear()
                state.reset_for_new_doc(doc_idx)
            elif is_new and state.doc_idx == 0:
                state.doc_idx = doc_idx

            yield json_line(EventType.STATUS, page_num, "structure",
                            f"Документ #{doc_idx}, страница {page_num}: Поиск структур")

            yield json_line(EventType.STATUS, page_num, "ocr",
                            f"Документ #{doc_idx}, страница {page_num}: Распознавание данных")

            enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
            if not enriched: continue
            page_enriched = enriched[0]

            yield json_line(EventType.STATUS, page_num, "ner",
                            f"Документ #{doc_idx}, страница {page_num}: Классификация сущностей")

            ner_page = run_ner([page_enriched])
            if not ner_page: continue

            yield json_line(EventType.STATUS, page_num, "validation",
                            f"Документ #{doc_idx}, страница {page_num}: Валидация данных")

            page_payload = process_single_page(
                page_enriched, ner_page, state, job_id, report_filename
            )
            doc_buffer.append(page_payload)

        for payload_json in flush_document_buffer(doc_buffer, state, job_id, report_filename):

            yield payload_json


        yield json_line(EventType.COMPLETE, message="Все документы обработаны")

    except Exception as e:
        logger.exception("Критическая ошибка в stream_pipeline: %s", e)
        yield json.dumps({
            "type": EventType.ERROR,
            "kind": "system",
            "msg": f"Внутренняя ошибка обработки: {str(e)}"
        }) + "\n"


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    session_id = request.cookies.get("session_id")
    if not auth.get_current_user(session_id):
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request, "index.html", {"request": request})


def _format_duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    mins, sec = divmod(seconds, 60)
    hrs, mins = divmod(mins, 60)
    if hrs > 0:
        return f"{hrs} ч {mins} мин"
    if mins > 0:
        return f"{mins} мин {sec} сек"
    return f"{sec} сек"


@app.get("/checks", response_class=HTMLResponse)
async def checks_history(request: Request):
    session_id = request.cookies.get("session_id")
    if not auth.get_current_user(session_id):
        return RedirectResponse(url="/login", status_code=303)

    rows = db.get_validation_history()
    cards = []
    for row in rows:
        cards.append(
            {
                "document_id": row["document_id"],
                "employee_label": row["employee_login"] or f"ID {row['employee_id']}",
                "uploaded_at": row["uploaded_at"].strftime("%d.%m.%Y %H:%M") if row["uploaded_at"] else "—",
                "last_checked_at": row["last_checked_at"].strftime("%d.%m.%Y %H:%M") if row["last_checked_at"] else "—",
                "checks_count": row["checks_count"],
                "duration_human": _format_duration(row["duration_seconds"]),
            }
        )

    return templates.TemplateResponse(
        request,
        "checks.html",
        {"request": request, "cards": cards},
    )


@app.get("/checks/{document_id}", response_class=HTMLResponse)
async def check_detail(request: Request, document_id: str):
    session_id = request.cookies.get("session_id")
    if not auth.get_current_user(session_id):
        return RedirectResponse(url="/login", status_code=303)

    records = db.get_validation_errors_for_document(document_id)
    prepared_records = []
    for rec in records:
        payload = rec["errors_json"]
        pages = []
        if isinstance(payload, dict):
            raw_pages = payload.get("pages") or []
            if isinstance(raw_pages, list):
                for p in raw_pages:
                    if not isinstance(p, dict):
                        continue
                    page_num = p.get("page")
                    if page_num is None:
                        continue
                    pages.append(
                        {
                            "page": int(page_num),
                            "image_url": f"/output-images/{document_id}/page_{int(page_num)}_original.jpg",
                            "messages": p.get("messages", []),
                            "highlights": p.get("highlights", []),
                        }
                    )
                pages.sort(key=lambda x: x["page"])
        prepared_records.append(
            {
                "checked_at": rec["checked_at"].strftime("%d.%m.%Y %H:%M:%S") if rec["checked_at"] else "—",
                "pages": pages,
            }
        )

    return templates.TemplateResponse(
        request,
        "check_detail.html",
        {"request": request, "document_id": document_id, "records": prepared_records},
    )


@app.post("/api/parse")
async def parse_pdf_stream(
    request: Request,
    file: UploadFile = File(...),
    use_gpu: bool = Form(False),
):
    current_user = auth.get_current_user(request.cookies.get("session_id"))
    if not current_user:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    if not file.filename:
        raise HTTPException(status_code=400, detail="Имя файла пустое")
    if not is_pdf(file.filename, file.content_type):
        raise HTTPException(status_code=400, detail="Нужен PDF файл")

    job_id = str(uuid.uuid4())
    safe_name = Path(file.filename).name
    saved_path = UPLOADS_DIR / f"{job_id}_{safe_name}"

    try:
        with saved_path.open("wb") as f:
            shutil.copyfileobj(file.file, f)
    finally:
        await file.close()

    db.log_document_upload(
        employee_id=current_user["id"],
        document_id=job_id,
        original_filename=safe_name,
        pdf_path=str(saved_path),
        images_path=str(Path("output_images") / job_id),
        use_gpu=use_gpu,
    )

    report_filename = f"verification_{job_id}.docx"

    return StreamingResponse(
        stream_pipeline(str(saved_path), job_id, use_gpu, report_filename),
        media_type="application/x-ndjson"
    )


@app.get("/api/report/{report_name}")
async def download_report(report_name: str):
    safe = Path(report_name).name
    path = REPORTS_DIR / safe
    if not path.exists():
        raise HTTPException(status_code=404, detail="Отчет не найден")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename=safe,
    )

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": None}  # request добавляется автоматически
    )

@app.post("/login")
async def login_submit(request: Request, login: str = Form(...), password: str = Form(...)):
    user = auth.authenticate(login, password)
    if user:
        session_id = auth.create_session(user)
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(
            key="session_id", value=session_id,
            httponly=True, samesite="lax", max_age=8*3600
        )
        return response
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"error": "Неверный логин или пароль"}
    )

@app.get("/logout")
async def logout_route(request: Request):
    session_id = request.cookies.get("session_id")
    auth.logout(session_id)
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("session_id")
    return response



