import shutil
import uuid
import json
import time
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
from validate_2 import validate_qr_vs_tables, save_report_to_docx, check_table_formulas
from search_structure import process_pdf

SERVICE_ROOT = Path(__file__).resolve().parents[1]  # pdf_markup_service/
PROJECT_ROOT = SERVICE_ROOT.parents[0]  # testikOSR/

UPLOADS_DIR = SERVICE_ROOT / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

TEMPLATES_DIR = SERVICE_ROOT / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
REPORTS_DIR = SERVICE_ROOT / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_IMAGES_DIR = SERVICE_ROOT / "output_images"
OUTPUT_IMAGES_DIR.mkdir(parents=True, exist_ok=True)

def _ensure_project_root() -> None:
    import sys

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))


def _warm_spacy() -> None:
    from ner_5_server import warm_spacy

    warm_spacy()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Прогрев EasyOCR и spaCy (чтобы первый запрос не ждал загрузки моделей)
    await anyio.to_thread.run_sync(partial(get_easyocr_reader, use_gpu=True))
    await anyio.to_thread.run_sync(_warm_spacy)
    yield


app = FastAPI(title="PDF Markup Service", lifespan=lifespan)
app.mount("/output-images", StaticFiles(directory=str(OUTPUT_IMAGES_DIR)), name="output-images")


def _is_pdf(filename: str, content_type: str | None) -> bool:
    if content_type and content_type.lower() == "application/pdf":
        return True
    return filename.lower().endswith(".pdf")


def _run_search(pdf_path: str, output_dir: Path, job_id: str) -> Any:
    _ensure_project_root()
    return process_pdf(pdf_path, output_dir, job_id)

def _get_job_images_dir(job_id: str) -> Path:
    """Создаёт и возвращает папку только для текущего запроса."""
    job_dir = OUTPUT_IMAGES_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir








# def _clear_output_images() -> None:
#     for p in OUTPUT_IMAGES_DIR.glob("*"):
#         if p.is_file():
#             p.unlink(missing_ok=True)


def _run_ner(pages: list) -> dict:
    from ner_5_server import ner_from_pages

    return ner_from_pages(pages)


def _run_extract(img_folder: str, structures: Any, *, use_gpu: bool) -> Any:
    if not isinstance(structures, list):
        return structures
    return enrich_structures_with_ocr(
        structures, images_folder=str(img_folder), max_workers=4, use_gpu=use_gpu
    )


