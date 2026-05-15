"""Веб-редактор правил проверки."""

from __future__ import annotations

import json

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import auth
import db
from rule_engine import reload_rules

RULE_TYPES = [
    ("required_fields", "Обязательные поля"),
    ("cross_match", "Сверка двух полей"),
    ("cross_match_fields", "Сверка реквизитов QR ↔ таблица"),
    ("column_product", "Формула: произведение колонок"),
    ("column_sum", "Формула: сумма колонок"),
    ("column_subtract", "Формула: разность"),
    ("column_subtract_chain", "Формула: цепочка вычитаний"),
    ("column_divide_multiply", "Формула: деление и умножение"),
    ("conditional_check", "Условная проверка"),
    ("row_trigger", "Триггер строки (итого/всего)"),
    ("document_total", "Итог по документу"),
]


def create_rules_router(templates: Jinja2Templates) -> APIRouter:
    router = APIRouter()

    def _require_user(request: Request):
        user = auth.get_current_user(request.cookies.get("session_id"))
        if not user:
            raise HTTPException(status_code=401, detail="Требуется авторизация")
        return user

    @router.get("/rules", response_class=HTMLResponse)
    async def rules_index(request: Request):
        _require_user(request)
        packages = db.list_rule_packages()
        fields = db.list_kb_fields()
        return templates.TemplateResponse(
            request,
            "rules_editor.html",
            {
                "packages": packages,
                "fields": fields,
                "rule_types": RULE_TYPES,
                "message": request.query_params.get("msg"),
            },
        )

    def _format_rules(rules: list) -> list:
        out = []
        for r in rules:
            row = dict(r)
            d = row.get("definition")
            if isinstance(d, dict):
                row["definition_pretty"] = json.dumps(d, ensure_ascii=False, indent=2)
            else:
                row["definition_pretty"] = str(d)
            out.append(row)
        return out

    @router.get("/rules/package/{package_id}", response_class=HTMLResponse)
    async def rules_package(request: Request, package_id: int):
        _require_user(request)
        data = db.get_package_with_rules(package_id)
        if not data:
            raise HTTPException(status_code=404, detail="Пакет не найден")
        fields = db.list_kb_fields()
        return templates.TemplateResponse(
            request,
            "rules_editor.html",
            {
                "packages": db.list_rule_packages(),
                "active_package": data["package"],
                "rules": _format_rules(data["rules"]),
                "fields": fields,
                "rule_types": RULE_TYPES,
                "message": request.query_params.get("msg"),
            },
        )

    @router.post("/rules/reload")
    async def rules_reload(request: Request):
        _require_user(request)
        reload_rules()
        return RedirectResponse(url="/rules?msg=Правила+перезагружены", status_code=303)

    @router.post("/rules/package/{package_id}/publish")
    async def rules_publish(request: Request, package_id: int):
        user = _require_user(request)
        db.publish_package(package_id, user.get("id"))
        reload_rules()
        return RedirectResponse(url=f"/rules/package/{package_id}?msg=Пакет+опубликован", status_code=303)

    @router.post("/rules/package/{package_id}/add")
    async def rules_add(
        request: Request,
        package_id: int,
        rule_code: str = Form(...),
        rule_type: str = Form(...),
        severity: int = Form(4),
        message_template: str = Form(""),
        # required_fields
        rf_target: str = Form(""),
        rf_fields: str = Form(""),
        # cross_match
        cm_left_source: str = Form("header"),
        cm_left_field: str = Form(""),
        cm_right_source: str = Form("qr"),
        cm_right_field: str = Form(""),
        cm_compare: str = Form("normalized_text"),
        # column_product
        cp_result_col: int = Form(0),
        cp_factors: str = Form(""),
        # column_sum
        cs_result_col: int = Form(0),
        cs_terms: str = Form(""),
        # generic json override
        definition_json: str = Form(""),
    ):
        _require_user(request)
        definition: dict = {}

        if definition_json.strip():
            try:
                definition = json.loads(definition_json)
            except json.JSONDecodeError as e:
                raise HTTPException(status_code=400, detail=f"Неверный JSON: {e}") from e
        elif rule_type == "required_fields":
            fields = [f.strip() for f in rf_fields.split(",") if f.strip()]
            definition = {
                "target": rf_target or "qr",
                "fields": fields,
                "error_type": f"{rf_target or 'qr'}_missing_fields" if (rf_target or "qr") != "table" else "table_missing_fields",
            }
            if rf_target == "table":
                definition["partial_ok"] = True
                definition["labels"] = {f: f.upper() for f in fields}
        elif rule_type == "cross_match":
            definition = {
                "left": {"source": cm_left_source, "field": cm_left_field},
                "right": {"source": cm_right_source, "field": cm_right_field},
                "compare": cm_compare,
                "error_type": "header_qr_mismatch",
            }
        elif rule_type == "column_product":
            factors = []
            for part in cp_factors.split(","):
                part = part.strip()
                if not part:
                    continue
                if ":" in part:
                    col_s, default = part.split(":", 1)
                    factors.append({"col": int(col_s), "default": float(default)})
                else:
                    factors.append({"col": int(part)})
            definition = {
                "result_col": cp_result_col,
                "factors": factors,
                "required_cols": [cp_result_col] + [f["col"] for f in factors],
                "error_type": "formula_mismatch",
            }
        elif rule_type == "column_sum":
            terms = []
            for part in cs_terms.split(","):
                part = part.strip()
                if not part:
                    continue
                sign = "+"
                col_s = part
                if part[0] in "+-":
                    sign = part[0]
                    col_s = part[1:]
                terms.append({"col": int(col_s), "sign": sign})
            cols = [cs_result_col] + [t["col"] for t in terms]
            definition = {
                "result_col": cs_result_col,
                "terms": terms,
                "required_cols": list(set(cols)),
                "error_type": "formula_mismatch",
            }
        else:
            definition = {"error_type": "formula_mismatch"}

        db.create_rule_definition(
            package_id,
            rule_code.strip(),
            rule_type,
            definition,
            severity=severity,
            message_template=message_template,
        )
        reload_rules()
        return RedirectResponse(url=f"/rules/package/{package_id}?msg=Правило+добавлено", status_code=303)

    @router.post("/rules/delete/{rule_id}")
    async def rules_delete(request: Request, rule_id: int, package_id: int = Form(...)):
        _require_user(request)
        db.delete_rule_definition(rule_id)
        reload_rules()
        return RedirectResponse(url=f"/rules/package/{package_id}?msg=Правило+удалено", status_code=303)

    return router
