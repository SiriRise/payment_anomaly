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


def _ensure_project_root() -> None:
    import sys

    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))


def _warm_spacy() -> None:
    from ner_5_server import warm_spacy

    warm_spacy()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await anyio.to_thread.run_sync(partial(get_easyocr_reader, use_gpu=True))
    await anyio.to_thread.run_sync(_warm_spacy)
    yield


app = FastAPI(title="PDF Markup Service", lifespan=lifespan)
app.mount("/output-images", StaticFiles(directory=str(OUTPUT_IMAGES_DIR)), name="output-images")


if os.path.exists("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")


def _is_pdf(filename: str, content_type: str | None) -> bool:
    if content_type and content_type.lower() == "application/pdf":
        return True
    return filename.lower().endswith(".pdf")


def _run_search(pdf_path: str, output_dir: Path, job_id: str) -> Any:
    _ensure_project_root()
    return process_pdf(pdf_path, output_dir, job_id)


def _get_job_images_dir(job_id: str) -> Path:
    job_dir = OUTPUT_IMAGES_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir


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
        if table:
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

def _stream_pipeline(pdf_path: str, job_id: str, use_gpu: bool, report_filename: str):
    job_img_dir = _get_job_images_dir(job_id)
    current_doc_header: dict = {}

    doc_contexts = {}
    tables_cache = defaultdict(list)
    current_doc_idx = None
    try:
        for page_data in _run_search(pdf_path, job_img_dir, job_id):
            is_new = page_data.get("is_new_doc", False)
            page_num = page_data.get("page")
            doc_idx = page_data.get("doc_idx", 0)
            yield json.dumps({
                "type": "status",
                "page": page_num,
                "step": "structure",
                "msg": f"Поиск структур на странице {page_num}"
            }) + "\n"

            yield json.dumps({
                "type": "status",
                "page": page_num,
                "step": "ocr",
                "msg": f"Распознавание данных на странице {page_num}"
            }) + "\n"

            enriched = _run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
            if not enriched:
                continue
            page_enriched = enriched[0]

            if is_new:
                h = page_enriched.get("header") or {}
                if h:
                    current_doc_header = h.copy()
            else:
                page_enriched["header"] = current_doc_header.copy()

            yield json.dumps({
                "type": "status",
                "page": page_num,
                "step": "ner",
                "msg": f"Классификация сущностей на странице {page_num}"
            }) + "\n"

            ner_page = _run_ner([page_enriched])
            if not ner_page:
                continue

            found_headers = ner_page.get("headers", [])
            if found_headers:
                # Берем последнюю найденную шапку (или первую, зависит от логики документа)
                # Обычно шапка одна на документ, так что перезаписываем
                current_doc_header = found_headers[0]
                print(
                    f"[DEBUG] Обновлена шапка для doc_idx={page_enriched.get('doc_idx')}: {current_doc_header.get('extracted_entities', {}).keys()}")


            yield json.dumps({
                "type": "status",
                "page": page_num,
                "step": "validation",
                "msg": f"Валидация данных на странице {page_num}"
            }) + "\n"

            page_ner_for_validation = {
                "tables": ner_page.get("tables", []),
                "qr_codes": ner_page.get("qr_codes", []),
                "headers": [current_doc_header] if current_doc_header else []
            }

            discrepancies, stats = validate_qr_vs_tables({"ner": page_ner_for_validation})

            if doc_idx not in doc_contexts:
                doc_contexts[doc_idx] = {
                    "sumITOG": 0.0,
                    "pending_totals": [],
                    "errors": [],
                    "stats": {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}
                }

            tables_cache[doc_idx].extend(ner_page.get("tables", []))

            ctx = doc_contexts.get(doc_idx)
            formula_ctx = check_table_formulas(ner_page.get("tables", []), doc_contexts[doc_idx])
            if formula_ctx is not doc_contexts[doc_idx]:
                doc_contexts[doc_idx] = formula_ctx

            view = _build_validation_view(
                ner_page, discrepancies, formula_ctx, job_id=job_id, image_version=report_filename
            )
            page_payload = (view["pages"] or [{}])[0]
            page_payload["page"] = page_enriched.get("page")
            page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"

            yield json.dumps({"type": "page", "data": page_payload}) + "\n"

            if is_new and current_doc_idx is not None and current_doc_idx != doc_idx:
                prev_ctx = doc_contexts.get(current_doc_idx)
                if prev_ctx:
                    late_errors = finalize_formula_validation(prev_ctx)
                    if late_errors:
                        doc_tables = tables_cache.get(current_doc_idx, [])
                        for t in doc_tables:
                            t['doc_idx'] = current_doc_idx
                        late_view = _build_validation_view(
                            ner_data={"tables": doc_tables},
                            discrepancies=[],
                            formula_result={"errors": late_errors, "stats": {}},
                            job_id=job_id,
                            image_version=report_filename
                        )
                        yield json.dumps({"type": "formula_errors", "data": late_view}) + "\n"

            current_doc_idx = doc_idx

        # 🔹 ФИНАЛИЗАЦИЯ ВСЕХ ОСТАВШИХСЯ ДОКУМЕНТОВ (не только последнего)
        for doc_idx, ctx in doc_contexts.items():
            if ctx and ctx.get("pending_totals"):
                late_errors = finalize_formula_validation(ctx)
                if late_errors:
                    doc_tables = tables_cache.get(current_doc_idx, [])

                    for t in doc_tables:
                        t['doc_idx'] = doc_idx

                    late_view = _build_validation_view(
                        ner_data={"tables": doc_tables},
                        discrepancies=[],
                        formula_result={"errors": late_errors, "stats": {}},
                        job_id=job_id,
                        image_version=report_filename
                    )
                    yield json.dumps({"type": "formula_errors", "data": late_view}) + "\n"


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

    return StreamingResponse(
        _stream_pipeline(str(saved_path), job_id, use_gpu, report_filename),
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