def _build_validation_view(
        ner_data: dict, discrepancies: list, formula_result: dict,job_id, image_version: str
) -> dict[str, Any]:
    if not ner_data:
        ner_data = {}
    if not formula_result:
        formula_result = {}

    run_id = f"view-{uuid.uuid4().hex[:8]}"
    pages: dict[int, dict[str, Any]] = {}
    headers = ner_data.get("headers", []) or []
    tables = ner_data.get("tables", []) or []
    qr_codes = ner_data.get("qr_codes", []) or []

    # Безопасное создание словарей (игнорируем None-элементы в списках)
    table_by_key = {}
    for t in tables:
        if t is None: continue
        key = (int(t.get("doc_idx") or 0), int(t.get("table_idx") or 0), int(t.get("page") or 0))
        table_by_key[key] = t

    qr_by_key = {}
    qr_by_page_idx = {}
    for q in qr_codes:
        if q is None: continue
        key1 = (int(q.get("doc_idx") or 0), int(q.get("qr_idx") or 0))
        key2 = (int(q.get("page") or 0), int(q.get("qr_idx") or 0))
        qr_by_key[key1] = q
        qr_by_page_idx[key2] = q

    def ensure_page(page_num: int) -> dict[str, Any]:
        if page_num not in pages:
            pages[page_num] = {
                "page": page_num,
                "image_url": f"/output-images/{job_id}/page_{page_num}_original.jpg?v={image_version}",
                "highlights": [],
                "messages": [],
            }
        return pages[page_num]

    for p in (headers or []):
        if p is None: continue
        pn = int(p.get("page") or 0)
        if pn > 0: ensure_page(pn)
    for p in (tables or []):
        if p is None: continue
        pn = int(p.get("page") or 0)
        if pn > 0: ensure_page(pn)
    for p in (qr_codes or []):
        if p is None: continue
        pn = int(p.get("page") or 0)
        if pn > 0: ensure_page(pn)

    for d in (discrepancies or []):
        if d is None: continue
        page = int(d.get("page") or 0)
        if page <= 0: continue

        p = ensure_page(page)
        doc_idx = int(d.get("doc_idx") or 0)
        qr_idx = int(d.get("qr_idx") or 0)
        table_idx = int(d.get("matched_table_idx") or 0)

        qr = qr_by_key.get((doc_idx, qr_idx)) or qr_by_page_idx.get((page, qr_idx))
        if qr:
            qc = qr.get("coords") or {}
            p["highlights"].append({
                "kind": "qr",
                "label": f"QR #{qr_idx or '?'}",
                "x": qc.get("x", qr.get("x", 0)),
                "y": qc.get("y", qr.get("y", 0)),
                "w": qc.get("w", qr.get("w", 0)),
                "h": qc.get("h", qr.get("h", 0)),
            })

        table = table_by_key.get((doc_idx, table_idx, page))
        if table:  # ✅ КРИТИЧЕСКОЕ ИСПРАВЛЕНИЕ
            c = table.get("table_coords", {})
            p["highlights"].append({
                "kind": "table",
                "label": f"Таблица #{table_idx or '?'}",
                "x": c.get("x", 0),
                "y": c.get("y", 0),
                "w": c.get("w", 0),
                "h": c.get("h", 0),
            })
        else:
            # Таблица не найдена в extracted data, пропускаем подсветку
            pass

        details = [f"{f}: табл={tv} / qr={qv}" for f, tv, qv in d.get("diffs", []) or []]
        if d.get("missing_from_table"):
            details.append(f"Нет в таблице (есть в QR): {', '.join(d.get('missing_from_table', []))}")
        if d.get("missing_requisites"):
            details.append(
                f"В таблице неполный набор реквизитов, отсутствуют: {', '.join(d.get('missing_requisites', []))}")
        if d.get("ls_error"):
            ls = d["ls_error"]
            details.append(f"ЛС: шапка={ls.get('header_val')} / qr={ls.get('qr_val')}")

        p["messages"].append({
            "kind": "qr_mismatch",
            "title": f"{d.get('type', 'Несовпадение')} (QR #{qr_idx or '?'} ↔ Таблица #{table_idx or '?'})",
            "text": "; ".join(details) if details else d.get("details", ""),
        })

    for err in formula_result.get("errors", []) or []:
        if err is None: continue
        page = int(err.get("page") or 0)
        if page <= 0: continue
        p = ensure_page(page)
        table = next((t for t in tables if t and t.get("page") == page and t.get("table_idx") == err.get("table_idx")),
                     None)
        if table:
            row_cells = [c for c in table.get("cells_data", []) if c and c.get("row_num") == err.get("row")]
            if row_cells:
                xs = [c["coords"]["x"] for c in row_cells]
                ys = [c["coords"]["y"] for c in row_cells]
                x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
                y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
                p["highlights"].append({
                    "kind": "formula", "x": min(xs), "y": min(ys),
                    "w": max(x2) - min(xs), "h": max(y2) - min(ys)
                })
        msg = "; ".join(
            f"{x.get('formula')}: ожид. {x.get('expected'):.2f}, факт {x.get('actual'):.2f}"
            for x in err.get("errors", []) or [] if x is not None
        )
        p["messages"].append(
            {"kind": "formula_error", "title": f"Таблица {err.get('table_idx')} строка {err.get('row')}", "text": msg})

    result_pages = [pages[k] for k in sorted(pages.keys())]
    return {"pages": result_pages}

# def _run_pipeline(pdf_path: str,job_id: str, *, use_gpu: bool, report_filename: str) -> dict[str, Any]:
#
#     job_img_dir = _get_job_images_dir(job_id)
#
#
#     structures = _run_search(pdf_path, job_img_dir)
#
#     enriched = _run_extract(job_img_dir, structures, use_gpu=use_gpu)
#
#     empty_ner: dict[str, Any] = {"headers": [], "tables": [], "qr_codes": []}
#     if not isinstance(enriched, list):
#         return {"ner": empty_ner}
#     ner_data = _run_ner(enriched)
#
#     discrepancies, stats = validate_qr_vs_tables({"ner": ner_data})
#     tables = ner_data.get("tables", [])  # таблицы уже обогащены cells_data
#     formula_result = check_table_formulas(tables)
#
#     report_path = save_report_to_docx(
#         discrepancies, stats, formula_result, filename=str(REPORTS_DIR / report_filename)
#     )
#     print(f"Отчёт сохранён: {report_path}")
#
#     return {
#         "ner": ner_data,
#         "validation": {
#             "qr_mismatches": stats,
#             "formula_errors": formula_result["stats"]["errors_count"],
#             "status": "ok" if (stats["mismatches"] == 0 and formula_result["stats"]["errors_count"] == 0) else "mismatch_found"
#         },
#         "validation_view": _build_validation_view(
#             ner_data, discrepancies, formula_result,job_id=job_id,  image_version=report_filename
#         ),
#         "report_url": f"/api/report/{report_filename}",
#     }


