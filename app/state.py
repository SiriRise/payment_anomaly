# state.py
from typing import Any


class DocProcessingState:
    """Изолированное состояние обработки документа"""

    def __init__(self, doc_idx: int = 0):
        self.doc_idx = doc_idx
        self.header: dict = {}
        self.sum_itog: float = 0.0
        self.pending_totals: list = []

        # === ДОБАВИЛИ НАКОПЛЕНИЕ РАСХОЖДЕНИЙ ===
        self.discrepancies: list = []

        self.errors: list = []
        self.tables_cache: list = []
        self.stats = {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}
        self.page_with_total: int | None = None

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

        # Очищаем для нового документа
        self.discrepancies = []

        self.errors = []
        self.tables_cache = []
        self.stats = {"tables_checked": 0, "rows_checked": 0, "errors_count": 0}