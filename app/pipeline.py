# # pipeline.py
# import logging
# import json
# import shutil
# import time  # Стандартная библиотека для замера времени выполнения
# from pathlib import Path
# from datetime import datetime
# from typing import Any
#
# import fitz
# from fastapi import UploadFile
#
# import db
# from app_types import EventType
# from state import DocProcessingState
# from ocr_extract import enrich_structures_with_ocr
# from validate_3 import run_full_validation, check_table_formulas, finalize_formula_validation
# from search_structure import process_pdf
# from views import _build_validation_view
# from utils import ensure_project_root, get_job_images_dir, json_line, UPLOADS_DIR
#
# logger = logging.getLogger(__name__)
#
# # === Шаги обработки данных (OCR, NER, Поиск структур) ===
# def run_search(pdf_path: str, output_dir: Path, job_id: str) -> Any:
#     ensure_project_root()
#     return process_pdf(pdf_path, output_dir, job_id)
#
# def run_ner(pages: list) -> dict:
#     from ner_5_server import ner_from_pages
#     return ner_from_pages(pages)
#
# def run_extract(img_folder: str, structures: Any, *, use_gpu: bool) -> Any:
#     if not isinstance(structures, list):
#         return structures
#     return enrich_structures_with_ocr(
#         structures, images_folder=str(img_folder), max_workers=4, use_gpu=use_gpu
#     )
#
# def get_pdf_page_count(pdf_path: str) -> int:
#     try:
#         with fitz.open(pdf_path) as doc:
#             return len(doc)
#     except Exception as e:
#         logger.warning(f"Не удалось прочитать количество страниц PDF: {e}")
#         return 0
#
# # === Логика обработки страниц документа ===
#
# def process_single_page(
#     page_enriched: dict,
#     ner_page: dict,
#     state: DocProcessingState,
#     job_id: str,
#     image_version: str = ""
# ) -> dict:
#     current_page_num = page_enriched.get("page", 0)
#
#     found_headers = ner_page.get("headers", [])
#     if found_headers:
#         state.update_header(found_headers[0])
#
#     page_ner_for_validation = {
#         "tables": ner_page.get("tables", []),
#         "qr_codes": ner_page.get("qr_codes", []),
#         "headers": [state.header] if state.header else []
#     }
#     discrepancies, _ = run_full_validation({"ner": page_ner_for_validation})
#
#     state.discrepancies.extend(discrepancies)
#
#
#     state.add_tables(ner_page.get("tables", []))
#
#     check_table_formulas(ner_page.get("tables", []), state)
#     if state.pending_totals:
#         state.page_with_total = int(state.pending_totals[-1].get("page", 0))
#
#     current_page_formula_errors = [
#         e for e in state.errors if str(e.get("page", "")) == str(current_page_num)
#     ]
#     current_formula_result = {"errors": current_page_formula_errors, "stats": state.stats}
#
#     view = _build_validation_view(
#         ner_page, discrepancies, current_formula_result, job_id=job_id, image_version=image_version
#     )
#     page_payload = next(
#         (p for p in view["pages"] if p.get("page") == current_page_num),
#         {"page": current_page_num, "highlights": [], "messages": []}
#     )
#     page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"
#     return page_payload
#
#
# def flush_document_buffer(
#     buffer: list[dict],
#     state: DocProcessingState,
#     job_id: str,
#     image_version: str
# ) -> list[str]:
#     if not buffer:
#         return []
#
#     if state.pending_totals or state.tables_cache:
#         pt = state.pending_totals[0].get("page")
#         target_page = int(pt) if str(pt).isdigit() else None
#     else:
#         target_page = None
#
#     late_errors = []
#     if state.pending_totals or state.tables_cache:
#         # late_errors = finalize_formula_validation(state.to_validation_context())
#         late_errors = finalize_formula_validation(state)
#     if late_errors and target_page is not None:
#         err_view = _build_validation_view(
#             ner_data={"tables": state.tables_cache},
#             discrepancies=[],
#             formula_result={"errors": late_errors, "stats": {}},
#             job_id=job_id,
#             image_version=image_version
#         )
#         for p in buffer:
#             if int(p.get("page", 0)) == target_page:
#                 for err_p in err_view.get("pages", []):
#                     p["highlights"].extend(err_p.get("highlights", []))
#                     p["messages"].extend(err_p.get("messages", []))
#                 break
#
#     for p in buffer:
#         p["doc_idx"] = state.doc_idx
#
#     return [json_line(EventType.PAGE_RESULT, data=p) for p in buffer]
#
#
# # === Внутренние пайплайны выполнения ===
#
# # def stream_pipeline(pdf_path: str, job_id: int, use_gpu: bool):
# #     job_id_str = str(job_id)
# #     job_img_dir = get_job_images_dir(job_id_str)
# #     state = DocProcessingState()
# #     doc_buffer: list[dict] = []
# #     completed_reports = []  # Сбор отчетов по поддокументам
# #
# #     start_time = time.time()  # ⏳ Начало отсчета времени выполнения
# #     total_pages = 0  # Изначально ставим 0
# #
# #     try:
# #         for page_data in run_search(pdf_path, job_img_dir, job_id_str):
# #             page_num = page_data.get("page")
# #             # Динамически вычисляем максимальный номер страницы
# #             if page_num > total_pages:
# #                 total_pages = page_num
# #
# #
# #             doc_idx = page_data.get("doc_idx", 0)
# #             is_new = page_data.get("is_new_doc", False)
# #
# #             if is_new and state.doc_idx > 0 and doc_buffer:
# #
# #                 # Фиксируем отчет по завершенному поддокументу
# #                 doc_report = {
# #                     "doc_idx": state.doc_idx,
# #                     "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
# #                     "discrepancies": list(state.discrepancies),
# #                     "formula_errors": list(state.errors),
# #                     "metadata": {
# #                         "header": state.header.get("extracted_entities", {}) if state.header else {},
# #                         "checked_tables_count": len(state.tables_cache)
# #                     }
# #                 }
# #                 completed_reports.append(doc_report)
# #
# #
# #
# #
# #
# #
# #
# #
# #                 for payload_json in flush_document_buffer(doc_buffer, state, job_id_str, ""):
# #                     yield payload_json
# #                 doc_buffer.clear()
# #                 state.reset_for_new_doc(doc_idx)
# #             elif is_new and state.doc_idx == 0:
# #                 state.doc_idx = doc_idx
# #
# #             yield json_line(EventType.STATUS, page_num, "structure", f"Документ #{doc_idx}: Поиск структур")
# #             yield json_line(EventType.STATUS, page_num, "ocr", f"Документ #{doc_idx}: Распознавание данных")
# #
# #             enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
# #             if not enriched:
# #                 continue
# #             page_enriched = enriched[0]
# #
# #             yield json_line(EventType.STATUS, page_num, "ner", f"Документ #{doc_idx}: Классификация сущностей")
# #             ner_page = run_ner([page_enriched])
# #             if not ner_page:
# #                 continue
# #
# #             yield json_line(EventType.STATUS, page_num, "validation", f"Документ #{doc_idx}: Валидация данных")
# #             page_payload = process_single_page(page_enriched, ner_page, state, job_id_str, "")
# #             doc_buffer.append(page_payload)
# #
# #             db.create_page_record(
# #                 doc_id=job_id,
# #                 page_num=page_num,
# #                 image_path=f"/output-images/{job_id}/page_{page_num}_original.jpg",
# #                 ocr_payload=page_enriched,
# #                 ner_payload=ner_page
# #             )
# #
# #         # Отчет по последнему поддокументу
# #         if state.doc_idx > 0:
# #             last_doc_report = {
# #                 "doc_idx": state.doc_idx,
# #                 "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
# #                 "discrepancies": list(state.discrepancies),
# #                 "formula_errors": list(state.errors),
# #                 "metadata": {
# #                     "header": state.header.get("extracted_entities", {}) if state.header else {},
# #                     "checked_tables_count": len(state.tables_cache)
# #                 }
# #             }
# #             completed_reports.append(last_doc_report)
# #
# #
# #
# #
# #         for payload_json in flush_document_buffer(doc_buffer, state, job_id_str, ""):
# #             yield payload_json
# #
# #         # Рассчитываем длительность обработки
# #         elapsed_sec = int(time.time() - start_time)
# #
# #         # Сохраняем объединенный отчет в validation_report
# #         final_payload = {
# #             "is_valid": all(r["is_valid"] for r in completed_reports),
# #             "total_sub_documents": len(completed_reports),
# #             "sub_documents": completed_reports
# #         }
# #         db.save_validation_report(job_id, final_payload)
# #
# #         db.save_anomaly_index(job_id, final_payload)
# #
# #         # Сохраняем в БД статус, количество страниц и затраченное время
# #         db.update_document_completion(job_id, 'completed', total_pages, elapsed_sec)
# #         yield json_line(EventType.COMPLETE, message="Все документы обработаны")
# #
# #     except Exception as e:
# #         logger.exception("Критическая ошибка в stream_pipeline: %s", e)
# #         elapsed_sec = int(time.time() - start_time)
# #         db.update_document_completion(job_id, 'failed', total_pages, elapsed_sec)
# #         yield json.dumps({
# #             "type": EventType.ERROR,
# #             "kind": "system",
# #             "msg": f"Внутренняя ошибка обработки: {str(e)}"
# #         }) + "\n"
#
#
# # pipeline.py (Замените функцию stream_pipeline на эту)
#
# def stream_pipeline(pdf_path: str, job_id: int, use_gpu: bool):
#     job_id_str = str(job_id)
#     job_img_dir = get_job_images_dir(job_id_str)
#     state = DocProcessingState()
#     doc_buffer: list[dict] = []
#     completed_reports = []  # Сбор отчетов по поддокументам
#
#     start_time = time.time()  # ⏳ Начало отсчета времени выполнения
#     total_pages = 0  # Изначально ставим 0
#
#     try:
#         for page_data in run_search(pdf_path, job_img_dir, job_id_str):
#             page_num = page_data.get("page")
#             # Динамически вычисляем максимальный номер страницы
#             if page_num > total_pages:
#                 total_pages = page_num
#
#             doc_idx = page_data.get("doc_idx", 0)
#             is_new = page_data.get("is_new_doc", False)
#
#             if is_new and state.doc_idx > 0 and doc_buffer:
#                 # 1. Сначала выталкиваем буфер и стримим страницы на фронтенд.
#                 # Это гарантированно вызовет finalize_formula_validation и наполнит state.errors!
#                 payloads = flush_document_buffer(doc_buffer, state, job_id_str, "")
#                 for payload_json in payloads:
#                     yield payload_json
#
#                 # 2. Теперь, когда в state.errors добавлены все финальные ошибки сумм, фиксируем отчет!
#                 doc_report = {
#                     "doc_idx": state.doc_idx,
#                     "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
#                     "discrepancies": list(state.discrepancies),
#                     "formula_errors": list(state.errors),
#                     "metadata": {
#                         "header": state.header.get("extracted_entities", {}) if state.header else {},
#                         "checked_tables_count": len(state.tables_cache)
#                     }
#                 }
#                 completed_reports.append(doc_report)
#
#                 # 3. Чистим буфер и сбрасываем состояние для нового документа
#                 doc_buffer.clear()
#                 state.reset_for_new_doc(doc_idx)
#
#             elif is_new and state.doc_idx == 0:
#                 state.doc_idx = doc_idx
#
#             yield json_line(EventType.STATUS, page_num, "structure", f"Документ #{doc_idx}: Поиск структур")
#             yield json_line(EventType.STATUS, page_num, "ocr", f"Документ #{doc_idx}: Распознавание данных")
#
#             enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
#             if not enriched:
#                 continue
#             page_enriched = enriched[0]
#
#             yield json_line(EventType.STATUS, page_num, "ner", f"Документ #{doc_idx}: Классификация сущностей")
#             ner_page = run_ner([page_enriched])
#             if not ner_page:
#                 continue
#
#             yield json_line(EventType.STATUS, page_num, "validation", f"Документ #{doc_idx}: Валидация данных")
#             page_payload = process_single_page(page_enriched, ner_page, state, job_id_str, "")
#             doc_buffer.append(page_payload)
#
#             db.create_page_record(
#                 doc_id=job_id,
#                 page_num=page_num,
#                 image_path=f"/output-images/{job_id}/page_{page_num}_original.jpg",
#                 ocr_payload=page_enriched,
#                 ner_payload=ner_page
#             )
#
#         # ПОСЛЕ ВЫХОДА ИЗ ЦИКЛА:
#         # 1. Сначала выталкиваем буфер последнего документа (это проверит последние суммы)
#         payloads = flush_document_buffer(doc_buffer, state, job_id_str, "")
#         for payload_json in payloads:
#             yield payload_json
#
#         # 2. И только теперь фиксируем отчет по последнему поддокументу
#         if state.doc_idx > 0:
#             last_doc_report = {
#                 "doc_idx": state.doc_idx,
#                 "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
#                 "discrepancies": list(state.discrepancies),
#                 "formula_errors": list(state.errors),
#                 "metadata": {
#                     "header": state.header.get("extracted_entities", {}) if state.header else {},
#                     "checked_tables_count": len(state.tables_cache)
#                 }
#             }
#             completed_reports.append(last_doc_report)
#
#         # Рассчитываем длительность обработки
#         elapsed_sec = int(time.time() - start_time)
#
#         # Сохраняем объединенный отчет в validation_report
#         final_payload = {
#             "is_valid": all(r["is_valid"] for r in completed_reports),
#             "total_sub_documents": len(completed_reports),
#             "sub_documents": completed_reports
#         }
#         db.save_validation_report(job_id, final_payload)
#         db.save_anomaly_index(job_id, final_payload)
#
#         # Сохраняем в БД статус, количество страниц и затраченное время
#         db.update_document_completion(job_id, 'completed', total_pages, elapsed_sec)
#         yield json_line(EventType.COMPLETE, message="Все документы обработаны")
#
#     except Exception as e:
#         logger.exception("Критическая ошибка в stream_pipeline: %s", e)
#         elapsed_sec = int(time.time() - start_time)
#         db.update_document_completion(job_id, 'failed', total_pages, elapsed_sec)
#         yield json.dumps({
#             "type": EventType.ERROR,
#             "kind": "system",
#             "msg": f"Внутренняя ошибка обработки: {str(e)}"
#         }) + "\n"
#
#
# # pipeline.py (Добавьте в самый конец файла)
#
# def run_background_validation(pdf_path: str, doc_id: int, use_gpu: bool):
#     """
#     Выполняется в фоновом потоке сервера.
#     Проводит полный анализ PDF, записывает данные в БД и фиксирует время.
#     """
#     start_time = time.time()
#     total_pages = get_pdf_page_count(pdf_path)
#
#     try:
#         # 1. Сразу переводим статус в "В процессе"
#         db.update_document_status(doc_id, 'processing')
#
#         # 2. Запускаем нашу готовую синхронную валидацию (она сама запишет все страницы, отчеты и аномалии)
#         result = validate_pdf_sync(pdf_path, doc_id, use_gpu)
#
#         # 3. При успехе рассчитываем время и пишем статус 'completed'
#         elapsed_sec = int(time.time() - start_time)
#         db.update_document_completion(doc_id, 'completed', total_pages, elapsed_sec)
#         logger.info(f"Фоновая обработка документа #{doc_id} успешно завершена.")
#
#     except Exception as e:
#         logger.exception(f"Критическая ошибка фоновой обработки документа #{doc_id}: {e}")
#         elapsed_sec = int(time.time() - start_time)
#         # При сбое пишем статус 'failed'
#         db.update_document_completion(doc_id, 'failed', total_pages, elapsed_sec)
#
#
#
#
#
# def validate_pdf_sync(pdf_path: str, job_id: str, use_gpu: bool) -> dict:
#     job_img_dir = get_job_images_dir(job_id)
#     state = DocProcessingState()
#     completed_reports = []  # Сбор отчетов по поддокументам
#     total_pages = 0
#
#     for page_data in run_search(pdf_path, job_img_dir, job_id):
#         page_num = int(page_data.get("page") or 0)
#         if page_num > total_pages:
#             total_pages = page_num
#
#         doc_idx = page_data.get("doc_idx", 0)
#         is_new = page_data.get("is_new_doc", False)
#
#         if is_new and state.doc_idx > 0:
#             # finalize_formula_validation(state.to_validation_context())
#             finalize_formula_validation(state)
#             doc_report = {
#                 "doc_idx": state.doc_idx,
#                 "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
#                 "discrepancies": list(state.discrepancies),
#                 "formula_errors": list(state.errors),
#                 "metadata": {
#                     "header": state.header.get("extracted_entities", {}) if state.header else {},
#                     "checked_tables_count": len(state.tables_cache)
#                 }
#             }
#             completed_reports.append(doc_report)
#             state.reset_for_new_doc(doc_idx)
#         elif is_new and state.doc_idx == 0:
#             state.doc_idx = doc_idx
#
#         page_enriched_list = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
#         if not page_enriched_list:
#             continue
#         page_enriched = page_enriched_list[0]
#
#         ner_page = run_ner([page_enriched])
#         if not ner_page:
#             continue
#
#         found_headers = ner_page.get("headers", [])
#         if found_headers:
#             state.update_header(found_headers[0])
#
#         page_ner_for_validation = {
#             "tables": ner_page.get("tables", []),
#             "qr_codes": ner_page.get("qr_codes", []),
#             "headers": [state.header] if state.header else []
#         }
#         discrepancies, _ = run_full_validation({"ner": page_ner_for_validation})
#         state.discrepancies.extend(discrepancies)
#
#         state.add_tables(ner_page.get("tables", []))
#         check_table_formulas(ner_page.get("tables", []), state)
#
#         db.create_page_record(
#             doc_id=job_id,
#             page_num=page_num,
#             image_path=f"/output-images/{job_id}/page_{page_num}_original.jpg",
#             ocr_payload=page_enriched,
#             ner_payload=ner_page
#         )
#
#     # finalize_formula_validation(state.to_validation_context())
#     finalize_formula_validation(state)
#     if state.doc_idx > 0:
#         last_doc_report = {
#             "doc_idx": state.doc_idx,
#             "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
#             "discrepancies": list(state.discrepancies),
#             "formula_errors": list(state.errors),
#             "metadata": {
#                 "header": state.header.get("extracted_entities", {}) if state.header else {},
#                 "checked_tables_count": len(state.tables_cache)
#             }
#         }
#         completed_reports.append(last_doc_report)
#
#     is_valid = all(r["is_valid"] for r in completed_reports)
#
#     # Сохраняем в таблицу validation_report
#     report_payload = {
#         "is_valid": is_valid,
#         "total_sub_documents": len(completed_reports),
#         "sub_documents": completed_reports
#     }
#     db.save_validation_report(int(job_id), report_payload)
#
#     db.save_anomaly_index(int(job_id), report_payload)
#
#     return {
#         "is_valid": is_valid,
#         "total_pages": total_pages,
#         "total_sub_documents": len(completed_reports),
#         "sub_documents": completed_reports
#     }
#
#
# def handle_sync_pipeline(file: UploadFile, user_id: int, use_gpu: bool) -> dict:
#     start_time = time.time()
#     doc_id, saved_path = _save_uploaded_file(file, "api", user_id)
#     job_img_dir = get_job_images_dir(doc_id)
#
#     try:
#         result = validate_pdf_sync(str(saved_path), doc_id, use_gpu)
#         total_pages = result.pop("total_pages", 0)
#         elapsed_sec = int(time.time() - start_time)
#
#         db.update_document_completion(doc_id, 'completed', total_pages, elapsed_sec)
#     except Exception as e:
#         elapsed_sec = int(time.time() - start_time)
#         db.update_document_completion(doc_id, 'failed', 0, elapsed_sec)
#         raise e
#     finally:
#         if job_img_dir.exists():
#             shutil.rmtree(job_img_dir)
#
#     return {
#         "document_id": doc_id,
#         "filename": file.filename,
#         "status": "completed",
#         **result
#     }
#
# # === Основной оркестрационный слой (Интеграция сохранения файлов и БД) ===
#
# def _save_uploaded_file(file: UploadFile, prefix: str, user_id: int) -> tuple[int, Path]:
#     """Вспомогательный метод для сохранения файла и создания записи в БД"""
#     now = datetime.now()
#     timestamp = now.strftime("%d%m%y_%H%M%S")
#     filename = f"{prefix}_{timestamp}_{user_id}_{file.filename}"
#     saved_path = UPLOADS_DIR / filename
#
#     doc_id = db.create_document(
#         user_id=user_id,
#         filename=file.filename,
#         path=str(saved_path)
#     )
#
#     with saved_path.open("wb") as f:
#         shutil.copyfileobj(file.file, f)
#
#     return doc_id, saved_path
#
#
# def handle_streaming_pipeline(file: UploadFile, user_id: int, use_gpu: bool):
#     """
#     Оркестрирует асинхронную обработку: сохранение файла,
#     запись в БД и возвращает генератор для StreamingResponse.
#     """
#     doc_id, saved_path = _save_uploaded_file(file, "web", user_id)
#     return stream_pipeline(str(saved_path), doc_id, use_gpu)
#
# pipeline.py
import logging
import json
import shutil
import time
import queue
import threading
from pathlib import Path
from datetime import datetime
from typing import Any