# def _stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
#     job_img_dir = _get_job_images_dir(job_id)
#     all_pages = []  # Копим страницы для финальной валидации
#
#     try:
#         # 1. Итерируемся по генератору search_structure
#         for page_data in _run_search(pdf_path, job_img_dir, job_id):
#             all_pages.append(page_data)
#             # Мгновенно отправляем страницу в браузер
#             yield json.dumps({"type": "page", "data": page_data}) + "\n"
#
#         # 2. Запускаем OCR и NER только после сбора всех страниц
#         enriched = _run_extract(job_img_dir, all_pages, use_gpu=use_gpu)
#         if not isinstance(enriched, list):
#             yield json.dumps({"type": "error", "msg": "OCR вернул неожиданный результат"}) + "\n"
#             return
#
#         ner_data = _run_ner(enriched)
#
#         # 3. Валидация и формулы (запускаются один раз в конце)
#         discrepancies, stats = validate_qr_vs_tables({"ner": ner_data})
#         tables = ner_data.get("tables", [])
#         formula_result = check_table_formulas(tables)
#
#         # 4. Генерация отчёта
#         save_report_to_docx(
#             discrepancies, stats, formula_result, filename=str(REPORTS_DIR / report_filename)
#         )
#
#         # 5. Отправляем финальный блок с подсветками и ссылкой на отчёт
#         yield json.dumps({
#             "type": "complete",
#             "validation_view": _build_validation_view(
#                 ner_data, discrepancies, formula_result, job_id=job_id, image_version=report_filename
#             ),
#             "report_url": f"/api/report/{report_filename}",
#             "stats": stats
#         }) + "\n"
#
#     except Exception as e:
#         # Если что-то упадёт, отправим ошибку в тот же поток, не ломая уже показанные страницы
#         yield json.dumps({"type": "error", "msg": str(e)}) + "\n"



def _stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
    job_img_dir = _get_job_images_dir(job_id)
    current_doc_header: dict = {}  # Храним данные шапки текущего документа для страниц-продолжений

    try:
        for page_data in _run_search(pdf_path, job_img_dir, job_id):
            is_new = page_data.get("is_new_doc", False)

            # 1. OCR только для этой страницы (заворачиваем в список для совместимости с твоей функцией)
            enriched = _run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
            if not enriched:
                continue
            page_enriched = enriched[0]

            if is_new:
                h = page_enriched.get("header") or {}
                if h:
                    current_header = h.copy()
            else:
                # Продолжение документа: подставляем сохранённую шапку, чтобы NER и валидация её видели
                page_enriched["header"] = current_doc_header.copy()





            # 2. NER только для этой страницы
            ner_page = _run_ner([page_enriched])
            if not ner_page:
                continue

            # # 3. Если это начало нового документа, запоминаем шапку
            # if page_enriched.get("is_new_doc"):
            #     headers = ner_page.get("headers", [])
            #     if headers:
            #         current_doc_header = headers[0]

            # 4. Валидация только для этой страницы
            # Подставляем сохранённую шапку, чтобы продолжения документа видели реквизиты
            page_ner_for_validation = {
                "tables": ner_page.get("tables", []),
                "qr_codes": ner_page.get("qr_codes", []),
                "headers": [current_doc_header] if current_doc_header else []
            }
            discrepancies, stats = validate_qr_vs_tables({"ner": page_ner_for_validation})
            formula_result = check_table_formulas(ner_page.get("tables", []))

            # 5. Собираем готовый объект страницы для фронтенда
            view = _build_validation_view(
                ner_page, discrepancies, formula_result, job_id=job_id, image_version=report_filename
            )
            page_payload = (view["pages"] or [{}])[0]
            page_payload["page"] = page_enriched.get("page")
            page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"

            # 6. Отправляем полностью готовую страницу в браузер
            yield json.dumps({"type": "page", "data": page_payload}) + "\n"

        # Когда все страницы обработаны, отправляем финальный сигнал
        yield json.dumps({"type": "complete", "message": "Все страницы обработаны"}) + "\n"

    except Exception as e:
        import traceback
        traceback.print_exc()
        yield json.dumps({"type": "error", "msg": str(e)}) + "\n"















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
    if not _is_pdf(file.filename, file.content_type):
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

    # Возвращаем поток, а не обычный JSON
    return StreamingResponse(
        _stream_pipeline(str(saved_path), job_id, use_gpu, report_filename),
        media_type="application/x-ndjson"
    )






# @app.post("/api/parse")
# async def parse_pdf(
#     file: UploadFile = File(...),
#     use_gpu: bool = Form(False),
# ):
#     if not file.filename:
#         raise HTTPException(status_code=400, detail="Имя файла пустое")
#
#     if not _is_pdf(file.filename, file.content_type):
#         raise HTTPException(status_code=400, detail="Нужен PDF файл")
#
#     job_id = str(uuid.uuid4())
#     safe_name = Path(file.filename).name
#     saved_path = UPLOADS_DIR / f"{job_id}_{safe_name}"
#
#     try:
#         with saved_path.open("wb") as f:
#             shutil.copyfileobj(file.file, f)
#     finally:
#         await file.close()
#
#     try:
#         report_filename = f"verification_{job_id}.docx"
#         payload = await anyio.to_thread.run_sync(
#             partial(_run_pipeline, str(saved_path), job_id=job_id ,use_gpu=use_gpu, report_filename=report_filename)
#         )
#         return JSONResponse(content={"job_id": job_id, "file": safe_name, **payload})
#     except Exception as e:
#         raise HTTPException(status_code=500, detail=f"Ошибка обработки: {e}") from e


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

