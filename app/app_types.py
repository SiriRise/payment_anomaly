# types.py
from enum import StrEnum  # Python 3.11+; для старых: from enum import Enum
from typing import TypedDict, Literal, NotRequired


# === Типы событий для стриминга ===
class EventType(StrEnum):
    STATUS = "status"           # Прогресс обработки
    PAGE_RESULT = "page"        # Данные страницы для отображения
    ERROR = "error"             # Любая ошибка (включая формулы)
    COMPLETE = "complete"       # Обработка завершена


# === Структуры данных для фронтенда ===
class HighlightItem(TypedDict):
    """Элемент подсветки на странице"""
    kind: Literal["qr", "table", "formula"]
    label: NotRequired[str]
    x: float
    y: float
    w: float
    h: float


class MessageItem(TypedDict):
    """Сообщение для пользователя"""
    kind: Literal["qr_mismatch", "formula_error", "general_error"]  # ✅ тут дифференцируем
    title: str
    text: str


class PagePayload(TypedDict):
    """Данные одной страницы для фронтенда"""
    page: int
    image_url: str
    highlights: list[HighlightItem]
    messages: list[MessageItem]


# === Пейлоады для стриминга ===
class StreamStatusPayload(TypedDict):
    type: Literal[EventType.STATUS]
    page: int
    step: Literal["structure", "ocr", "ner", "validation"]
    msg: str


class StreamPagePayload(TypedDict):
    type: Literal[EventType.PAGE_RESULT]
    data: PagePayload


class StreamErrorPayload(TypedDict):
    """Универсальный формат ошибки"""
    type: Literal[EventType.ERROR]
    msg: str
    kind: NotRequired[Literal["formula", "ocr", "ner", "validation", "system"]]  # ✅ опциональная детализация
    page: NotRequired[int]  # если ошибка привязана к странице
    details: NotRequired[dict]  # для сложных кейсов


# === Вспомогательные структуры ===
class CoordsDict(TypedDict, total=False):
    x: float
    y: float
    w: float
    h: float
    row_num: NotRequired[int]


class TableDataDict(TypedDict, total=False):
    doc_idx: int
    table_idx: int
    page: int
    table_coords: CoordsDict
    cells_data: NotRequired[list[dict]]


class QRCodeDict(TypedDict, total=False):
    doc_idx: int
    qr_idx: int
    page: int
    coords: CoordsDict
    x: NotRequired[float]
    y: NotRequired[float]
    w: NotRequired[float]
    h: NotRequired[float]