import fitz
from fastapi import UploadFile

import db
from app_types import EventType
from state import DocProcessingState
from ocr_extract import enrich_structures_with_ocr
from validate_3 import run_full_validation, check_table_formulas, finalize_formula_validation
from search_structure import process_pdf
from views import _build_validation_view
from utils import ensure_project_root, get_job_images_dir, json_line, UPLOADS_DIR

logger = logging.getLogger(__name__)


def run_search(pdf_path: str, output_dir: Path, job_id: str) -> Any:
    ensure_project_root()
    return process_pdf(pdf_path, output_dir, job_id)


def run_ner(pages: list) -> dict:
    from ner_5_server import ner_from_pages
    return ner_from_pages(pages)


def run_extract(img_folder: str, structures: Any, *, use_gpu: bool) -> Any:
    if not isinstance(structures, list):
        return structures
    return enrich_structures_with_ocr(
        structures, images_folder=str(img_folder), max_workers=4, use_gpu=use_gpu
    )


def get_pdf_page_count(pdf_path: str) -> int:
    try:
        with fitz.open(pdf_path) as doc:
            return len(doc)
    except Exception as e:
        logger.warning(f"Не удалось прочитать количество страниц PDF: {e}")
        return 0


def process_single_page(
        page_enriched: dict,
        ner_page: dict,
        state: DocProcessingState,
        job_id: str,
        image_version: str = ""
) -> dict:
    current_page_num = page_enriched.get("page", 0)

    found_headers = ner_page.get("headers", [])
    if found_headers:
        state.update_header(found_headers[0])

    page_ner_for_validation = {
        "tables": ner_page.get("tables", []),
        "qr_codes": ner_page.get("qr_codes", []),
        "headers": [state.header] if state.header else []
    }
    discrepancies, _ = run_full_validation({"ner": page_ner_for_validation})
    state.discrepancies.extend(discrepancies)

    state.add_tables(ner_page.get("tables", []))

    check_table_formulas(ner_page.get("tables", []), state)
    if state.pending_totals:
        state.page_with_total = int(state.pending_totals[-1].get("page", 0))

    current_page_formula_errors = [
        e for e in state.errors if str(e.get("page", "")) == str(current_page_num)
    ]
    current_formula_result = {"errors": current_page_formula_errors, "stats": state.stats}

    view = _build_validation_view(
        ner_page, discrepancies, current_formula_result, job_id=job_id, image_version=image_version
    )
    page_payload = next(
        (p for p in view["pages"] if p.get("page") == current_page_num),
        {"page": current_page_num, "highlights": [], "messages": []}
    )
    page_payload["image_url"] = f"/output-images/{job_id}/page_{page_enriched.get('page')}_original.jpg"
    return page_payload


