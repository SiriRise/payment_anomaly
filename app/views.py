# # views.py
# from typing import Any
#
#
# def _normalize_coords(item: dict) -> dict:
#     """Единая точка получения координат: из nested coords или напрямую"""
#     coords = item.get("coords", item)
#     return {
#         "x": float(coords.get("x", 0) or 0),
#         "y": float(coords.get("y", 0) or 0),
#         "w": float(coords.get("w", 0) or 0),
#         "h": float(coords.get("h", 0) or 0),
#     }
#
#
# def _build_highlights_for_discrepancy(
#     d: dict,
#     qr_by_key: dict,
#     qr_by_page_idx: dict,
#     table_by_key: dict,
#     page: int,
#     doc_idx: int
# ) -> list[dict]:
#     """Возвращает список хайлайтов для одного расхождения"""
#     highlights = []
#     qr_idx = int(d.get("qr_idx") or 0)
#     table_idx = int(d.get("matched_table_idx") or 0)
#
#     # QR highlight
#     qr = qr_by_key.get((doc_idx, qr_idx)) or qr_by_page_idx.get((page, qr_idx))
#     if qr:
#         coords = _normalize_coords(qr)
#         highlights.append({
#             "kind": "qr",
#             "severity": d.get("severity", 3),  # ← Пробрасываем уровень
#             "label": f"QR #{qr_idx or '?'}",
#             **coords
#         })
#
#     # Table highlight
#     table = table_by_key.get((doc_idx, table_idx, page))
#     if table:
#         coords = _normalize_coords(table.get("table_coords", {}))
#         highlights.append({
#             "kind": "table",
#             "label": f"Таблица #{table_idx or '?'}",
#             **coords
#         })
#
#     return highlights
#
#
#
# def _build_message_for_discrepancy(d: dict, qr_idx: int, table_idx: int) -> dict:
#     """Возвращает сообщение для одного расхождения"""
#     details = [f"{f}: табл={tv} / qr={qv}" for f, tv, qv in d.get("diffs", []) or []]
#     if d.get("missing_from_table"):
#         details.append(f"Нет в таблице (есть в QR): {', '.join(d.get('missing_from_table', []))}")
#     if d.get("missing_requisites"):
#         details.append(
#             f"В таблице неполный набор реквизитов, отсутствуют: {', '.join(d.get('missing_requisites', []))}")
#     if d.get("ls_error"):
#         ls = d["ls_error"]
#         details.append(f"ЛС: шапка={ls.get('header_val')} / qr={ls.get('qr_val')}")
#
#     return {
#         "kind": "qr_mismatch",
#         "title": f"{d.get('type', 'Несовпадение')} (QR #{qr_idx or '?'} != Таблица #{table_idx or '?'})",
#         "text": "; ".join(details) if details else d.get("details", ""),
#     }
#
#
#
#
# def _build_highlights_for_formula_error(err: dict, tables: list) -> dict | None:
#     """Возвращает хайлайт для ошибки формулы или None"""
#     page = int(err.get("page") or 0)
#     table = next(
#         (t for t in tables if t and t.get("page") == page and t.get("table_idx") == err.get("table_idx")),
#         None
#     )
#     if not table:
#         return None
#
#     row_cells = [c for c in table.get("cells_data", []) if c and c.get("row_num") == err.get("row")]
#     if not row_cells:
#         return None
#
#     xs = [c["coords"]["x"] for c in row_cells]
#     ys = [c["coords"]["y"] for c in row_cells]
#     x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
#     y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
#     x_min, y_min = min(xs), min(ys)
#     x_max, y_max = max(x2), max(y2)
#
#     return {
#         "kind": "formula",
#         "severity": err.get("severity", 3),  # ← Пробрасываем уровень
#         "x": x_min,
#         "y": y_min,
#         "w": x_max - x_min,
#         "h": y_max - y_min
#     }
#
#
#
#
#
#
#
# def _build_validation_view(
#         ner_data: dict,
#         discrepancies: list,
#         formula_result: dict,
#         job_id: str,
#         image_version: str
# ) -> dict[str, list[dict]]:
#     """Собирает данные страницы для фронтенда: хайлайты + сообщения"""
#     if not ner_data:
#         ner_data = {}
#     if not formula_result:
#         formula_result = {}
#
#     pages: dict[int, dict[str, Any]] = {}
#     headers = ner_data.get("headers", []) or []
#     tables = ner_data.get("tables", []) or []
#     qr_codes = ner_data.get("qr_codes", []) or []
#
#     # Индексы для быстрого поиска
#     table_by_key = {}
#     for t in tables:
#         if t is None:
#             continue
#         key = (int(t.get("doc_idx") or 0), int(t.get("table_idx") or 0), int(t.get("page") or 0))
#         table_by_key[key] = t
#
#     qr_by_key = {}
#     qr_by_page_idx = {}
#     for q in qr_codes:
#         if q is None:
#             continue
#         key1 = (int(q.get("doc_idx") or 0), int(q.get("qr_idx") or 0))
#         key2 = (int(q.get("page") or 0), int(q.get("qr_idx") or 0))
#         qr_by_key[key1] = q
#         qr_by_page_idx[key2] = q
#
#     def ensure_page(page_num: int) -> dict[str, Any]:
#         if page_num not in pages:
#             pages[page_num] = {
#                 "page": page_num,
#                 "image_url": f"/output-images/{job_id}/page_{page_num}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": [],
#             }
#         return pages[page_num]
#
#     # Создаём страницы для всех элементов
#     for p in (headers or []):
#         if p is None:
#             continue
#         pn = int(p.get("page") or 0)
#         if pn > 0:
#             ensure_page(pn)
#     for p in (tables or []):
#         if p is None:
#             continue
#         pn = int(p.get("page") or 0)
#         if pn > 0:
#             ensure_page(pn)
#     for p in (qr_codes or []):
#         if p is None:
#             continue
#         pn = int(p.get("page") or 0)
#         if pn > 0:
#             ensure_page(pn)
#
#     # Обработка расхождений QR ↔ Таблица
#     for d in (discrepancies or []):
#         if d is None:
#             continue
#         page = int(d.get("page") or 0)
#         if page <= 0:
#             continue
#
#         p = ensure_page(page)
#         doc_idx = int(d.get("doc_idx") or 0)
#         qr_idx = int(d.get("qr_idx") or 0)
#         table_idx = int(d.get("matched_table_idx") or 0)
#
#         # Хайлайты через хелпер
#         highlights = _build_highlights_for_discrepancy(
#             d, qr_by_key, qr_by_page_idx, table_by_key, page, doc_idx
#         )
#         p["highlights"].extend(highlights)
#
#         # Сообщение через хелпер
#         message = _build_message_for_discrepancy(d, qr_idx, table_idx)
#         p["messages"].append(message)
#
#     # Обработка ошибок формул
#     # for err in formula_result.get("errors", []) or []:
#     #     if err is None:
#     #         continue
#     #     page = int(err.get("page") or 0)
#     #     if page <= 0:
#     #         continue
#     for err in formula_result.get("errors", []) or []:
#         if err is None:
#             continue
#         page_raw = err.get("page")
#         # ✅ Безопасное приведение: '?' → 0, "1" → 1, 1 → 1
#         try:
#             page = int(page_raw) if page_raw is not None and str(page_raw).isdigit() else 0
#         except (ValueError, TypeError):
#             page = 0
#         if page <= 0:
#             continue
#         p = ensure_page(page)
#
#         # Хайлайт через хелпер
#         highlight = _build_highlights_for_formula_error(err, tables)
#         if highlight:
#             p["highlights"].append(highlight)
#
#         # Сообщение
#         msg = "; ".join(
#             f"{x.get('formula')}: ожид. {x.get('expected'):.2f}, факт {x.get('actual'):.2f}"
#             for x in err.get("errors", []) or [] if x is not None
#         )
#         p["messages"].append({
#             "kind": "formula_error",
#             "title": f"Таблица {err.get('table_idx')} строка {err.get('row')}",
#             "text": msg
#         })
#
#     result_pages = [pages[k] for k in sorted(pages.keys())]
#     return {"pages": result_pages}

