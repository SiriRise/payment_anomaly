# main.py
import os
from contextlib import asynccontextmanager
from functools import partial
import json

import anyio
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, Depends, Security
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.security.api_key import APIKeyHeader

import auth
import db
from ocr_extract import get_easyocr_reader
from pipeline import handle_streaming_pipeline, handle_sync_pipeline  # Импортируем только оркестраторы
from utils import (
    TEMPLATES_DIR,
    OUTPUT_IMAGES_DIR,
    is_pdf,
    # API_KEY_NAME,
    # VALID_API_KEYS
)

# === API-Key Авторизация ===
API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)
VALID_API_KEYS = {"my-super-secret-service-token"}


def verify_api_key(api_key: str = Security(api_key_header)):
    if not api_key or api_key not in VALID_API_KEYS:
        raise HTTPException(
            status_code=401,
            detail="Невалидный или отсутствующий API-Ключ в заголовке X-API-Key",
        )
    return api_key


def warm_spacy() -> None:
    from ner_5_server import warm_spacy as ws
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
    session_id = request.cookies.get("session_id")
    if not auth.get_current_user(session_id):
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(request, "index.html", {"request": request})


@app.post("/api/parse")
async def parse_pdf_stream(
        request: Request,
        file: UploadFile = File(...),  # Показывает FastAPI, что файл нужно брать из тела формы
        use_gpu: bool = Form(False),
):
    current_user = auth.get_current_user(request.cookies.get("session_id"))
    if not current_user:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    if not file.filename or not is_pdf(file.filename, file.content_type):
        raise HTTPException(status_code=400, detail="Неверный формат файла. Требуется PDF.")

    generator = handle_streaming_pipeline(file, current_user["id"], use_gpu)

    return StreamingResponse(generator, media_type="application/x-ndjson")


# === ЧИСТЫЙ REST API (ДЛЯ ДРУГИХ СЕРВИСОВ) ===

@app.post("/api/v1/validate", dependencies=[Depends(verify_api_key)])
async def validate_pdf_api(
        file: UploadFile = File(...),     # Показывает FastAPI, что файл нужно брать из тела формы
        use_gpu: bool = Form(False),):
    if not file.filename or not is_pdf(file.filename, file.content_type):
        raise HTTPException(status_code=400, detail="Неверный формат файла. Требуется PDF.")

    api_user_id = 1

    try:
        result = handle_sync_pipeline(file, api_user_id, use_gpu)
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Внутренняя ошибка обработки: {str(e)}")


# === ВЕБ-АВТОРИЗАЦИЯ ===

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(
        request=request, name="login.html", context={"error": None}
    )


@app.post("/login")
async def login_submit(request: Request, login: str = Form(...), password: str = Form(...)):
    user = auth.authenticate(login, password)
    if user:
        session_id = auth.create_session(user)
        response = RedirectResponse(url="/", status_code=303)
        response.set_cookie(
            key="session_id", value=session_id,
            httponly=True, samesite="lax", max_age=8 * 3600
        )
        return response
    return templates.TemplateResponse(
        request=request, name="login.html", context={"error": "Неверный логин или пароль"}
    )


@app.get("/logout")
async def logout_route(request: Request):
    session_id = request.cookies.get("session_id")
    auth.logout(session_id)
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("session_id")
    return response


@app.get("/checks", response_class=HTMLResponse)
async def checks_history(request: Request):

    session_id = request.cookies.get("session_id")
    current_user = auth.get_current_user(session_id)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    docs_with_users, is_admin = db.get_document_checks_history(current_user["id"])

    return templates.TemplateResponse(
        request=request,
        name="checks.html",
        context={
            "request": request,
            "documents": docs_with_users,
            "is_admin": is_admin,
            "user_login": current_user["login"]
        }
    )


# main.py (Окончательная версия роута)

@app.get("/checks/{doc_id}", response_class=HTMLResponse)
async def check_details(request: Request, doc_id: int):

    session_id = request.cookies.get("session_id")
    current_user = auth.get_current_user(session_id)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    view_data = db.get_document_compiled_view(doc_id, current_user["id"])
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