def flush_document_buffer(
        buffer: list[dict],
        state: DocProcessingState,
        job_id: str,
        image_version: str
) -> list[str]:
    if not buffer:
        return []

    if state.pending_totals or state.tables_cache:
        pt = state.pending_totals[0].get("page")
        target_page = int(pt) if str(pt).isdigit() else None
    else:
        target_page = None

    late_errors = []
    if state.pending_totals or state.tables_cache:
        late_errors = finalize_formula_validation(state)

    if late_errors and target_page is not None:
        err_view = _build_validation_view(
            ner_data={"tables": state.tables_cache},
            discrepancies=[],
            formula_result={"errors": late_errors, "stats": {}},
            job_id=job_id,
            image_version=image_version
        )
        for p in buffer:
            if int(p.get("page", 0)) == target_page:
                for err_p in err_view.get("pages", []):
                    p["highlights"].extend(err_p.get("highlights", []))
                    p["messages"].extend(err_p.get("messages", []))
                break

    for p in buffer:
        p["doc_idx"] = state.doc_idx

    return [json_line(EventType.PAGE_RESULT, data=p) for p in buffer]


def _run_pipeline_worker(pdf_path: str, job_id: int, use_gpu: bool, q: queue.Queue):
    """Фоновый поток воркера. Накапливает отчеты и вовремя чистит стейты."""
    job_id_str = str(job_id)
    job_img_dir = get_job_images_dir(job_id_str)
    state = DocProcessingState()
    doc_buffer: list[dict] = []
    completed_reports = []

    start_time = time.time()
    total_pages = 0

    try:
        for page_data in run_search(pdf_path, job_img_dir, job_id_str):
            page_num = page_data.get("page")
            if page_num > total_pages:
                total_pages = page_num

            doc_idx = page_data.get("doc_idx", 0)
            is_new = page_data.get("is_new_doc", False)

            if is_new and state.doc_idx > 0 and doc_buffer:
                # 1. Сначала выталкиваем буфер страниц в очередь (это вызовет finalize_formula_validation!)
                payloads = flush_document_buffer(doc_buffer, state, job_id_str, "")
                for p in payloads:
                    q.put(p)

                # 2. И только теперь фиксируем отчет по полностью проверенному поддокументу
                doc_report = {
                    "doc_idx": state.doc_idx,
                    "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
                    "discrepancies": list(state.discrepancies),
                    "formula_errors": list(state.errors),
                    "metadata": {
                        "header": state.header.get("extracted_entities", {}) if state.header else {},
                        "checked_tables_count": len(state.tables_cache)
                    }
                }
                completed_reports.append(doc_report)
                doc_buffer.clear()
                state.reset_for_new_doc(doc_idx)

            elif is_new and state.doc_idx == 0:
                state.doc_idx = doc_idx

            q.put(json_line(EventType.STATUS, page_num, "structure", f"Документ #{doc_idx}: Поиск структур"))
            q.put(json_line(EventType.STATUS, page_num, "ocr", f"Документ #{doc_idx}: Распознавание данных"))

            enriched = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
            if not enriched:
                continue
            page_enriched = enriched[0]

            q.put(json_line(EventType.STATUS, page_num, "ner", f"Документ #{doc_idx}: Классификация сущностей"))
            ner_page = run_ner([page_enriched])
            if not ner_page:
                continue

            q.put(json_line(EventType.STATUS, page_num, "validation", f"Документ #{doc_idx}: Валидация данных"))
            page_payload = process_single_page(page_enriched, ner_page, state, job_id_str, "")
            doc_buffer.append(page_payload)

            db.create_page_record(
                doc_id=job_id,
                page_num=page_num,
                image_path=f"/output-images/{job_id}/page_{page_num}_original.jpg",
                ocr_payload=page_enriched,
                ner_payload=ner_page
            )

        # Выталкиваем буфер последнего документа
        payloads = flush_document_buffer(doc_buffer, state, job_id_str, "")
        for p in payloads:
            q.put(p)

        # Фиксируем отчет по последнему поддокументу
        if state.doc_idx > 0:
            last_doc_report = {
                "doc_idx": state.doc_idx,
                "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
                "discrepancies": list(state.discrepancies),
                "formula_errors": list(state.errors),
                "metadata": {
                    "header": state.header.get("extracted_entities", {}) if state.header else {},
                    "checked_tables_count": len(state.tables_cache)
                }
            }
            completed_reports.append(last_doc_report)

        elapsed_sec = int(time.time() - start_time)

        final_payload = {
            "is_valid": all(r["is_valid"] for r in completed_reports),
            "total_sub_documents": len(completed_reports),
            "sub_documents": completed_reports
        }
        db.save_validation_report(job_id, final_payload)
        db.save_anomaly_index(job_id, final_payload)

        db.update_document_completion(job_id, 'completed', total_pages, elapsed_sec)
        q.put(json_line(EventType.COMPLETE, message="Все документы обработаны"))

    except Exception as e:
        logger.exception("Критическая ошибка в фоновом пайплайне: %s", e)
        elapsed_sec = int(time.time() - start_time)
        db.update_document_completion(job_id, 'failed', total_pages, elapsed_sec)
        q.put(json.dumps({
            "type": EventType.ERROR,
            "kind": "system",
            "msg": f"Внутренняя ошибка обработки: {str(e)}"
        }) + "\n")
    finally:
        q.put(None)


