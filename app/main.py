import os
from contextlib import asynccontextmanager
from functools import partial
import json

import anyio
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import db
from ocr_extract import get_easyocr_reader
from pipeline import handle_streaming_pipeline, handle_sync_pipeline
from utils import TEMPLATES_DIR, OUTPUT_IMAGES_DIR, is_pdf


def warm_spacy() -> None:
    from ner_server import warm_spacy as ws
    ws()


@asynccontextmanager
async def lifespan(_: FastAPI):
    await anyio.to_thread.run_sync(partial(get_easyocr_reader, use_gpu=True))
    await anyio.to_thread.run_sync(warm_spacy)
    yield


app = FastAPI(title="PDF Markup & Validation Service", lifespan=lifespan)
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

app.mount("/output-images", StaticFiles(directory=str(OUTPUT_IMAGES_DIR)), name="output-images")
if os.path.exists("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    user_id = request.cookies.get("user_id")
    if not user_id:
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request, "index.html", {"request": request})


@app.post("/api/parse")
async def parse_pdf_stream(
        request: Request,
        file: UploadFile = File(...),
        use_gpu: bool = Form(False),
):
    user_id_str = request.cookies.get("user_id")
    if not user_id_str:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    if not file.filename or not is_pdf(file.filename, file.content_type):
        raise HTTPException(status_code=400, detail="Неверный формат файла. Требуется PDF.")

    generator = handle_streaming_pipeline(file, int(user_id_str), use_gpu)
    return StreamingResponse(generator, media_type="application/x-ndjson")


@app.post("/api/v1/validate")
async def validate_pdf_api(
        file: UploadFile = File(...),
        use_gpu: bool = Form(False)
):
    if not file.filename or not is_pdf(file.filename, file.content_type):
        raise HTTPException(status_code=400, detail="Неверный формат файла. Требуется PDF.")

    api_user_id = 1

    try:
        result = handle_sync_pipeline(file, api_user_id, use_gpu)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Внутренняя ошибка обработки: {str(e)}")


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="login.html", context={"error": None}
    )

@app.post("/login")
async def login_submit(request: Request, login: str = Form(...), password: str = Form(...)):
    user = db.authenticate(login, password)
    if user:
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(
            key="user_id", value=str(user.id),
            httponly=True, samesite="lax", max_age=8 * 3600
        )
        return response
    return templates.TemplateResponse(
        request=request, name="login.html", context={"error": "Неверный логин или пароль"}
    )

@app.get("/logout")
async def logout_route():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("user_id")
    return response

@app.get("/checks", response_class=HTMLResponse)
async def checks_history(request: Request):
    user_id_str = request.cookies.get("user_id")
    if not user_id_str:
        return RedirectResponse(url="/login", status_code=303)

    user_id = int(user_id_str)
    docs_with_users, is_admin = db.get_document_checks_history(user_id)

    user_obj = db.get_user_by_id(user_id)
    user_login = user_obj.login if user_obj else "Пользователь"

    return templates.TemplateResponse(
        request=request,
        name="checks.html",
        context={
            "request": request,
            "documents": docs_with_users,
            "is_admin": is_admin,
            "user_login": user_login
        }
    )


@app.get("/checks/{doc_id}", response_class=HTMLResponse)
async def check_details(request: Request, doc_id: int):
    user_id_str = request.cookies.get("user_id")
    if not user_id_str:
        return RedirectResponse(url="/login", status_code=303)

    view_data = db.get_document_compiled_view(doc_id, int(user_id_str))
    if not view_data:
        raise HTTPException(status_code=403, detail="Доступ запрещен или документ не найден")

    page_map_json = json.dumps({str(p["page"]): p for p in view_data["pages"]})

    return templates.TemplateResponse(
        request=request,
        name="check_detail.html",
        context={
            "request": request,
            "doc_id": doc_id,
            "filename": view_data["filename"],
            "page_map_json": page_map_json
        }
    )


# main.py (Добавьте эти эндпоинты к GET-запросам)

@app.get("/statistics", response_class=HTMLResponse)
async def statistics_page(request: Request):
    """Отображает интерактивную страницу дашборда статистики."""
    user_id = request.cookies.get("user_id")
    if not user_id:
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request, "statistics.html", {"request": request})


@app.get("/api/v1/statistics")
async def get_statistics_api(request: Request, start_date: str, end_date: str):
    """Возвращает JSON со статистикой для динамического обновления графиков."""
    user_id = request.cookies.get("user_id")
    if not user_id:
        raise HTTPException(status_code=401, detail="Требуется авторизация")

    try:
        stats = db.get_anomalies_statistics(start_date, end_date)
        return stats
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Ошибка обработки дат или БД: {str(e)}")