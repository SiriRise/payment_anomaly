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
from validate_2 import validate_qr_vs_tables, save_report_to_docx, check_table_formulas, finalize_formula_validation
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





class DocProcessingState:
    """Изолированное состояние обработки документа"""
    def __init__(self, doc_idx: int = 0):
        self.doc_idx = doc_idx
        self.header: dict = {}
        self.sum_itog: float = 0.0
        self.pending_totals: list = []
        self.errors: list = []
        self.tables_cache: list = []
        self.stats = {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}

    def update_header(self, new_header: dict) -> None:
        if new_header:
            self.header = new_header.copy()

    def add_tables(self, tables: list) -> None:
        self.tables_cache.extend(tables or [])

    def to_validation_context(self) -> dict:
        return {
            "sumITOG": self.sum_itog,
            "pending_totals": self.pending_totals,
            "errors": self.errors,
            "stats": self.stats
        }

    def merge_formula_context(self, ctx: dict) -> None:
        self.sum_itog = ctx.get("sumITOG", self.sum_itog)
        self.pending_totals = ctx.get("pending_totals", self.pending_totals)
        self.errors = ctx.get("errors", self.errors)
        self.stats = ctx.get("stats", self.stats)

    def reset_for_new_doc(self, new_doc_idx: int) -> None:
        self.doc_idx = new_doc_idx
        self.sum_itog = 0.0
        self.pending_totals = []
        self.errors = []
        self.tables_cache = []
        self.stats = {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}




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
    if state.pending_totals or state.tables_cache:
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
    image_version: str,
    is_new_doc: bool
) -> tuple[dict | None, dict | None]:
    current_page_num = page_enriched.get("page", 0)
    """
    Обрабатывает одну страницу: валидация + построение view.
    Возвращает: (page_payload для стрима, formula_errors_payload или None)
    """
    # Обновляем шапку, если это новый документ или найдена новая
    found_headers = ner_page.get("headers", [])
    if found_headers:
        state.update_header(found_headers[0])

    # Готовим данные для валидации
    page_ner_for_validation = {
        "tables": ner_page.get("tables", []),
        "qr_codes": ner_page.get("qr_codes", []),
        "headers": [state.header] if state.header else []
    }

    # Валидация QR vs Tables
    discrepancies, _ = validate_qr_vs_tables({"ner": page_ner_for_validation})

    # Кэшируем таблицы для финальной проверки формул
    state.add_tables(ner_page.get("tables", []))

    # Проверка формул
    # formula_ctx = check_table_formulas(ner_page.get("tables", []), state.to_validation_context())
    # # Обновляем состояние, если контекст изменился
    # if formula_ctx is not state.to_validation_context():
    #     for key in ["sumITOG", "pending_totals", "errors", "stats"]:
    #         if key in formula_ctx:
    #             setattr(state, key.replace("sumITOG", "sum_itog").replace("pending_totals", "pending_totals").replace("errors", "errors").replace("stats", "stats"), formula_ctx[key])

    # Проверка формул
    formula_ctx = check_table_formulas(ner_page.get("tables", []), state.to_validation_context())
    state.merge_formula_context(formula_ctx)

    current_page_formula_errors = [
        e for e in state.errors if e.get("page") == current_page_num
    ]
    current_formula_result = {
        "errors": current_page_formula_errors,
        "stats": state.stats
    }

    # Строим view для фронтенда
    view = _build_validation_view(
        ner_page, discrepancies, current_formula_result, job_id=job_id, image_version=image_version
    )
    # page_payload = (view["pages"] or [{}])[0]
    # page_payload["page"] = page_enriched.get("page")

    page_payload = next(
        (p for p in view["pages"] if p.get("page") == current_page_num),
        {"page": current_page_num, "highlights": [], "messages": []}
    )

    page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"

    # Проверяем, нужно ли вернуть ошибки формул (при смене документа)
    # Финализация предыдущего документа при смене
    formula_errors_payload = None
    if is_new_doc and (state.pending_totals or state.tables_cache):
        late_errors = finalize_formula_validation(state.to_validation_context())
        if late_errors and isinstance(late_errors, list) and len(late_errors) > 0:
            # ✅ Присваиваем doc_idx ПРЕДЫДУЩЕГО документа (он хранится в state.doc_idx)
            for t in state.tables_cache:
                t["doc_idx"] = state.doc_idx
            late_view = _build_validation_view(
                ner_data={"tables": state.tables_cache},
                discrepancies=[],
                formula_result={"errors": late_errors, "stats": {}},
                job_id=job_id,
                image_version=image_version
            )

            # formula_errors_payload = {
            #     "type": EventType.ERROR,
            #     "kind": "formula",
            #     "msg": f"Ошибки в формулах документа",
            #     "data": late_view
            # }
            page_data = late_view.get("pages", [{}])[0]
            formula_errors_payload = {
                "type": EventType.PAGE_RESULT,
                "data": page_data
            }

        # ✅ Полная очистка состояния под новый документ
        new_doc_idx = page_enriched.get("doc_idx", 0)
        state.reset_for_new_doc(new_doc_idx)

    return page_payload, formula_errors_payload



def stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
    job_img_dir = get_job_images_dir(job_id)
    state = DocProcessingState()


    try:
        for page_data in run_search(pdf_path, job_img_dir, job_id):
            page_num = page_data.get("page")
            # doc_idx = page_data.get("doc_idx", 0)
            is_new = page_data.get("is_new_doc", False)

            # 1. Статус: structure
            yield json_line(EventType.STATUS, page_num, "structure", f"Поиск структур на странице {page_num}")

            # 2. OCR
            yield json_line(EventType.STATUS, page_num, "ocr", f"Распознавание данных на странице {page_num}")
            enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
            if not enriched:
                continue
            page_enriched = enriched[0]

            # 3. NER
            yield json_line(EventType.STATUS, page_num, "ner", f"Классификация сущностей на странице {page_num}")
            ner_page = run_ner([page_enriched])
            if not ner_page:
                continue

            # 4. Validation + view
            yield json_line(EventType.STATUS, page_num, "validation", f"Валидация данных на странице {page_num}")
            page_payload, formula_payload = process_single_page(
                page_enriched, ner_page, state, job_id, report_filename, is_new
            )
            if page_payload:
                yield json_line(EventType.PAGE_RESULT, data=page_payload)
            if formula_payload:
                yield json.dumps(formula_payload) + "\n"


        # Финализация всех документов
        final_payloads = finalize_all_documents(state, job_id, report_filename)
        for payload in final_payloads:
            yield json.dumps(payload) + "\n"

        yield json_line(EventType.COMPLETE, message="Все страницы обработаны")

    except Exception as e:
        logger.exception("Критическая ошибка в _stream_pipeline: %s", e)
        yield json.dumps({
            "type": EventType.ERROR,
            "kind": "system",
            "msg": f"Внутренняя ошибка обработки: {str(e)}"
        }) + "\n"


