def stream_pipeline(pdf_path: str, job_id: int, use_gpu: bool):
    """Считывает данные из очереди ОЗУ и отдает в поток HTTP."""
    q = queue.Queue()

    t = threading.Thread(
        target=_run_pipeline_worker,
        args=(pdf_path, job_id, use_gpu, q)
    )
    t.daemon = True
    t.start()

    while True:
        item = q.get()
        if item is None:
            break
        yield item


def validate_pdf_sync(pdf_path: str, job_id: str, use_gpu: bool) -> dict:
    job_img_dir = get_job_images_dir(job_id)
    state = DocProcessingState()
    completed_reports = []
    total_pages = 0

    for page_data in run_search(pdf_path, job_img_dir, job_id):
        page_num = int(page_data.get("page") or 0)
        if page_num > total_pages:
            total_pages = page_num

        doc_idx = page_data.get("doc_idx", 0)
        is_new = page_data.get("is_new_doc", False)

        if is_new and state.doc_idx > 0:
            finalize_formula_validation(state)
            doc_report = {
                "doc_idx": state.doc_idx,
                "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
                "discrepancies": list(state.discrepancies),
                "formula_errors": list(state.errors),
                "metadata": {
                    "header": state.header.get("extracted_entities", {}) if state.header else {},
                    "checked_tables_count": len(state.tables_cache)
                }
            }
            completed_reports.append(doc_report)
            state.reset_for_new_doc(doc_idx)
        elif is_new and state.doc_idx == 0:
            state.doc_idx = doc_idx

        page_enriched_list = run_extract(job_img_dir, [page_data], use_gpu=use_gpu)
        if not page_enriched_list:
            continue
        page_enriched = page_enriched_list[0]

        ner_page = run_ner([page_enriched])
        if not ner_page:
            continue

        found_headers = ner_page.get("headers", [])
        if found_headers:
            state.update_header(found_headers[0])

        page_ner_for_validation = {
            "tables": ner_page.get("tables", []),
            "qr_codes": ner_page.get("qr_codes", []),
            "headers": [state.header] if state.header else []
        }
        discrepancies, _ = run_full_validation({"ner": page_ner_for_validation})
        state.discrepancies.extend(discrepancies)

        state.add_tables(ner_page.get("tables", []))
        check_table_formulas(ner_page.get("tables", []), state)

        db.create_page_record(
            doc_id=job_id,
            page_num=page_num,
            image_path=f"/output-images/{job_id}/page_{page_num}_original.jpg",
            ocr_payload=page_enriched,
            ner_payload=ner_page
        )

    finalize_formula_validation(state)
    if state.doc_idx > 0:
        last_doc_report = {
            "doc_idx": state.doc_idx,
            "is_valid": len(state.discrepancies) == 0 and len(state.errors) == 0,
            "discrepancies": list(state.discrepancies),
            "formula_errors": list(state.errors),
            "metadata": {
                "header": state.header.get("extracted_entities", {}) if state.header else {},
                "checked_tables_count": len(state.tables_cache)
            }
        }
        completed_reports.append(last_doc_report)

    is_valid = all(r["is_valid"] for r in completed_reports)

    report_payload = {
        "is_valid": is_valid,
        "total_sub_documents": len(completed_reports),
        "sub_documents": completed_reports
    }
    db.save_validation_report(int(job_id), report_payload)
    db.save_anomaly_index(int(job_id), report_payload)

    return {
        "is_valid": is_valid,
        "total_pages": total_pages,
        "total_sub_documents": len(completed_reports),
        "sub_documents": completed_reports
    }


