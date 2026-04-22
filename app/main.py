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

from ocr_extract import enrich_structures_with_ocr, get_easyocr_reader
#from validate_2 import validate_qr_vs_tables, check_table_formulas, finalize_formula_validation
# Импортируем оркестратор вместо старой монолитной функции
from validate_3 import run_full_validation, check_table_formulas, finalize_formula_validation
from search_structure import process_pdf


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
    yield


app = FastAPI(title="PDF Markup Service", lifespan=lifespan)
app.mount("/output-images", StaticFiles(directory=str(OUTPUT_IMAGES_DIR)), name="output-images")


if os.path.exists("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")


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
    """Финализирует все документы: проверяет формулы, возвращает список payload для стрима"""
    payloads = []
    # ✅ Финализируем только если есть реальные данные для проверки
    # ✅ Финализируем только если state содержит данные реального документа
    if state.doc_idx > 0 and (state.pending_totals or state.tables_cache):
        # ✅ Используем единый метод — меньше кода, нет риска забыть поле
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
            # payloads.append({
            #     "type": EventType.ERROR,
            #     "kind": "formula",
            #     "msg": "Ошибки в формулах при финализации",
            #     "data": late_view
            # })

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



def _flush_document_buffer(
    buffer: list[dict],
    state: DocProcessingState,
    job_id: str,
    image_version: str
) -> list[str]:
    """Финализирует документ, внедряет ошибки итогов и возвращает список JSON-строк"""
    if not buffer:
        return []

    # # 1. Финализация формул
    # late_errors = []
    # if state.pending_totals:
    #     late_errors = finalize_formula_validation(state.to_validation_context())
    #
    # # 2. Внедряем ошибки строго в нужную страницу
    # # 2. Внедряем ошибки строго в нужную страницу
    # if late_errors:
    #     # 🔑 Берём страницу ИЗ pending_totals (там точный номер)
    #     target_page = None
    #     if state.pending_totals:
    #         target_page = int(state.pending_totals[0].get("page", 0))
    #
    #     # Фолбэк: если pending_totals пуст (уже очищен), берём из первой ошибки
    #     if target_page == 0 and late_errors:
    #         err_page = late_errors[0].get("page")
    #         target_page = int(err_page) if str(err_page).isdigit() else int(buffer[-1].get("page", 0))
    #
    #     # Финальный фолбэк: последняя страница документа
    #     if target_page == 0:
    #         target_page = int(buffer[-1].get("page", 0))
    #     err_view = _build_validation_view(
    #         ner_data={"tables": state.tables_cache},
    #         discrepancies=[],
    #         formula_result={"errors": late_errors, "stats": {}},
    #         job_id=job_id,
    #         image_version=image_version
    #     )
    #
    #     logger.debug(f"💉 Внедряем итоговую ошибку в страницу #{target_page}")
    #
    #     for p in buffer:
    #         # 🔑 Строгое сравнение через int
    #         if int(p.get("page", 0)) == target_page:
    #             for err_p in err_view.get("pages", []):
    #                 p["highlights"].extend(err_p.get("highlights", []))
    #                 p["messages"].extend(err_p.get("messages", []))
    #             break  # Внедрили, выходим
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

    # 4. Возвращаем по одной JSON-строке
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
                for payload_json in _flush_document_buffer(doc_buffer, state, job_id, report_filename):
                    yield payload_json
                doc_buffer.clear()
                state.reset_for_new_doc(doc_idx)
            elif is_new and state.doc_idx == 0:
                # Первый документ в файле
                state.doc_idx = doc_idx






            # 1. Статусы (новый формат)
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

            # # 2. Обработка и буферизация
            # page_payload = process_single_page(
            #     page_enriched, ner_page, state, job_id, report_filename
            # )
            # doc_buffer.append(page_payload)
            #
            # # 3. Если документ закончился → сбрасываем буфер на фронт
            # # 3. Если документ закончился → сначала сброс state, потом отправка
            # if is_new and state.doc_idx > 0:
            #     # ✅ Сначала финализация и отправка старого документа
            #     for payload_json in _flush_document_buffer(doc_buffer, state, job_id, report_filename):
            #         yield payload_json
            #     doc_buffer.clear()
            #
            #     # ✅ ТОЛЬКО ПОТОМ сброс state под новый документ
            #     new_doc_idx = page_enriched.get("doc_idx", 0)
            #     state.reset_for_new_doc(new_doc_idx)
            #
            # elif is_new and state.doc_idx == 0:
            #     # Первый документ в файле
            #     state.doc_idx = page_enriched.get("doc_idx", 0)


            # Теперь обрабатываем страницу (state уже чистый для нового документа)
            page_payload = process_single_page(
                page_enriched, ner_page, state, job_id, report_filename
            )
            doc_buffer.append(page_payload)

        # Финализация последнего документа в файле
        for payload_json in _flush_document_buffer(doc_buffer, state, job_id, report_filename):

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
    return templates.TemplateResponse(request, "index.html", {"request": request})


@app.post("/api/parse")
async def parse_pdf_stream(
    file: UploadFile = File(...),
    use_gpu: bool = Form(False),
):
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