# views.py
# from typing import Any
#
# def _get_coords(item: dict) -> dict:
#     """Безопасно извлекает координаты, приводя к float."""
#     coords = item.get("coords", item)
#     return {k: float(coords.get(k, 0) or 0) for k in ("x", "y", "w", "h")}
#
#
# def _build_validation_view(
#     ner_data: dict,
#     discrepancies: list,
#     formula_result: dict,
#     job_id: str,
#     image_version: str
# ) -> dict[str, list[dict]]:
#     pages: dict[int, dict[str, Any]] = {}
#
#     # 1. Индексы для быстрого поиска (O(1))
#     qr_codes = ner_data.get("qr_codes") or []
#     tables = ner_data.get("tables") or []
#
#     qr_map = {}
#     for q in qr_codes:
#         if not q: continue
#         doc_idx = int(q.get("doc_idx") or 0)
#         qr_idx = int(q.get("qr_idx") or 0)
#         page = int(q.get("page") or 0)
#         qr_map[(doc_idx, qr_idx)] = q
#         qr_map[(page, qr_idx)] = q  # fallback по странице
#
#     table_map = {}
#     for t in tables:
#         if not t: continue
#         doc_idx = int(t.get("doc_idx") or 0)
#         t_idx = int(t.get("table_idx") or 0)
#         page = int(t.get("page") or 0)
#         table_map[(doc_idx, t_idx, page)] = t
#         table_map[(page, t_idx)] = t  # fallback для формул (у них нет doc_idx)
#
#     # 2. Обработка расхождений (QR vs Таблица/Шапка)
#     for d in discrepancies or []:
#         if not d: continue
#         page = int(d.get("page") or 0)
#         if page <= 0: continue
#
#         # Ленивое создание страницы
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         doc_idx = int(d.get("doc_idx") or 0)
#         qr_idx = d.get("qr_idx")
#         # Валидатор иногда пишет table_idx, иногда matched_table_idx → нормализуем тут
#         table_idx = d.get("table_idx") or d.get("matched_table_idx")
#
#         # --- Highlights ---
#         if qr_idx is not None:
#             qr = qr_map.get((doc_idx, int(qr_idx))) or qr_map.get((page, int(qr_idx)))
#             if qr:
#                 p["highlights"].append({
#                     "kind": "qr",
#                     "severity": d.get("severity", 3),
#                     "label": f"QR #{qr_idx}",
#                     **_get_coords(qr)
#                 })
#
#         if table_idx is not None:
#             t = table_map.get((doc_idx, int(table_idx), page)) or table_map.get((page, int(table_idx)))
#             if t:
#                 coords = t.get("table_coords", {})
#                 p["highlights"].append({
#                     "kind": "table",
#                     "label": f"Таблица #{table_idx}",
#                     **_get_coords(coords)
#                 })
#
#         # --- Message (берём готовый msg из валидатора) ---
#         p["messages"].append({
#             "kind": d.get("type", "discrepancy"),
#             "severity": d.get("severity", 3),
#             "text": d.get("msg", "Обнаружено расхождение")
#         })
#
#     # 3. Обработка ошибок формул
#     formula_errors = (formula_result or {}).get("errors") or []
#     for err in formula_errors:
#         if not err: continue
#         page = int(err.get("page") or 0)
#         if page <= 0: continue
#
#         if page not in pages:
#             pages[page] = {
#                 "page": page,
#                 "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
#                 "highlights": [],
#                 "messages": []
#             }
#         p = pages[page]
#
#         t_idx = err.get("table_idx")
#         row = err.get("row")
#
#         # Ищем таблицу по странице и индексу
#         t = table_map.get((page, int(t_idx)))
#         if t:
#             row_cells = [c for c in t.get("cells_data", []) if c and c.get("row_num") == row]
#             if row_cells:
#                 xs = [c["coords"]["x"] for c in row_cells]
#                 ys = [c["coords"]["y"] for c in row_cells]
#                 x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
#                 y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
#                 p["highlights"].append({
#                     "kind": "formula",
#                     "severity": 3,
#                     "x": min(xs), "y": min(ys),
#                     "w": max(x2) - min(xs), "h": max(y2) - min(ys)
#                 })
#
#         err_text = "; ".join(
#             f"{x.get('formula')}: ожид. {x.get('expected'):.2f}, факт {x.get('actual'):.2f}"
#             for x in err.get("errors", []) if x
#         )
#         p["messages"].append({
#             "kind": "formula_error",
#             "severity": 4,
#             "text": err_text,
#             "title": f"Ошибка формулы (Таблица {t_idx}, строка {row})"
#         })
#
#     return {"pages": [pages[k] for k in sorted(pages.keys())]}