def handle_sync_pipeline(file: UploadFile, user_id: int, use_gpu: bool) -> dict:
    start_time = time.time()
    doc_id, saved_path = _save_uploaded_file(file, "api", user_id)
    job_img_dir = get_job_images_dir(doc_id)

    try:
        result = validate_pdf_sync(str(saved_path), doc_id, use_gpu)
        total_pages = result.pop("total_pages", 0)
        elapsed_sec = int(time.time() - start_time)

        db.update_document_completion(doc_id, 'completed', total_pages, elapsed_sec)
    except Exception as e:
        elapsed_sec = int(time.time() - start_time)
        db.update_document_completion(doc_id, 'failed', 0, elapsed_sec)
        raise e
    finally:
        if job_img_dir.exists():
            shutil.rmtree(job_img_dir)

    return {
        "document_id": doc_id,
        "filename": file.filename,
        "status": "completed",
        **result
    }


def _save_uploaded_file(file: UploadFile, prefix: str, user_id: int) -> tuple[int, Path]:
    now = datetime.now()
    timestamp = now.strftime("%d%m%y_%H%M%S")
    filename = f"{prefix}_{timestamp}_{user_id}_{file.filename}"
    saved_path = UPLOADS_DIR / filename

    doc_id = db.create_document(
        user_id=user_id,
        filename=file.filename,
        path=str(saved_path)
    )

    with saved_path.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    return doc_id, saved_path


def handle_streaming_pipeline(file: UploadFile, user_id: int, use_gpu: bool):
    doc_id, saved_path = _save_uploaded_file(file, "web", user_id)
    return stream_pipeline(str(saved_path), doc_id, use_gpu)