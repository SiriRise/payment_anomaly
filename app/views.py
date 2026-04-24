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