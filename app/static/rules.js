/* Конструктор правил — собирает JSON и шлёт на сервер */

function $(id) { return document.getElementById(id); }

function showTab(name) {
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tabs button').forEach(b => b.classList.remove('active'));
  const pane = $('pane-' + name);
  const btn = document.querySelector(`.tabs button[data-tab="${name}"]`);
  if (pane) pane.classList.add('active');
  if (btn) btn.classList.add('active');
}

function addTerm(sign = '+') {
  const box = $('term-list');
  const row = document.createElement('div');
  row.className = 'term-line';
  row.innerHTML = `
    <select class="term-sign"><option value="+">+</option><option value="-">−</option></select>
    <input type="number" class="term-col" min="1" max="30" value="7" />
    <input type="number" class="term-def" min="0" step="any" placeholder="default" title="Пусто = нет default" />
    <button type="button" class="btn-sm btn-danger" onclick="this.parentElement.remove()">×</button>`;
  row.querySelector('.term-sign').value = sign;
  box.appendChild(row);
}

function termsToExpr() {
  const lines = document.querySelectorAll('#term-list .term-line');
  const parts = [];
  lines.forEach((line, i) => {
    const sign = line.querySelector('.term-sign').value;
    const col = line.querySelector('.term-col').value;
    const def = line.querySelector('.term-def').value;
    let chunk = def ? `coalesce(c${col}, ${def})` : `c${col}`;
    if (i === 0 && sign === '+') parts.push(chunk);
    else parts.push(`${sign} ${chunk}`);
  });
  let expr = parts.join(' ').replace(/^\+\s/, '');
  return expr || $('formula-expr').value.trim();
}

function factorsToExpr() {
  const raw = $('factor-cols').value.trim();
  if (!raw) return '';
  return raw.split(',').map(p => {
    p = p.trim();
    if (!p) return '';
    if (p.includes(':')) {
      const [c, d] = p.split(':');
      return `coalesce(c${c.trim()}, ${d.trim()})`;
    }
    return `c${p}`;
  }).filter(Boolean).join(' * ');
}

function buildDefinition() {
  const kind = $('rule-kind').value;
  if (kind === 'formula') {
    const mode = $('formula-mode').value;
    let expr = $('formula-expr').value.trim();
    if (mode === 'product') expr = factorsToExpr();
    if (mode === 'sum') expr = termsToExpr();
    const def = {
      result_col: parseInt($('formula-result').value, 10),
      expr,
      error_type: 'formula_mismatch',
    };
    const skip = $('formula-skip').value.trim();
    if (skip) def.skip_col1 = skip.split(',').map(s => s.trim().toLowerCase());
    const when = $('formula-when').value.trim();
    if (when) def.when = when;
    const unless = $('formula-unless').value.trim();
    if (unless) def.unless = unless;
    const eq = $('formula-equals').value.trim();
    if (eq !== '') def.equals = parseFloat(eq);
    return def;
  }
  if (kind === 'required') {
    const target = $('req-target').value;
    const fields = [...document.querySelectorAll('.req-field:checked')].map(c => c.value);
    const def = { target, fields, error_type: target === 'table' ? 'table_missing_fields' : `${target}_missing_fields` };
    if (target === 'table') { def.partial_ok = true; def.labels = Object.fromEntries(fields.map(f => [f, f.toUpperCase()])); }
    return def;
  }
  if (kind === 'compare') {
    return {
      left: { source: $('cmp-left-src').value, field: $('cmp-left-f').value },
      right: { source: $('cmp-right-src').value, field: $('cmp-right-f').value },
      compare: $('cmp-mode').value,
      error_type: 'header_qr_mismatch',
    };
  }
  if (kind === 'row_action') {
    return {
      col: 1,
      match: $('row-match').value,
      mode: $('row-mode').value,
      action: $('row-action').value,
      value_col: parseInt($('row-val-col').value, 10),
      value_cols: $('row-val-cols').value.split(',').map(s => parseInt(s.trim(), 10)).filter(Boolean),
    };
  }
  try {
    return JSON.parse($('json-raw').value || '{}');
  } catch (e) {
    alert('Неверный JSON: ' + e.message);
    return null;
  }
}

async function saveRule() {
  const pkgId = $('package-id').value;
  const def = buildDefinition();
  if (!def) return;
  const body = new FormData();
  body.append('package_id', pkgId);
  body.append('rule_code', $('rule-code').value.trim());
  body.append('rule_type', $('rule-kind').value === 'formula' ? 'formula' : $('rule-kind').value);
  body.append('severity', $('rule-severity').value);
  body.append('message_template', $('rule-message').value);
  body.append('definition_json', JSON.stringify(def));
  const rid = $('rule-edit-id').value;
  if (rid) body.append('rule_id', rid);

  const res = await fetch('/api/rules/save', { method: 'POST', body });
  if (res.redirected) window.location.href = res.url;
  else if (!res.ok) alert(await res.text());
  else window.location.reload();
}

function editRuleById(btn) {
  const r = (typeof RULES_MAP !== 'undefined') ? RULES_MAP[btn.dataset.ruleId] : null;
  if (!r) return;
  const def = r.definition || {};
  $('rule-edit-id').value = r.id;
  $('rule-code').value = r.rule_code;
  $('rule-message').value = r.message_template || '';
  $('rule-severity').value = r.severity || 4;
  let kind = r.rule_type;
  if (kind === 'required_fields') kind = 'required';
  if (kind.startsWith('column')) kind = 'formula';
  if (kind === 'compare_requisites') kind = 'json';
  $('rule-kind').value = kind;
  onKindChange();
  if (def.expr) {
    $('formula-expr').value = def.expr;
    $('formula-result').value = def.result_col || 7;
    $('formula-skip').value = (def.skip_col1 || def.skip_if_col1_in || []).join(', ');
    $('formula-when').value = def.when || '';
    $('formula-unless').value = def.unless || '';
    if (def.equals != null) $('formula-equals').value = def.equals;
  }
  $('json-raw').value = JSON.stringify(def, null, 2);
  showTab('add');
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function onKindChange() {
  const k = $('rule-kind').value;
  ['block-formula', 'block-required', 'block-compare', 'block-row', 'block-json'].forEach(id => {
    const el = $(id);
    if (el) el.style.display = 'none';
  });
  const map = { formula: 'block-formula', required: 'block-required', compare: 'block-compare', row_action: 'block-row', json: 'block-json' };
  const el = $(map[k]);
  if (el) el.style.display = 'block';
}

function onFormulaMode() {
  const m = $('formula-mode').value;
  $('block-expr-free').style.display = m === 'free' ? 'block' : 'none';
  $('block-expr-product').style.display = m === 'product' ? 'block' : 'none';
  $('block-expr-sum').style.display = m === 'sum' ? 'block' : 'none';
}

document.addEventListener('DOMContentLoaded', () => {
  if ($('rule-kind')) {
    onKindChange();
    onFormulaMode();
    if (!$('term-list').children.length) { addTerm('+'); addTerm('+'); addTerm('-'); }
  }
});