# views.py
from typing import Any


def _format_location(ctx: dict) -> str:
    """Собирает читаемую локацию из доступных полей контекста"""
    parts = []
    if ctx.get("doc_idx") is not None: parts.append(f"Док. {ctx['doc_idx']}")
    if ctx.get("page") is not None: parts.append(f"Стр. {ctx['page']}")
    if ctx.get("qr_idx") is not None: parts.append(f"QR #{ctx['qr_idx']}")
    if ctx.get("table_idx") is not None: parts.append(f"Табл. {ctx['table_idx']}")
    if ctx.get("row") is not None: parts.append(f"Строка {ctx['row']}")
    return ", ".join(parts) + ": " if parts else ""




def _get_coords(item: dict) -> dict:
    """Безопасно извлекает координаты, приводя к float."""
    coords = item.get("coords", item)
    return {k: float(coords.get(k, 0) or 0) for k in ("x", "y", "w", "h")}


def _build_validation_view(
    ner_data: dict,
    discrepancies: list,
    formula_result: dict,
    job_id: str,
    image_version: str
) -> dict[str, list[dict]]:
    pages: dict[int, dict[str, Any]] = {}

    # 1. Индексы для быстрого поиска (O(1))
    qr_codes = ner_data.get("qr_codes") or []
    tables = ner_data.get("tables") or []

    qr_map = {}
    for q in qr_codes:
        if not q: continue
        doc_idx = int(q.get("doc_idx") or 0)
        qr_idx = int(q.get("qr_idx") or 0)
        page = int(q.get("page") or 0)
        qr_map[(doc_idx, qr_idx)] = q
        qr_map[(page, qr_idx)] = q  # fallback по странице

    table_map = {}
    for t in tables:
        if not t: continue
        doc_idx = int(t.get("doc_idx") or 0)
        t_idx = int(t.get("table_idx") or 0)
        page = int(t.get("page") or 0)
        table_map[(doc_idx, t_idx, page)] = t
        table_map[(page, t_idx)] = t  # fallback для формул

    # 2. Обработка расхождений (QR vs Таблица/Шапка)
    for d in discrepancies or []:
        if not d: continue
        page = int(d.get("page") or 0)
        if page <= 0: continue

        if page not in pages:
            pages[page] = {
                "page": page,
                "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
                "highlights": [],
                "messages": []
            }
        p = pages[page]

        doc_idx = int(d.get("doc_idx") or 0)
        qr_idx = d.get("qr_idx")
        table_idx = d.get("table_idx") or d.get("matched_table_idx")

        # --- Highlights ---
        if qr_idx is not None:
            qr = qr_map.get((doc_idx, int(qr_idx))) or qr_map.get((page, int(qr_idx)))
            if qr:
                p["highlights"].append({
                    "kind": "qr",
                    "severity": d.get("severity", 3),
                    "label": f"QR #{qr_idx}",
                    **_get_coords(qr)
                })

        if table_idx is not None:
            t = table_map.get((doc_idx, int(table_idx), page)) or table_map.get((page, int(table_idx)))
            if t:
                p["highlights"].append({
                    "kind": "table",
                    "severity": d.get("severity", 3),
                    "label": f"Таблица #{table_idx}",
                    **_get_coords(t.get("table_coords", {}))
                })

        # --- Message (берём готовый msg из валидатора) ---
        # p["messages"].append({
        #     "kind": d.get("type", "discrepancy"),
        #     "severity": d.get("severity", 3),
        #     "text": d.get("msg", "Обнаружено расхождение")
        # })
        loc = _format_location(d)
        p["messages"].append({
            "kind": d.get("type", "discrepancy"),
            "severity": d.get("severity", 3),
            "text": f"{loc}\n{d.get('msg', 'Обнаружено расхождение')}"
        })

    # 3. Обработка ошибок формул
    formula_errors = (formula_result or {}).get("errors") or []
    for err in formula_errors:
        if not err: continue
        page = int(err.get("page") or 0)
        if page <= 0: continue

        if page not in pages:
            pages[page] = {
                "page": page,
                "image_url": f"/output-images/{job_id}/page_{page}_original.jpg?v={image_version}",
                "highlights": [],
                "messages": []
            }
        p = pages[page]

        t_idx = err.get("table_idx")
        row = err.get("row")

        # Хайлайт: 1 рамка на всю строку (независимо от кол-ва формул)
        t = table_map.get((page, int(t_idx))) if t_idx else None
        if t:
            row_cells = [c for c in t.get("cells_data", []) if c and c.get("row_num") == row]
            if row_cells:
                xs = [c["coords"]["x"] for c in row_cells]
                ys = [c["coords"]["y"] for c in row_cells]
                x2 = [c["coords"]["x"] + c["coords"]["w"] for c in row_cells]
                y2 = [c["coords"]["y"] + c["coords"]["h"] for c in row_cells]
                p["highlights"].append({
                    "kind": "formula",
                    "severity": 4,  # формулы всегда средней/высокой важности
                    "x": min(xs), "y": min(ys),
                    "w": max(x2) - min(xs), "h": max(y2) - min(ys)
                })

        # Сообщения: добавляем каждое нарушение отдельно (как в QR)
        # for e in err.get("errors", []):
        #     p["messages"].append({
        #         "kind": e.get("type", "formula_mismatch"),
        #         "severity": e.get("severity", 4),
        #         "text": e.get("msg", "Ошибка формулы"),
        #         # Опционально: сырые данные для тултипов/экспорта
        #         "meta": {
        #             "expected": e.get("expected"),
        #             "actual": e.get("actual"),
        #             "diff": e.get("diff"),
        #             "row": row,
        #             "table_idx": t_idx
        #         }
        #     })

        loc = _format_location(err)
        for e in err.get("errors", []):
            p["messages"].append({
                "kind": e.get("type", "formula_mismatch"),
                "severity": e.get("severity", 4),
                "text": f"{loc}\n{e.get('msg', 'Ошибка формулы')}",
                "meta": {
                    "expected": e.get("expected"),
                    "actual": e.get("actual"),
                    "diff": e.get("diff"),
                    "row": row,
                    "table_idx": t_idx
                }
            })


    return {"pages": [pages[k] for k in sorted(pages.keys())]}