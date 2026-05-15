"""Редактор правил: страница + API."""

from __future__ import annotations

import json

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import auth
import db
from rule_engine import reload_rules


def create_rules_router(templates: Jinja2Templates) -> APIRouter:
    router = APIRouter()

    def _user(request: Request):
        u = auth.get_current_user(request.cookies.get("session_id"))
        if not u:
            raise HTTPException(status_code=401, detail="Требуется авторизация")
        return u

    def _rules_view(rules: list) -> list:
        out = []
        for r in rules:
            d = r.get("definition") if isinstance(r.get("definition"), dict) else {}
            norm_type = r["rule_type"]
            summary = ""
            if norm_type == "formula" or d.get("expr"):
                summary = f"кол.{d.get('result_col')} = {d.get('expr', '…')}"
            elif norm_type in ("required", "required_fields"):
                summary = f"{d.get('target')}: {', '.join(d.get('fields', []))}"
            out.append({
                "id": r["id"],
                "rule_code": r["rule_code"],
                "rule_type": r["rule_type"],
                "severity": r["severity"],
                "message_template": r.get("message_template") or "",
                "definition": d,
                "definition_json": json.dumps(d, ensure_ascii=False),
                "summary": summary,
                "is_active": r.get("is_active", True),
            })
        return out

    @router.get("/rules", response_class=HTMLResponse)
    async def rules_home(request: Request):
        _user(request)
        return templates.TemplateResponse(request, "rules_editor.html", {
            "packages": db.list_rule_packages(),
            "fields": db.list_kb_fields(),
            "message": request.query_params.get("msg"),
        })

    @router.get("/rules/package/{package_id}", response_class=HTMLResponse)
    async def rules_pkg(request: Request, package_id: int):
        _user(request)
        data = db.get_package_with_rules(package_id)
        if not data:
            raise HTTPException(status_code=404)
        rules = _rules_view(data["rules"])
        return templates.TemplateResponse(request, "rules_editor.html", {
            "packages": db.list_rule_packages(),
            "active_package": data["package"],
            "rules": rules,
            "rules_map_json": json.dumps({str(r["id"]): r for r in rules}, ensure_ascii=False),
            "fields": db.list_kb_fields(),
            "message": request.query_params.get("msg"),
        })

    @router.post("/rules/reload")
    async def rules_reload(request: Request):
        _user(request)
        reload_rules()
        return RedirectResponse("/rules?msg=Кэш+обновлён", status_code=303)

    @router.post("/rules/package/{package_id}/publish")
    async def rules_publish(request: Request, package_id: int):
        u = _user(request)
        db.publish_package(package_id, u.get("id"))
        reload_rules()
        return RedirectResponse(f"/rules/package/{package_id}?msg=Опубликовано", status_code=303)

    @router.post("/api/rules/save")
    async def api_save_rule(
        request: Request,
        package_id: int = Form(...),
        rule_code: str = Form(...),
        rule_type: str = Form(...),
        severity: int = Form(4),
        message_template: str = Form(""),
        definition_json: str = Form(...),
        rule_id: int = Form(0),
    ):
        _user(request)
        try:
            definition = json.loads(definition_json)
        except json.JSONDecodeError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

        rt = rule_type
        if rt == "required":
            rt = "required"
        elif rt not in ("formula", "compare", "compare_requisites", "row_action", "doc_total", "required"):
            rt = "formula"

        if rule_id:
            db.update_rule_definition(rule_id, definition, message_template, True)
        else:
            db.create_rule_definition(package_id, rule_code.strip(), rt, definition,
                                      severity=severity, message_template=message_template)
        reload_rules()
        return RedirectResponse(f"/rules/package/{package_id}?msg=Сохранено", status_code=303)

    @router.post("/rules/delete/{rule_id}")
    async def rules_delete(request: Request, rule_id: int, package_id: int = Form(...)):
        _user(request)
        db.delete_rule_definition(rule_id)
        reload_rules()
        return RedirectResponse(f"/rules/package/{package_id}?msg=Удалено", status_code=303)

    @router.post("/rules/package/create")
    async def create_pkg(
        request: Request,
        code: str = Form(...),
        name: str = Form(...),
        table_type: str = Form(""),
        max_col: int = Form(0),
        tolerance: float = Form(0.5),
    ):
        _user(request)
        pid = db.create_rule_package(code.strip(), name.strip(), table_type or None, max_col or None, tolerance)
        if table_type and max_col:
            db.assign_package(table_type, max_col, pid)
        reload_rules()
        return RedirectResponse(f"/rules/package/{pid}?msg=Профиль+создан", status_code=303)

    return router
