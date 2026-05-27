# utils.py
import json
import logging
import sys
from pathlib import Path

# Определение путей проекта
SERVICE_ROOT = Path(__file__).resolve().parent  # папка, где лежат app_types.py, main.py и т.д.
PROJECT_ROOT = SERVICE_ROOT.parent

UPLOADS_DIR = PROJECT_ROOT / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

REPORTS_DIR = PROJECT_ROOT / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

OUTPUT_IMAGES_DIR = PROJECT_ROOT / "output_images"
OUTPUT_IMAGES_DIR.mkdir(parents=True, exist_ok=True)

TEMPLATES_DIR = PROJECT_ROOT / "templates"

# API_KEY_NAME = ''
# VALID_API_KEYS =''


# === Настройка логирования ===
def setup_logging():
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

    # Применяем настройки к логерам uvicorn
    for uvicorn_logger_name in ("uvicorn.access", "uvicorn.error"):
        ul = logging.getLogger(uvicorn_logger_name)
        ul.handlers = [file_handler, console_handler]
        ul.propagate = False


# Инициализируем логирование при импорте модуля
setup_logging()


# === Вспомогательные функции ===
def json_line(event_type: str, page: int = None, step: str = None, msg: str = None, data: dict = None, message: str = None) -> str:
    """Формирование JSON-строки события для стриминга"""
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
    if str(PROJECT_ROOT) not in sys.path:
        sys.path.insert(0, str(PROJECT_ROOT))


def is_pdf(filename: str, content_type: str | None) -> bool:
    if content_type and content_type.lower() == "application/pdf":
        return True
    return filename.lower().endswith(".pdf")


def get_job_images_dir(job_id: any) -> Path:
    job_dir = OUTPUT_IMAGES_DIR / str(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    return job_dir