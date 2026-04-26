import json
from logging import DEBUG

import fitz
import cv2
import numpy as np
from pathlib import Path
from pyzbar.pyzbar import decode


KERNEL = np.ones((2, 2), np.uint8)

def has_document_header(img_cv, qr_codes=None):
    h, w = img_cv.shape[:2]
    page_area = float(max(1, h * w))
    qr_codes = qr_codes or []

    max_ratio = 0.0
    for qr in qr_codes:
        qw = float(max(0, qr.get("w", 0)))
        qh = float(max(0, qr.get("h", 0)))
        qr_area = qw * qh
        max_ratio = max(max_ratio, qr_area / page_area)

    has_header = max_ratio >= 0.015
    print("МАКС РАТАТИО",max_ratio)

    return has_header, 0


def find_qr_codes(img_cv):

    qr_codes = []

    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY_INV)
    closed = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, KERNEL, iterations=2)
    restored = cv2.bitwise_not(closed)
    decoded_objects = decode(restored)

    for obj in decoded_objects:
        x, y, w_rect, h_rect = obj.rect
        factor = 1
        qr_codes.append({
            'type': obj.type,
            'x': int(x / factor),
            'y': int(y / factor),
            'w': int(w_rect / factor),
            'h': int(h_rect / factor)
        })
        print(f"НАЙДЕН QR")
    return qr_codes


