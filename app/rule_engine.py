"""Движок правил (правила из rules_data.py → проверки)."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from rule_expr import branch_when, check_formula, col1_text, eval_bool
from rules_data import GLOBAL_RULES, PROFILE_RULES
from rule_legacy import canonical_type, normalize_definition
from validate_3 import (
    ERR_FORMULA,
    ERR_HEADER_QR_MISMATCH,
    ERR_NO_TABLE_MATCH,
    ERR_NO_TABLES,
    ERR_TABLE_QR_MISMATCH,
    find_best_table_match,
    get_entities_from_table,
    names_match,
    normalize_for_compare,
    normalize_val,
    parese_row,
)


@dataclass
class RuleDef:
    id: int
    package_id: int
    rule_code: str
    rule_type: str
    definition: dict
    severity: int
    message_template: str | None
    tolerance: float = 0.5


@dataclass
class RuleRepository:
    global_rules: list[RuleDef] = field(default_factory=list)
    profile_rules: dict[tuple[str, int], list[RuleDef]] = field(default_factory=dict)

    def reload(self) -> None:
        self.global_rules = [_mk_rule(r) for r in GLOBAL_RULES]
        self.profile_rules = {
            key: [_mk_rule(x) for x in rules]
            for key, rules in PROFILE_RULES.items()
        }

    def get_table_rules(self, table_type: str, max_col: int) -> list[RuleDef]:
        exact = self.profile_rules.get((table_type, max_col))
        if exact:
            return exact
        # один профиль на тип: ближайший max_col не больше фактического
        candidates = [
            (mc, rules)
            for (tt, mc), rules in self.profile_rules.items()
            if tt == table_type and mc <= max_col
        ]
        if candidates:
            return max(candidates, key=lambda x: x[0])[1]
        return []

    def get_tolerance(self, table_type: str, max_col: int) -> float:
        rules = self.get_table_rules(table_type, max_col)
        return rules[0].tolerance if rules else 0.5


_repo: RuleRepository | None = None


def _mk_rule(row: dict) -> RuleDef:
    rt = canonical_type(row["rule_type"])
    dfn = normalize_definition(row["rule_type"], row.get("definition") or {})
    return RuleDef(
        id=row["id"],
        package_id=row["package_id"],
        rule_code=row["rule_code"],
        rule_type=rt,
        definition=dfn,
        severity=row["severity"],
        message_template=row.get("message_template"),
        tolerance=float(row.get("tolerance") or 0.5),
    )


def get_rules() -> RuleRepository:
    global _repo
    if _repo is None:
        _repo = RuleRepository()
        _repo.reload()
    return _repo


def reload_rules() -> RuleRepository:
    global _repo
    if _repo is None:
        _repo = RuleRepository()
    _repo.reload()
    return _repo


def _msg(tpl: str | None, **kw) -> str:
    if not tpl:
        return kw.get("default", "Ошибка проверки")
    try:
        return tpl.format(**kw)
    except (KeyError, ValueError):
        return tpl


def _meta(err: dict, rule: RuleDef | None) -> dict:
    if rule:
        err["rule_definition_id"] = rule.id
        err["rule_code"] = rule.rule_code
        err.setdefault("severity", rule.severity)
    return err


def _cmp(a, b, mode: str) -> bool:
    if not a or not b:
        return True
    if mode == "normalized_text":
        return normalize_for_compare(a) == normalize_for_compare(b)
    if mode == "fuzzy_name":
        return names_match(a, b)
    if mode == "trim_lower":
        return str(a).strip().lower() == str(b).strip().lower()
    if mode in ("digits", "normalized_value"):
        return re.sub(r"\D+", "", str(a)) == re.sub(r"\D+", "", str(b))
    return str(a).strip() == str(b).strip()


def _field(source: str, name: str, h: dict, qr: dict, tbl: dict):
    if source == "header":
        return normalize_val(h.get(name))
    if source == "qr":
        return normalize_val(qr.get(name))
    return normalize_val(tbl.get(name))


# --- global ---

def run_global_validation(ner: dict) -> tuple[list[dict], dict]:
    tables, qr_codes, headers = ner.get("tables", []), ner.get("qr_codes", []), ner.get("headers", [])
    if not qr_codes or not tables:
        return [], {"matched": 0, "mismatches": 0, "no_match": 0}

    out, stats = [], {"matched": 0, "mismatches": 0, "no_match": 0,
                      "header_missing_fields": 0, "header_vs_qr_mismatch": 0,
                      "qr_missing_fields": 0, "table_missing_fields": 0}

    for rule in get_rules().global_rules:
        d, s = _run_global_rule(rule, headers, qr_codes, tables)
        out.extend(d)
        for k, v in s.items():
            stats[k] = stats.get(k, 0) + v
    return out, stats


def _run_global_rule(rule: RuleDef, headers, qr_codes, tables):
    t, dfn = rule.rule_type, rule.definition
    if t == "required":
        return _req(rule, dfn, headers, qr_codes, tables)
    if t == "compare":
        return _compare_pair(rule, dfn, headers, qr_codes)
    if t == "compare_requisites":
        return _compare_qr_table(rule, dfn, qr_codes, tables)
    return [], {}


def _req(rule, dfn, headers, qr_codes, tables):
    target, fields = dfn["target"], dfn.get("fields", [])
    et = dfn.get("error_type", "missing_fields")
    key = {"header": "header_missing_fields", "qr": "qr_missing_fields", "table": "table_missing_fields"}[target]
    disc, n = [], 0
    if target == "header":
        for h in headers:
            ent = h.get("extracted_entities", {})
            miss = [f for f in fields if not normalize_val(ent.get(f))]
            if miss:
                disc.append(_meta({"doc_idx": h.get("doc_idx"), "page": h.get("page"), "type": et,
                    "msg": _msg(rule.message_template, missing=", ".join(miss))}, rule))
                n += 1
    elif target == "qr":
        for qr in qr_codes:
            miss = [f for f in fields if not normalize_val(qr.get(f))]
            if miss:
                disc.append(_meta({"qr_idx": qr.get("qr_idx"), "doc_idx": qr.get("doc_idx"), "page": qr.get("page"),
                    "type": et, "msg": _msg(rule.message_template, missing=", ".join(miss))}, rule))
                n += 1
    else:
        labels = dfn.get("labels", {})
        for tbl in tables:
            ent = get_entities_from_table(tbl)
            norm = {labels.get(f, f): normalize_val(ent.get(f)) for f in fields}
            miss = [k for k, v in norm.items() if not v]
            pres = [k for k, v in norm.items() if v]
            if dfn.get("partial_ok") and pres and miss:
                disc.append(_meta({"doc_idx": tbl.get("doc_idx"), "page": tbl.get("page"), "table_idx": tbl.get("table_idx"),
                    "type": et, "msg": _msg(rule.message_template, missing=miss)}, rule))
                n += 1
    return disc, {key: n}


def _compare_pair(rule, dfn, headers, qr_codes):
    hdr_by = {h["doc_idx"]: h for h in headers if h.get("doc_idx")}
    disc, n = [], 0
    left, right, mode = dfn["left"], dfn["right"], dfn.get("compare", "normalized_text")
    for qr in qr_codes:
        h = hdr_by.get(qr.get("doc_idx"))
        if not h:
            continue
        he = h.get("extracted_entities", {})
        if "compose" in right:
            lv = _field(left["source"], left["field"], he, qr, {})
            rv = " ".join(filter(None, [normalize_val(qr.get(p)) for p in right["compose"]])) or None
        else:
            lv = _field(left["source"], left["field"], he, qr, {})
            rv = _field(right["source"], right["field"], he, qr, {})
        if lv and rv and not _cmp(lv, rv, mode):
            disc.append(_meta({"qr_idx": qr.get("qr_idx"), "doc_idx": qr.get("doc_idx"), "page": qr.get("page"),
                "type": dfn.get("error_type", ERR_HEADER_QR_MISMATCH),
                "msg": _msg(rule.message_template, left=lv, right=rv)}, rule))
            n += 1
    return disc, {"header_vs_qr_mismatch": n}


def _compare_qr_table(rule, dfn, qr_codes, tables):
    by_doc = defaultdict(list)
    for t in tables:
        if t.get("doc_idx"):
            by_doc[t["doc_idx"]].append(t)
    disc = []
    stats = {"matched": 0, "mismatches": 0, "no_match": 0}
    fields = dfn.get("fields", [])
    for qr in qr_codes:
        doc_idx, page, qr_idx = qr.get("doc_idx"), qr.get("page"), qr.get("qr_idx")
        doc_tables = by_doc.get(doc_idx, [])
        if not doc_tables:
            disc.append({"doc_idx": doc_idx, "page": page, "type": ERR_NO_TABLES, "msg": "Нет таблиц", "severity": 5})
            stats["no_match"] += 1
            continue
        target, score, _ = find_best_table_match(doc_tables, qr)
        if not target or score == 0:
            disc.append({"qr_idx": qr_idx, "doc_idx": doc_idx, "page": page, "type": ERR_NO_TABLE_MATCH,
                "msg": "Нет совпадений таблицы и QR", "severity": 5})
            stats["no_match"] += 1
            continue
        ent = get_entities_from_table(target)
        diffs = []
        for f in fields:
            label, key = f.get("label", f["field"]), f["field"]
            qv, tv = normalize_val(qr.get(key)), normalize_val(ent.get(key))
            if qv and tv and not _cmp(tv, qv, dfn.get("compare", "normalized_value")):
                diffs.append((label, tv, qv))
        if diffs:
            txt = ", ".join(f"{n} (Табл:{t}, QR:{q})" for n, t, q in diffs)
            disc.append(_meta({"qr_idx": qr_idx, "doc_idx": doc_idx, "table_idx": target.get("table_idx"), "page": page,
                "type": ERR_TABLE_QR_MISMATCH, "msg": _msg(rule.message_template, diffs=txt), "diffs": diffs}, rule))
            stats["mismatches"] += 1
        else:
            stats["matched"] += 1
    return disc, stats


# --- table rows ---

def apply_table_rules(tables: list, state) -> dict:
    ctx = {"sumITOG": state.sum_itog, "pending_totals": state.pending_totals,
           "errors": state.errors, "stats": state.stats}
    repo = get_rules()

    for table in tables:
        page = table.get("page")
        if not page or page <= 0 or not table.get("is_target"):
            continue
        ttype, mcol = table.get("table_type", ""), table.get("max_col") or 0
        rules = repo.get_table_rules(ttype, mcol)
        if not rules:
            continue
        tol = repo.get_tolerance(ttype, mcol)
        cells = table.get("cells_data") or []
        rows: dict[int, list] = {}
        for c in cells:
            if c.get("row_num") is not None:
                rows.setdefault(c["row_num"], []).append(c)

        for r_num, row_cells in sorted(rows.items()):
            rv = parese_row(row_cells, max_col=mcol, type_table=ttype)
            row_errs = []
            for rule in rules:
                e = _table_rule(rule, rv, tol, page, table.get("table_idx"), r_num, ctx)
                if e:
                    row_errs.extend(e if isinstance(e, list) else [e])
            if row_errs:
                ctx["stats"]["errors_count"] += len(row_errs)
                ctx["errors"].append({"table_idx": table.get("table_idx"), "page": page, "row": r_num, "errors": row_errs})
            elif any(r.rule_type == "formula" for r in rules):
                ctx["stats"]["rows_checked"] += 1

    state.sum_itog, state.pending_totals = ctx["sumITOG"], ctx["pending_totals"]
    state.errors, state.stats = ctx["errors"], ctx["stats"]
    return ctx


def _table_rule(rule, row, tol, page, t_idx, r_num, ctx):
    t, d = rule.rule_type, rule.definition
    if t == "row_action":
        _row_action(d, row, page, t_idx, r_num, ctx)
        return None
    if t == "formula":
        return _formula(rule, row, tol)
    if t == "doc_total":
        return None
    return None


def _row_action(d, row, page, t_idx, r_num, ctx):
    text = col1_text(row)
    ok = d.get("match", "") in text if d.get("mode") == "contains" else text == d.get("match", "")
    if not ok:
        return
    act = d.get("action")
    if act == "pending_total":
        val = None
        for c in d.get("value_cols", [14, 9]):
            if row.get(c) is not None:
                val = row.get(c)
                break
        ctx["pending_totals"].append({"page": page, "table_idx": t_idx, "row": r_num, "target_val": val or ""})
    elif act == "add_sum_itog":
        c = d.get("value_col", 14)
        if row.get(c) is not None:
            ctx["sumITOG"] += row[c]


def _formula(rule, row, tol):
    d = rule.definition
    skip = d.get("skip_col1") or d.get("skip_if_col1_in") or []
    if skip and col1_text(row) in [s.lower() for s in skip]:
        return None
    skip_contains = d.get("skip_col1_contains") or []
    text = col1_text(row)
    if skip_contains and any(s.lower() in text for s in skip_contains):
        return None
    bw = d.get("branch_when")
    if bw and not branch_when(row, bw):
        return None
    bu = d.get("branch_unless")
    if bu and branch_when(row, bu):
        return None
    when = d.get("when")
    if when and not eval_bool(when, row):
        return None
    unless = d.get("unless")
    if unless and eval_bool(unless, row):
        return None
    ok, expected, actual = check_formula(d, row, tol)
    if ok:
        return None
    return _meta({"type": d.get("error_type", ERR_FORMULA),
        "msg": _msg(rule.message_template, expected=expected, actual=actual),
        "expected": expected, "actual": actual}, rule)


def finalize_document_total(doc_context: dict) -> list:
    tol, tpl = 0.5, None
    for (tt, _mc), rules in get_rules().profile_rules.items():
        if tt != "billing":
            continue
        for r in rules:
            if r.rule_type == "doc_total":
                tol, tpl = r.tolerance, r.message_template
                break
        if tpl:
            break
    late = []
    total = doc_context["sumITOG"]
    for item in doc_context["pending_totals"]:
        try:
            target = float(item.get("target_val"))
        except (TypeError, ValueError):
            continue
        if abs(total - target) <= tol:
            continue
        inner = {"type": ERR_FORMULA,
            "msg": _msg(tpl, expected=total, actual=target, default=f"Итог не сходится: расчёт {total}, в таблице {target}"),
            "expected": total, "actual": target, "diff": abs(total - target), "severity": 4}
        err = {"table_idx": item["table_idx"], "page": item["page"], "row": item["row"], "errors": [inner]}
        doc_context["errors"].append(err)
        doc_context["stats"]["errors_count"] += 1
        late.append(err)
    doc_context["pending_totals"] = []
    return late