# def _stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
#     job_img_dir = get_job_images_dir(job_id)
#     current_doc_header: dict = {}
#
#     doc_contexts = {}
#     tables_cache = defaultdict(list)
#     current_doc_idx = None
#     try:
#         for page_data in run_search(pdf_path, job_img_dir, job_id):
#             is_new = page_data.get("is_new_doc", False)
#             page_num = page_data.get("page")
#             doc_idx = page_data.get("doc_idx", 0)
#             yield json.dumps({
#                 "type": EventType.STATUS,
#                 "page": page_num,
#                 "step": "structure",
#                 "msg": f"Поиск структур на странице {page_num}"
#             }) + "\n"
#
#             yield json.dumps({
#                 "type": EventType.STATUS,
#                 "page": page_num,
#                 "step": "ocr",
#                 "msg": f"Распознавание данных на странице {page_num}"
#             }) + "\n"
#
#             enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
#             if not enriched:
#                 continue
#             page_enriched = enriched[0]
#
#             if is_new:
#                 h = page_enriched.get("header") or {}
#                 if h:
#                     current_doc_header = h.copy()
#             else:
#                 page_enriched["header"] = current_doc_header.copy()
#
#             yield json.dumps({
#                 "type": EventType.STATUS,
#                 "page": page_num,
#                 "step": "ner",
#                 "msg": f"Классификация сущностей на странице {page_num}"
#             }) + "\n"
#
#             ner_page = run_ner([page_enriched])
#             if not ner_page:
#                 continue
#
#             found_headers = ner_page.get("headers", [])
#             if found_headers:
#                 # Берем последнюю найденную шапку (или первую, зависит от логики документа)
#                 # Обычно шапка одна на документ, так что перезаписываем
#                 current_doc_header = found_headers[0]
#                 print(
#                     f"[DEBUG] Обновлена шапка для doc_idx={page_enriched.get('doc_idx')}: {current_doc_header.get('extracted_entities', {}).keys()}")
#
#
#             yield json.dumps({
#                 "type": EventType.STATUS,
#                 "page": page_num,
#                 "step": "validation",
#                 "msg": f"Валидация данных на странице {page_num}"
#             }) + "\n"
#
#             page_ner_for_validation = {
#                 "tables": ner_page.get("tables", []),
#                 "qr_codes": ner_page.get("qr_codes", []),
#                 "headers": [current_doc_header] if current_doc_header else []
#             }
#
#             discrepancies, stats = validate_qr_vs_tables({"ner": page_ner_for_validation})
#
#             if doc_idx not in doc_contexts:
#                 doc_contexts[doc_idx] = {
#                     "sumITOG": 0.0,
#                     "pending_totals": [],
#                     "errors": [],
#                     "stats": {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}
#                 }
#
#             tables_cache[doc_idx].extend(ner_page.get("tables", []))
#
#             ctx = doc_contexts.get(doc_idx)
#             formula_ctx = check_table_formulas(ner_page.get("tables", []), doc_contexts[doc_idx])
#             if formula_ctx is not doc_contexts[doc_idx]:
#                 doc_contexts[doc_idx] = formula_ctx
#
#             view = _build_validation_view(
#                 ner_page, discrepancies, formula_ctx, job_id=job_id, image_version=report_filename
#             )
#             page_payload = (view["pages"] or [{}])[0]
#             page_payload["page"] = page_enriched.get("page")
#             page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"
#
#             yield json.dumps({"type": EventType.PAGE_RESULT, "data": page_payload}) + "\n"
#
#             if is_new and current_doc_idx is not None and current_doc_idx != doc_idx:
#                 prev_ctx = doc_contexts.get(current_doc_idx)
#                 if prev_ctx:
#                     late_errors = finalize_formula_validation(prev_ctx)
#                     if late_errors:
#                         doc_tables = tables_cache.get(current_doc_idx, [])
#                         for t in doc_tables:
#                             t['doc_idx'] = current_doc_idx
#                         late_view = _build_validation_view(
#                             ner_data={"tables": doc_tables},
#                             discrepancies=[],
#                             formula_result={"errors": late_errors, "stats": {}},
#                             job_id=job_id,
#                             image_version=report_filename
#                         )
#                         yield json.dumps({
#                             "type": EventType.ERROR,
#                             "kind": "formula",
#                             # "msg": f"Ошибки в формулах документа #{current_doc_idx}",
#                             "data": late_view
#                         }) + "\n"
#
#             current_doc_idx = doc_idx
#
#         # 🔹 ФИНАЛИЗАЦИЯ ВСЕХ ОСТАВШИХСЯ ДОКУМЕНТОВ (не только последнего)
#         for doc_idx, ctx in doc_contexts.items():
#             if ctx and ctx.get("pending_totals"):
#                 late_errors = finalize_formula_validation(ctx)
#                 if late_errors:
#                     doc_tables = tables_cache.get(current_doc_idx, [])
#
#                     for t in doc_tables:
#                         t['doc_idx'] = doc_idx
#
#                     late_view = _build_validation_view(
#                         ner_data={"tables": doc_tables},
#                         discrepancies=[],
#                         formula_result={"errors": late_errors, "stats": {}},
#                         job_id=job_id,
#                         image_version=report_filename
#                     )
#                     yield json.dumps({
#                         "type": EventType.ERROR,
#                         "kind": "formula",
#                         # "msg": f"Ошибки в формулах документа #{current_doc_idx}",
#                         "data": late_view
#                     }) + "\n"
#
#
#         yield json.dumps({"type": EventType.COMPLETE, "message": "Все страницы обработаны"}) + "\n"
#
#     except Exception as e:
#         import traceback
#         traceback.print_exc()
#         yield json.dumps({
#             "type": EventType.ERROR,
#             "kind": "system",
#             "msg": f"Внутренняя ошибка обработки: {str(e)}"
#         }) + "\n"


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