def find_tables(img_cv):
    gray = cv2.cvtColor(img_cv, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (30, 1))
    h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel, iterations=1)

    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 30))
    v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel, iterations=1)

    intersections = cv2.bitwise_and(h_lines, v_lines)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    intersections_dilated = cv2.dilate(intersections, kernel, iterations=2)

    v_contours, _ = cv2.findContours(v_lines, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    v_lines_clean = np.zeros_like(v_lines)

    for cnt in v_contours:
        x, y, w, h = cv2.boundingRect(cnt)
        top_roi = intersections_dilated[y:y + 10, x:x + w]
        bottom_roi = intersections_dilated[y + h - 10:y + h, x:x + w]
        has_top = cv2.countNonZero(top_roi) > 0
        has_bottom = cv2.countNonZero(bottom_roi) > 0
        if has_top and has_bottom:
            cv2.drawContours(v_lines_clean, [cnt], -1, (255), -1)

    v_lines = v_lines_clean
    table_mask = cv2.add(h_lines, v_lines)

    contours, _ = cv2.findContours(table_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    tables = []
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        min_width = img_cv.shape[1] * 0.2
        min_height = img_cv.shape[0] * 0.01
        if w > min_width and h > min_height:
            tables.append((x, y, w, h))
            print(f"Таблица: {w}x{h}")

    tables = sorted(tables, key=lambda k: k[1])
    print(f"Найдено таблиц: {len(tables)}")
    return tables


def find_cells_in_table(table_img):
    gray = cv2.cvtColor(table_img, cv2.COLOR_BGR2GRAY)
    _, binary = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)

    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, 15))
    h_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, h_kernel, iterations=1)
    v_lines = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel, iterations=1)
    grid = cv2.add(h_lines, v_lines)

    _, cells_mask = cv2.threshold(grid, 10, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(cells_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    cells = []
    table_h, table_w = table_img.shape[:2]

    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        if w < 30 or h < 20:
            continue
        if w > table_w * 0.95 and h > table_h * 0.95:
            continue

        margin = 2
        has_top = cv2.countNonZero(h_lines[y - margin:y + margin, x:x + w]) > 5 if y >= margin else False
        has_bottom = cv2.countNonZero(
            h_lines[y + h - margin:y + h + margin, x:x + w]) > 5 if y + h + margin <= table_h else False
        has_left = cv2.countNonZero(v_lines[y:y + h, x - margin:x + margin]) > 5 if x >= margin else False
        has_right = cv2.countNonZero(
            v_lines[y:y + h, x + w - margin:x + w + margin]) > 5 if x + w + margin <= table_w else False

        if (has_top and has_bottom) or (has_left and has_right):
            cells.append({'x': x, 'y': y, 'w': w, 'h': h})

    cells = group_cells_by_rows(cells, row_threshold=15)
    return cells


def group_cells_by_rows(cells, row_threshold=15):
    """Возвращает плоский список ячеек с row_num, col_num, cell_idx."""
    if not cells:
        return []

    cells_sorted = sorted(cells, key=lambda k: k['y'])
    rows = []
    current_row = [cells_sorted[0]]

    for i in range(1, len(cells_sorted)):
        if abs(cells_sorted[i]['y'] - current_row[-1]['y']) <= row_threshold:
            current_row.append(cells_sorted[i])
        else:
            rows.append(current_row)
            current_row = [cells_sorted[i]]
    rows.append(current_row)

    result = []
    cell_idx = 1
    for row_num, row in enumerate(rows, 1):
        row_sorted = sorted(row, key=lambda k: k['x'])
        for col_num, cell in enumerate(row_sorted, 1):
            cell['row_num'] = row_num
            cell['col_num'] = col_num
            cell['cell_idx'] = cell_idx
            result.append(cell)
            cell_idx += 1
    return result


# def map_logical_columns(flat_cells, x_tolerance=12.0):
#     if not flat_cells:
#         return flat_cells
#
#     rows_map = {}
#     for cell in flat_cells:
#         rows_map.setdefault(cell['row_num'], []).append(cell)
#
#     ref_cells = max(rows_map.values(), key=len)
#     ref_lefts = sorted([c['x'] for c in ref_cells])
#
#     for cell in flat_cells:
#         cx = cell['x']
#         right_edge = cx + cell['w']
#
#         best_col = 1
#         min_dist = float('inf')
#         for idx, ref_x in enumerate(ref_lefts, 1):
#             dist = abs(cx - ref_x)
#             if dist < min_dist:
#                 min_dist = dist
#                 best_col = idx
#         cell['col_num'] = best_col
#
#         # 🔧 Фикс: строгое пересечение по левой границе
#         span = sum(1 for ref_x in ref_lefts
#                    if ref_x >= cx - x_tolerance and ref_x < right_edge - x_tolerance)
#         cell['colspan'] = max(1, span)
#
#     return flat_cells


# def map_logical_columns(flat_cells, x_tolerance=None):
#     if not flat_cells:
#         return flat_cells
#
#     rows_map = {}
#     for cell in flat_cells:
#         rows_map.setdefault(cell['row_num'], []).append(cell)
#
#     # Эталонная строка = самая "полная" (обычно тело таблицы)
#     ref_cells = max(rows_map.values(), key=len)
#     ref_lefts = sorted([c['x'] for c in ref_cells])
#
#     # 📏 Динамический допуск: 20% от средней ширины колонки (мин. 10px)
#     if len(ref_lefts) > 1:
#         avg_col_w = (ref_lefts[-1] - ref_lefts[0]) / (len(ref_lefts) - 1)
#         tol = x_tolerance if x_tolerance is not None else max(10.0, avg_col_w * 0.2)
#     else:
#         tol = x_tolerance if x_tolerance is not None else 15.0
#
#     for cell in flat_cells:
#         cx = cell['x']
#         right_edge = cx + cell['w']
#
#         # 1. Определяем стартовую колонку
#         best_col = 1
#         min_dist = float('inf')
#         for idx, ref_x in enumerate(ref_lefts, 1):
#             dist = abs(cx - ref_x)
#             if dist < min_dist:
#                 min_dist = dist
#                 best_col = idx
#         cell['col_num'] = best_col
#
#         # 2. Считаем colspan: сколько левых границ эталонных колонок попадают в ширину ячейки
#         span = 0
#         for ref_x in ref_lefts:
#             # ref_x должен быть >= начала ячейки и < конца (с учётом допуска)
#             if cx - tol <= ref_x < right_edge - tol:
#                 span += 1
#
#         cell['colspan'] = max(1, span)
#
#         # 🐛 Отладка только для строки "ВСЕГО"
#         if "всего" in str(cell.get('text', '')).lower():
#             print(f"[DEBUG ВСЕГО] cx={cx:.1f}, right={right_edge:.1f}, tol={tol:.1f}")
#             print(f"  ref_lefts={ref_lefts}")
#             print(f"  Попало в диапазон: {span} → colspan={cell['colspan']}")
#
#     return flat_cells


def map_logical_columns(flat_cells, x_tolerance=None):
    if not flat_cells:
        return flat_cells

    rows_map = {}
    for cell in flat_cells:
        rows_map.setdefault(cell['row_num'], []).append(cell)

    # Глобальный кэш для родительского эталона (хранится в самой функции)
    if not hasattr(map_logical_columns, 'parent_ref_lefts'):
        map_logical_columns.parent_ref_lefts = None
        map_logical_columns.parent_boundaries = None

    # Получаем границы текущей таблицы
    current_boundaries = sorted(set([c['x'] for c in flat_cells]))

    # Проверяем, является ли текущая таблица продолжением родительской
    is_continuation = False
    if map_logical_columns.parent_boundaries is not None:
        # Если все границы текущей таблицы есть в родительской
        match_count = 0
        for cb in current_boundaries:
            for pb in map_logical_columns.parent_boundaries:
                if abs(cb - pb) <= 10:
                    match_count += 1
                    break
        if match_count == len(current_boundaries):
            is_continuation = True

    if is_continuation and map_logical_columns.parent_ref_lefts is not None:
        # Используем родительский эталон
        ref_lefts = map_logical_columns.parent_ref_lefts
    else:
        # Вычисляем эталон как обычно
        ref_cells = max(rows_map.values(), key=len)
        ref_lefts = sorted([c['x'] for c in ref_cells])

        # Сохраняем как родительский эталон для будущих продолжений
        map_logical_columns.parent_ref_lefts = ref_lefts
        map_logical_columns.parent_boundaries = current_boundaries

    # ... дальше ваш код без изменений (вычисление tol, col_num, colspan) ...
    if len(ref_lefts) > 1:
        avg_col_w = (ref_lefts[-1] - ref_lefts[0]) / (len(ref_lefts) - 1)
        tol = x_tolerance if x_tolerance is not None else max(10.0, avg_col_w * 0.2)
    else:
        tol = x_tolerance if x_tolerance is not None else 15.0

    for cell in flat_cells:
        cx = cell['x']
        right_edge = cx + cell['w']

        best_col = 1
        min_dist = float('inf')
        for idx, ref_x in enumerate(ref_lefts, 1):
            dist = abs(cx - ref_x)
            if dist < min_dist:
                min_dist = dist
                best_col = idx
        cell['col_num'] = best_col

        span = 0
        for ref_x in ref_lefts:
            if cx - tol <= ref_x < right_edge - tol:
                span += 1
        cell['colspan'] = max(1, span)

    return flat_cells



def draw_table_debug(table_img, rows, output_path, table_idx=0):
    """Рисует отладочную визуализацию: сетка, col_num, colspan, проблемы."""
    import cv2
    import numpy as np

    debug = table_img.copy()
    h, w = debug.shape[:2]

    # Цвета для разных col_num (циклически)
    COLORS = [
        (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0),
        (255, 0, 255), (0, 255, 255), (128, 0, 255), (0, 128, 255),
        (255, 128, 0), (128, 255, 0), (128, 0, 128), (0, 128, 128),
        (255, 165, 0), (165, 42, 42), (128, 128, 128)
    ]

    # 1️⃣ Рисуем ячейки с подписями
    for row in rows:
        for cell in row['cells']:
            x, y, cw, ch = cell['x'], cell['y'], cell['w'], cell['h']
            col = cell.get('col_num', 0)
            span = cell.get('colspan', 1)

            # Цвет рамки по col_num
            color = COLORS[(col - 1) % len(COLORS)] if col > 0 else (128, 128, 128)
            thickness = 2 if span > 1 else 1  # Жирная рамка для объединённых

            cv2.rectangle(debug, (x, y), (x + cw, y + ch), color, thickness)

            # Подпись: "кол:спэн"
            label = f"{col}:{span}" if span > 1 else f"{col}"
            cv2.putText(debug, label, (x + 3, y + 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.4, color, 1)

    # 2️⃣ Рисуем эталонные колонки (пунктиром по первой строке)
    if rows:
        ref_cells = sorted(rows[0]['cells'], key=lambda c: c['x'])
        for i, cell in enumerate(ref_cells, 1):
            cx = cell['x'] + cell['w'] // 2
            cv2.line(debug, (cx, 0), (cx, h), (200, 200, 200), 1, cv2.LINE_AA)
            if i <= 5:  # Подписи только для первых 5 колонок
                cv2.putText(debug, f"↑{i}", (cx - 8, 12),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, (200, 200, 200), 1)

    # 3️⃣ Заголовок с инфо
    max_col = max((c.get('col_num', 0) + c.get('colspan', 1) - 1
                   for r in rows for c in r['cells']), default=0)
    cv2.putText(debug, f"Table #{table_idx} | MaxCol: {max_col} | Rows: {len(rows)}",
                (10, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

    # 4️⃣ Легенда в углу
    legend_y = h - 10
    cv2.putText(debug, "Legend: [col:span] | Gray=grid | Thick=merged",
                (10, legend_y), cv2.FONT_HERSHEY_SIMPLEX, 0.35, (180, 180, 180), 1)

    cv2.imwrite(output_path, debug)
    print(f"💾 Debug saved: {output_path}")






def process_pdf(pdf_path: str, output_dir: Path, job_id: str):
    doc = fitz.open(pdf_path)
    zoom = 420 / 72
    mat = fitz.Matrix(zoom, zoom)

    current_doc_idx = 0
    last_doc_id = None

    for page_num, page in enumerate(doc, 1):
        print(f"\n{'=' * 70}")
        print(f"📄 СТРАНИЦА {page_num}")
        print('=' * 70)

        pix = page.get_pixmap(matrix=mat)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape((pix.height, pix.width, 3))
        img_cv = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

        cv2.imwrite(str(output_dir / f"page_{page_num}_original.jpg"), img_cv)

        qr_codes = find_qr_codes(img_cv)

        tables = find_tables(img_cv)

        has_header, _ = has_document_header(img_cv, qr_codes=qr_codes)

        header_y = 0

        if has_header and tables:
            current_doc_idx += 1
            content_y = tables[0][1]
            print(f"Новый документ {current_doc_idx}")
        else:
            content_y = 0
            print(f"Продолжение документа {current_doc_idx}")

        page_results = {
            'page': page_num,
            'doc_idx': current_doc_idx,
            'is_new_doc': has_header,
            'header_y': header_y,
            'content_y': content_y,
            'header': {},
            'tables': [],
            'qr_codes': qr_codes,
            'image_url': f"/output-images/{job_id}/page_{page_num}_original.jpg",

        }

        for table_idx, (x, y, w, h) in enumerate(tables, 1):
            print(f"ТАБЛИЦА {table_idx}")
            table_img = img_cv[y:y + h, x:x + w]
            cells = find_cells_in_table(table_img)



            # ✅ Применяем координатный маппинг (обновляет col_num на основе x-координат)
            cells = map_logical_columns(cells, x_tolerance=12.0)

            # ✅ Отладочная визуализация (если нужно)
            DEBUG_VIS = True
            if DEBUG_VIS:
                # Временная группировка только для отрисовки
                from itertools import groupby
                rows_for_debug = [
                    {'row_num': k, 'cells': list(g)}
                    for k, g in groupby(sorted(cells, key=lambda c: c['row_num']), key=lambda c: c['row_num'])
                ]
                debug_path = output_dir / f"debug_page{page_num}_table{table_idx}.jpg"
                draw_table_debug(table_img, rows_for_debug, str(debug_path), table_idx)

            print(f"   Найдено ячеек: {len(cells)}")

            table_result = {
                'table_idx': table_idx,
                'x': x, 'y': y, 'w': w, 'h': h,
                'rows': []
            }

            rows_map = {}
            for cell in cells:
                rows_map.setdefault(cell['row_num'], []).append(cell)

            for row_num in sorted(rows_map.keys()):
                row_cells = sorted(rows_map[row_num], key=lambda c: c['col_num'])
                row_result = {'row_num': row_num, 'cells': []}
                for cell in row_cells:
                    abs_x = x + cell['x']
                    abs_y = y + cell['y']
                    row_result['cells'].append({
                        'cell_idx': cell['cell_idx'],
                        'col_num': cell['col_num'],
                        'colspan': cell.get('colspan', 1),
                        'abs_x': abs_x,
                        'abs_y': abs_y,
                        'w': cell['w'],
                        'h': cell['h']
                    })
                    cv2.rectangle(table_img, (cell['x'], cell['y']),
                                  (cell['x'] + cell['w'], cell['y'] + cell['h']), (255, 0, 0), 1)
                table_result['rows'].append(row_result)

            page_results['tables'].append(table_result)
        json_string = json.dumps(page_results)

        # Записываем строку в файл
        with open('data.json', 'w', encoding='utf-8') as f:
            f.write(json_string)

        yield page_results

    doc.close()


