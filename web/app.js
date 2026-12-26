const state = {
  packagePreflight: null, packageFile: null,
};

const toast = document.querySelector('#toast');

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const text = await response.text();
  let data = {};
  try { data = JSON.parse(text); } catch { data = { error: text.slice(0, 120) || '服务返回异常' }; }
  if (!response.ok) throw new Error(data.error || '操作失败');
  return data;
}

function notify(message, isError = false) {
  toast.textContent = message;
  toast.className = isError ? 'show error' : 'show';
  window.setTimeout(() => { toast.className = ''; }, 2800);
}

// ===== 标准包导入 =====
async function loadStandardImports() {
  const batches = await api('/api/standard-imports');
  document.querySelector('#standardImportCount').textContent = `${batches.length} 批`;
  const list = document.querySelector('#standardImportList');
  list.innerHTML = '';
  for (const batch of batches) {
    const row = document.createElement('div');
    row.className = 'standard-import-row';
    row.innerHTML = '<strong></strong><span></span>';
    row.querySelector('strong').textContent = batch.original_filename;
    row.querySelector('span').textContent = `${batch.source_count} 个题源 · ${batch.question_count} 道题 · ${batch.status}`;
    const del = document.createElement('button');
    del.className = 'danger ghost';
    del.textContent = '删除整批';
    del.onclick = () => deleteBatch(batch);
    row.append(del);
    list.append(row);
  }
}

async function deleteBatch(batch) {
  if (!confirm(`确定删除整批「${batch.original_filename}」吗？\n该批次 ${batch.question_count} 道题会一并从题库移除，组卷中的引用也会清掉。`)) return;
  if (!confirm('请再次确认：此操作不可撤销，建议先去设置页做一份备份。')) return;
  try {
    const result = await api(`/api/standard-imports/${batch.id}`, { method: 'DELETE', headers: { 'X-Confirm-Delete': 'DELETE' } });
    notify(`已删除整批，移除 ${result.questions} 道题`);
    bankState.options = null;
    await Promise.all([loadStandardImports(), loadDashboard(), loadReviewProgress()]);
  } catch (error) { notify(error.message, true); }
}

function renderPackageReport(report) {
  const box = document.querySelector('#packageReport');
  box.hidden = false;
  box.innerHTML = '';
  const summary = document.createElement('strong');
  summary.textContent = report.valid
    ? `预检通过：${report.source_count} 个题源，${report.question_count} 道题`
    : `预检失败：${report.errors.length} 个错误`;
  box.append(summary);
  for (const source of report.sources || []) {
    const line = document.createElement('p');
    line.textContent = `${source.name}：${source.question_count} 道题`;
    box.append(line);
  }
  for (const error of report.errors || []) {
    const line = document.createElement('p');
    line.className = 'report-error';
    line.textContent = `错误：${error}`;
    box.append(line);
  }
  for (const warning of report.warnings || []) {
    const line = document.createElement('p');
    line.className = 'report-warning';
    line.textContent = `提醒：${warning}`;
    box.append(line);
  }
  const commit = document.querySelector('#commitPackageButton');
  commit.hidden = !report.valid;
  commit.disabled = !report.valid;
}

async function preflightStandardPackage() {
  const input = document.querySelector('#standardPackageFile');
  const file = input.files[0];
  if (!file) { notify('请先选择 ZIP 标准题库包', true); return; }
  const button = document.querySelector('#preflightPackageButton');
  button.disabled = true;
  button.textContent = '正在检查…';
  try {
    const response = await fetch('/api/standard-packages/preflight', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/zip',
        'X-Filename': encodeURIComponent(file.name),
      },
      body: file,
    });
    const report = await response.json();
    if (!response.ok) throw new Error(report.error || '预检失败');
    state.packagePreflight = report;
    state.packageFile = file;
    renderPackageReport(report);
    notify(report.valid ? '标准包预检通过' : '标准包存在错误，请查看报告', !report.valid);
  } catch (error) {
    notify(error.message, true);
  } finally {
    button.disabled = false;
    button.textContent = '检查 ZIP';
  }
}

async function commitStandardPackage() {
  const report = state.packagePreflight;
  if (!report?.valid || !report.token || !state.packageFile) return;
  const button = document.querySelector('#commitPackageButton');
  button.disabled = true;
  button.textContent = '正在导入…';
  try {
    const response = await fetch(`/api/standard-packages/${report.token}/commit`, {
      method: 'POST',
      headers: { 'X-Filename': encodeURIComponent(state.packageFile.name) },
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '导入失败');
    notify(result.already_imported ? '这个标准包已经导入过' : '已进入待审核区');
    state.packagePreflight = null;
    state.packageFile = null;
    document.querySelector('#standardPackageFile').value = '';
    document.querySelector('#packageReport').hidden = true;
    button.hidden = true;
    bankState.options = null;
    await Promise.all([loadStandardImports(), loadDashboard(), loadReviewProgress()]);
  } catch (error) {
    notify(error.message, true);
    button.disabled = false;
  } finally {
    button.textContent = '确认导入待审核区';
  }
}

document.querySelector('#preflightPackageButton').addEventListener('click', preflightStandardPackage);
document.querySelector('#commitPackageButton').addEventListener('click', commitStandardPackage);

// ===== 正式题库、审核、组卷、导出和备份 =====
const bankState = {
  options: null, catalog: null, selected: new Set(), page: 1,
  paperId: null, paperItems: [],
  reviewQueue: [], reviewIndex: -1, reviewScope: 'pending',
  qc: { bank: {}, review: {} },
};
const pageNames = {dashboard:['工作概览','首页'],import:['数据检查与安全入库','导入题目'],bank:['组合筛选与批量管理','题库管理'],knowledge:['考点的唯一来源','知识点目录'],review:['人工校对','题目审核'],assemble:['本地条件筛选','挑题组卷'],export:['Word 与 PDF','试卷导出'],settings:['数据迁移与安全','设置与备份']};

function escapeHtml(value='') { return String(value).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }
// ===== 数学公式渲染（KaTeX 本地渲染，支持 $...$ / $$...$$ / \(...\) / \[...\]）=====
const MATH_DELIMITERS = [
  { left: '$$', right: '$$', display: true },
  { left: '\\[', right: '\\]', display: true },
  { left: '$', right: '$', display: false },
  { left: '\\(', right: '\\)', display: false },
];
const MATH_OPTIONS = { delimiters: MATH_DELIMITERS, throwOnError: false, strict: 'ignore' };

let _katexWaiters = null;
function whenKatexReady(cb) {
  if (typeof renderMathInElement === 'function') return cb();
  if (!_katexWaiters) {
    _katexWaiters = [cb];
    const timer = setInterval(() => {
      if (typeof renderMathInElement !== 'function') return;
      clearInterval(timer);
      const list = _katexWaiters; _katexWaiters = null;
      list.forEach(f => { try { f(); } catch (e) { console.error(e); } });
    }, 50);
  } else _katexWaiters.push(cb);
}

function typesetMath(root) {
  whenKatexReady(() => {
    root.querySelectorAll('.stem-preview,.answer-preview div,.answer-preview small,.math-preview').forEach(el=>{
      if(el.dataset.mathRendered) return;
      el.dataset.mathRendered='1';
      renderMathInElement(el, MATH_OPTIONS);
    });
  });
}

function renderLivePreview(textarea, previewBox) {
  whenKatexReady(() => {
    previewBox.innerHTML = '';
    previewBox.dataset.mathRendered = '';
    const text = textarea.value.trim();
    if (!text) { previewBox.innerHTML = '<span class="hint">（暂无内容）</span>'; return; }
    previewBox.textContent = text;
    renderMathInElement(previewBox, MATH_OPTIONS);
  });
}
function showPage(name) {
  document.querySelectorAll('.app-page').forEach(p => p.classList.toggle('active', p.dataset.pagePanel === name));
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.page === name));
  document.querySelector('#pageEyebrow').textContent = pageNames[name][0]; document.querySelector('#pageTitle').textContent = pageNames[name][1];
  if (name === 'dashboard') loadDashboard();
  if (name === 'bank') loadBank();
  if (name === 'knowledge') loadKnowledgeTree();
  if (name === 'review') loadReview(true);
  if (name === 'assemble') loadRecommendations();
  if (name === 'export') loadPapers();
  if (name === 'settings') loadSettings();
}
document.querySelector('#mainNav').addEventListener('click', e => { const b=e.target.closest('[data-page]'); if(b) showPage(b.dataset.page); });
document.querySelectorAll('[data-go]').forEach(b => b.addEventListener('click', () => showPage(b.dataset.go)));

async function loadDashboard() {
  const s = await api('/api/dashboard');
  document.querySelector('#statQuestions').textContent=s.question_count; document.querySelector('#statSources').textContent=s.source_count;
  document.querySelector('#statKnowledge').textContent=s.knowledge_count; document.querySelector('#statPending').textContent=s.pending_count;
  document.querySelector('#statPapers').textContent=s.papers_count ?? 0; document.querySelector('#statUntagged').textContent=s.untagged_count ?? 0;
  document.querySelector('#statApproved').textContent=s.approved_count ?? 0;
  document.querySelector('#navPending').textContent=s.pending_count ? s.pending_count : '';
}

// ===== 知识点目录 =====
async function ensureCatalog() {
  if (!bankState.catalog) bankState.catalog = await api('/api/knowledge-catalog');
  return bankState.catalog;
}
function catalogLevel1(catalog) { return catalog.levels.map(l => l.level_1); }
function catalogLevel2(catalog, l1) { return catalog.levels.find(l => l.level_1 === l1)?.children.map(c => c.level_2) || []; }
function catalogLevel3(catalog, l1, l2) { return catalog.levels.find(l => l.level_1 === l1)?.children.find(c => c.level_2 === l2)?.level_3_list || []; }
function kpText(p) { return `${p.level_1} › ${p.level_2} › ${p.level_3}`; }

async function fillKnowledgeSelects() {
  const catalog = await ensureCatalog();
  const paths = catalog.entries.map(kpText);
  for (const id of ['#bulkKp', '#reviewBulkKp']) {
    const select = document.querySelector(id);
    if (!select || select.dataset.ready) continue;
    select.insertAdjacentHTML('beforeend', paths.map(p => `<option>${escapeHtml(p)}</option>`).join(''));
    select.dataset.ready = '1';
  }
}

// ===== 筛选区（考点三级联动 + 质检快捷筛选）=====
const QC_DEFS = [
  { key: 'no_knowledge', label: '只看无考点', params: { has_knowledge: 'false' } },
  { key: 'no_answer', label: '只看无答案', params: { has_answer: 'false' } },
  { key: 'no_analysis', label: '只看空解析', params: { has_analysis: 'false' } },
];

function renderQcChips(scope) {
  const root = document.querySelector(scope === 'bank' ? '#bankQc' : '#reviewQc');
  if (!root || root.dataset.ready) return;
  root.dataset.ready = '1';
  root.innerHTML = '<span class="qc-label">质检：</span>';
  for (const def of QC_DEFS) {
    const chip = document.createElement('button');
    chip.className = 'qc-chip';
    chip.textContent = def.label;
    chip.onclick = () => {
      const current = bankState.qc[scope];
      current[def.key] = !current[def.key];
      chip.classList.toggle('active', !!current[def.key]);
      scope === 'bank' ? loadBank(1, true) : loadReview(true);
    };
    root.append(chip);
  }
  const clear = document.createElement('button');
  clear.className = 'qc-chip ghost';
  clear.textContent = '清除质检';
  clear.onclick = () => {
    bankState.qc[scope] = {};
    root.querySelectorAll('.qc-chip').forEach(c => c.classList.remove('active'));
    scope === 'bank' ? loadBank(1, true) : loadReview(true);
  };
  root.append(clear);
}

function applyQc(params, scope) {
  for (const def of QC_DEFS) {
    if (bankState.qc[scope][def.key]) Object.entries(def.params).forEach(([k, v]) => params.set(k, v));
  }
}

function filterMarkup(prefix) { return `<div class="filter-grid"><label>关键词<input data-filter="keyword" placeholder="题干、答案或题号"></label><label>审核状态<select data-filter="review_status"><option value="">全部</option><option>待审核</option><option>审核通过</option><option>需要修改</option></select></label><label>年份<select data-filter="year"><option value="">全部</option></select></label><label>学校名称<select data-filter="school"><option value="">全部</option></select></label><label>来源试卷<select data-filter="source"><option value="">全部</option></select></label><label>一级考点<select data-filter="level_1"><option value="">全部</option></select></label><label>二级考点<select data-filter="level_2"><option value="">全部</option></select></label><label>三级考点<select data-filter="level_3"><option value="">全部</option></select></label><label>题型<select data-filter="question_type"><option value="">全部</option></select></label><label>难度<select data-filter="difficulty"><option value="">全部</option><option>基础</option><option>进阶</option><option>高阶</option></select></label><label>插图<select data-filter="has_image"><option value="">全部</option><option value="true">有图</option><option value="false">无图</option></select></label><label>答案<select data-filter="has_answer"><option value="">全部</option><option value="true">有答案</option><option value="false">无答案</option></select></label></div><div class="filter-actions"><button data-search="${prefix}">查找题目</button><button class="ghost" data-reset="${prefix}">清空条件</button></div>`; }

function bindCascade(root) {
  const catalog = bankState.catalog;
  if (!catalog) return;
  const s1 = root.querySelector('[data-filter="level_1"]');
  const s2 = root.querySelector('[data-filter="level_2"]');
  const s3 = root.querySelector('[data-filter="level_3"]');
  const fill = (select, values, keep) => {
    select.innerHTML = '<option value="">全部</option>' +
      [...new Set(values)].map(v => `<option${v === keep ? ' selected' : ''}>${escapeHtml(v)}</option>`).join('');
  };
  const refresh3 = (keep) => fill(s3, catalogLevel3(catalog, s1.value, s2.value), keep);
  const refresh2 = (keep) => { fill(s2, catalogLevel2(catalog, s1.value), keep); refresh3(s3.value); };
  s1.onchange = () => { refresh2(''); };
  s2.onchange = () => { refresh3(''); };
  fill(s1, catalogLevel1(catalog), s1.value);
  refresh2(s2.value);
}

async function ensureFilters() {
  await ensureCatalog();
  if (!bankState.options) bankState.options = await api('/api/filter-options');
  for (const [id,prefix] of [['bankFilters','bank'],['assemblyFilters','assembly']]) {
    const root=document.querySelector('#'+id); if(root.dataset.ready) continue; root.innerHTML=filterMarkup(prefix); root.dataset.ready='1';
    const add=(key,values,field)=>{ const s=root.querySelector(`[data-filter="${key}"]`); [...new Set(values.map(v=>field?v[field]:v).filter(Boolean))].forEach(v=>s.insertAdjacentHTML('beforeend',`<option>${escapeHtml(v)}</option>`)); };
    add('year',bankState.options.sources,'year'); add('school',bankState.options.schools||[]); add('source',bankState.options.sources,'name'); add('question_type',bankState.options.question_types);
    bindCascade(root);
    root.querySelector('[data-search]').addEventListener('click',()=>prefix==='bank'?loadBank(1,true):loadRecommendations());
    root.querySelector('[data-reset]').addEventListener('click',()=>{root.querySelectorAll('input,select').forEach(x=>x.value=''); bindCascade(root); prefix==='bank'?loadBank(1,true):loadRecommendations();});
  }
  await fillKnowledgeSelects();
}
function readFilters(rootId) { const p=new URLSearchParams(); document.querySelector(rootId).querySelectorAll('[data-filter]').forEach(el=>{if(el.value)p.set(el.dataset.filter,el.value)}); return p; }

// ===== 题目卡片 =====
function kpTagsHtml(q) { const kps=q.knowledge_points||[]; if(!kps.length) return `<div class="kp-tags"><span class="kp-tag kp-empty">未标注考点</span></div>`; return `<div class="kp-tags">${kps.map(p=>`<span class="kp-tag">${escapeHtml(kpText(p))}</span>`).join('')}</div>`; }
// 题干/答案富文本：markdown 表格转 <table>，其余行按纯文本保留（公式交给 KaTeX 渲染）
function stemHtml(text) {
  if (!text || !text.trim()) return '[暂无题干文字]';
  const lines = String(text).split('\n');
  const isRow = l => /^\s*\|.*\|\s*$/.test(l);
  const isSep = l => /^\s*\|[\s:|-]+\|\s*$/.test(l);
  const cells = row => row.trim().replace(/^\||\|$/g,'').split('|').map(s=>escapeHtml(s.trim()));
  let html = '', i = 0;
  while (i < lines.length) {
    if (isRow(lines[i]) && i+1 < lines.length && isSep(lines[i+1])) {
      let table = '<thead><tr>' + cells(lines[i]).map(c=>`<th>${c}</th>`).join('') + '</tr></thead><tbody>';
      i += 2;
      while (i < lines.length && isRow(lines[i])) {
        table += '<tr>' + cells(lines[i]).map(c=>`<td>${c}</td>`).join('') + '</tr>';
        i++;
      }
      html += `<table class="md-table">${table}</tbody></table>`;
    } else {
      html += escapeHtml(lines[i]) + '\n';
      i++;
    }
  }
  return html;
}
function questionCard(q, mode='bank') {
  const checked=bankState.selected.has(q.id)?'checked':'';
  const checkbox = mode==='assembly' ? '' : `<input class="question-check" type="checkbox" ${checked}>`;
  const quick = mode==='review'
    ? `<button class="ok" data-approve>通过</button><button class="warn" data-needfix>需要修改</button>`
    : '';
  const add = mode==='assembly' ? '<button data-add>加入组卷</button>' : '';
  return `<article class="question-card" data-id="${q.id}"><div class="question-card-head">${checkbox}<b>${escapeHtml(q.source_name)} · 第 ${escapeHtml(q.original_number)} 题</b><span class="status ${q.review_status==='审核通过'?'approved':''}">${escapeHtml(q.review_status)}</span></div><div class="stem-preview">${stemHtml(q.stem_markdown)}</div>${kpTagsHtml(q)}${q.preview_image_id?`<img class="card-image" src="/api/bank/images/${q.preview_image_id}" alt="题目原始插图">`:''}<details class="answer-preview"><summary>${q.answer_markdown?'预览答案':'暂无答案'}</summary>${q.answer_markdown?`<div>${stemHtml(q.answer_markdown)}</div>`:''}${q.analysis_markdown?`<small>${escapeHtml(q.analysis_markdown)}</small>`:''}</details><div class="meta-row"><span>${escapeHtml(q.question_type||'未分类')}</span><span>${escapeHtml(q.difficulty||'未设难度')}</span><span>${q.image_count?`${q.image_count} 张插图`:'纯文字'}</span><span>${q.answer_markdown?'有答案':'无答案'}</span></div><div class="card-actions"><button class="secondary" data-view>查看编辑</button>${quick}${add}</div></article>`;
}

async function quickReview(id, status) {
  await api('/api/bank/questions/bulk', { method: 'POST', body: JSON.stringify({ ids: [id], review_status: status }) });
}

function bindCards(root, mode) {
  root.querySelectorAll('.question-card').forEach(card=>{
    const id=Number(card.dataset.id);
    card.querySelector('[data-view]').onclick=()=>openBankQuestion(id);
    const check=card.querySelector('.question-check');
    if(check)check.onchange=()=>{ check.checked?bankState.selected.add(id):bankState.selected.delete(id); updateSelectionCount(); };
    const add=card.querySelector('[data-add]'); if(add)add.onclick=()=>addToPaper(id);
    const approve=card.querySelector('[data-approve]');
    if(approve)approve.onclick=async()=>{ try{ await quickReview(id,'审核通过'); card.classList.add('dismissed'); notify('已审核通过'); await refreshAfterReview(); }catch(e){notify(e.message,true);} };
    const needfix=card.querySelector('[data-needfix]');
    if(needfix)needfix.onclick=async()=>{ try{ await quickReview(id,'需要修改'); card.classList.add('dismissed'); notify('已标记为需要修改'); await refreshAfterReview(); }catch(e){notify(e.message,true);} };
  });
}

async function refreshAfterReview() {
  await Promise.all([loadDashboard(), loadReviewProgress()]);
}

function updateSelectionCount() {
  const n = bankState.selected.size;
  const label = document.querySelector('#selectionCount');
  if (label) label.textContent = n ? `已选 ${n} 道` : '';
}

// ===== 题库管理 =====
async function loadBank(page=bankState.page, resetSelection=false) {
  await ensureFilters();
  renderQcChips('bank');
  if (resetSelection) bankState.selected.clear();
  bankState.page=page;
  const p=readFilters('#bankFilters'); applyQc(p,'bank');
  p.set('page',page); p.set('page_size','18');
  const result=await api('/api/bank/questions?'+p);
  const root=document.querySelector('#bankResults');
  root.innerHTML=result.items.map(q=>questionCard(q)).join('')||'<div class="empty-card">没有找到符合条件的题目</div>';
  bindCards(root,'bank'); updateSelectionCount(); typesetMath(root);
  document.querySelector('#bankResultCount').textContent=`${result.total} 道题`;
  const pages=Math.ceil(result.total/result.page_size);
  document.querySelector('#bankPagination').innerHTML=pages>1?`<button ${page<=1?'disabled':''} data-p="${page-1}">上一页</button><span>第 ${page} / ${pages} 页</span><button ${page>=pages?'disabled':''} data-p="${page+1}">下一页</button>`:'';
  document.querySelectorAll('#bankPagination [data-p]').forEach(b=>b.onclick=()=>loadBank(Number(b.dataset.p), true));
}

async function bulkAction(payload, message, scope='bank') {
  const ids=[...bankState.selected];
  if(!ids.length) return notify('请先勾选题目', true);
  try {
    await api('/api/bank/questions/bulk',{method:'POST',body:JSON.stringify({ids, ...payload})});
    bankState.selected.clear();
    notify(message(ids.length));
    await Promise.all([loadDashboard(), loadReviewProgress()]);
    scope==='bank' ? await loadBank(1, true) : await loadReview(true);
  } catch (error) { notify(error.message, true); }
}

function parseKpOption(value) {
  const parts = value.split('›').map(s => s.trim()).filter(Boolean);
  return parts.length === 3 ? { level_1: parts[0], level_2: parts[1], level_3: parts[2] } : null;
}

function bindBulkBar(scope) {
  const prefix = scope === 'bank' ? '' : 'review';
  const approveId = scope === 'bank' ? '#bulkApproveButton' : '#reviewBulkApprove';
  const needFixId = scope === 'bank' ? '#bulkNeedFixButton' : '#reviewBulkNeedFix';
  const diffId = scope === 'bank' ? '#bulkDifficulty' : '#reviewBulkDifficulty';
  const kpId = scope === 'bank' ? '#bulkKp' : '#reviewBulkKp';
  const approve = document.querySelector(approveId);
  if (approve) approve.onclick = () => bulkAction({ review_status: '审核通过' }, n => `已审核通过 ${n} 道题`, scope);
  const needFix = document.querySelector(needFixId);
  if (needFix) needFix.onclick = () => bulkAction({ review_status: '需要修改' }, n => `已标记 ${n} 道题为需要修改`, scope);
  const diff = document.querySelector(diffId);
  if (diff) diff.onchange = () => {
    const value = diff.value; diff.value = '';
    if (!value) return;
    bulkAction({ difficulty: value }, n => `已为 ${n} 道题设置难度「${value}」`, scope);
  };
  const kp = document.querySelector(kpId);
  if (kp) kp.onchange = () => {
    const value = kp.value; kp.value = '';
    const point = parseKpOption(value);
    if (!point) return;
    bulkAction({ knowledge_points: [point], knowledge_mode: 'append' }, n => `已为 ${n} 道题追加考点「${kpText(point)}」`, scope);
  };
  const clear = scope === 'bank' ? document.querySelector('#clearSelectionButton') : document.querySelector('#reviewClearSelection');
  if (clear) clear.onclick = () => { bankState.selected.clear(); scope==='bank'?loadBank(bankState.page):loadReview(true); };
}

// ===== 审核 =====
async function loadReviewProgress() {
  const p = await api('/api/review-progress');
  const box = document.querySelector('#reviewProgress');
  box.innerHTML = `<div class="progress-track"><div class="progress-fill" style="width:${p.percent}%"></div></div>
    <p class="hint">已审核 ${p.approved} / ${p.total} 题（${p.percent}%） · 需要修改 ${p.needs_fix} · 待处理 ${p.pending} · 无答案 ${p.no_answer} · 空解析 ${p.no_analysis}</p>`;
  const nav = document.querySelector('#navPending');
  if (nav) nav.textContent = p.pending ? p.pending : '';
}

const REVIEW_SCOPES = [
  { key: 'pending', label: '待处理', statuses: ['待审核', '需要修改'], empty: '所有题目都已审核完毕' },
  { key: 'waiting', label: '待审核', statuses: ['待审核'], empty: '没有待审核的题目' },
  { key: 'needfix', label: '需要修改', statuses: ['需要修改'], empty: '没有需要修改的题目' },
  { key: 'approved', label: '已通过（回看）', statuses: ['审核通过'], empty: '还没有审核通过的题目' },
  { key: 'all', label: '全部', statuses: [], empty: '题库中还没有题目' },
];

async function loadReview(clearSelection=false) {
  renderQcChips('review');
  if (clearSelection) bankState.selected.clear();
  const scope = REVIEW_SCOPES.find(s => s.key === (bankState.reviewScope || 'pending')) || REVIEW_SCOPES[0];
  const p = new URLSearchParams();
  applyQc(p, 'review');
  p.set('page_size', '100');
  let items;
  if (!scope.statuses.length) {
    items = (await api('/api/bank/questions?'+p)).items;
  } else {
    const responses = await Promise.all(
      scope.statuses.map(s => api('/api/bank/questions?'+withParam(p,'review_status',s)))
    );
    items = responses.flatMap(r => r.items);
  }
  bankState.reviewQueue = (bankState.reviewScope || 'pending') === 'pending' ? items.map(q=>q.id) : [];
  const root=document.querySelector('#reviewResults');
  root.innerHTML=items.map(q=>questionCard(q,'review')).join('')||`<div class="empty-card">${scope.empty}</div>`;
  bindCards(root,'review'); updateSelectionCount(); typesetMath(root);
  renderReviewScopeTabs();
  await loadReviewProgress();
}
function renderReviewScopeTabs() {
  const box = document.querySelector('#reviewScopeTabs');
  if (!box) return;
  const current = bankState.reviewScope || 'pending';
  box.innerHTML = REVIEW_SCOPES.map(s =>
    `<button class="scope-tab${s.key===current?' active':''}" data-scope="${s.key}">${s.label}</button>`
  ).join('');
  box.querySelectorAll('[data-scope]').forEach(b => {
    b.onclick = () => { bankState.reviewScope = b.dataset.scope; loadReview(true); };
  });
}
function withParam(params, key, value) { const p=new URLSearchParams(params); p.set(key,value); return p.toString(); }
document.querySelector('#reviewRefresh').onclick=()=>loadReview(true);

// ===== 编辑弹窗（连续审核 + 考点目录联动）=====
function kpSelectMarkup(level, values, selected) {
  return `<select data-kp="${level}"><option value="">请选择</option>` +
    values.map(v=>`<option${v===selected?' selected':''}>${escapeHtml(v)}</option>`).join('') + '</select>';
}
function kpRowMarkup(point) {
  const catalog = bankState.catalog;
  const l1 = point?.level_1 || '';
  const l2 = point?.level_2 || '';
  const l3 = point?.level_3 || '';
  const l1s = catalog ? catalogLevel1(catalog) : [l1].filter(Boolean);
  const l2s = catalog ? catalogLevel2(catalog, l1) : [l2].filter(Boolean);
  const l3s = catalog ? catalogLevel3(catalog, l1, l2) : [l3].filter(Boolean);
  return `<div class="kp-row">${kpSelectMarkup('1', l1s, l1)}${kpSelectMarkup('2', l2s, l2)}${kpSelectMarkup('3', l3s, l3)}<button class="danger" data-remove-kp>删除</button></div>`;
}
function bindKpRow(row) {
  const catalog = bankState.catalog;
  if (!catalog) return;
  const s = level => row.querySelector(`[data-kp="${level}"]`);
  const fill = (select, values) => { select.innerHTML = '<option value="">请选择</option>' + values.map(v=>`<option>${escapeHtml(v)}</option>`).join(''); };
  s('1').onchange = () => { fill(s('2'), catalogLevel2(catalog, s('1').value)); fill(s('3'), []); };
  s('2').onchange = () => { fill(s('3'), catalogLevel3(catalog, s('1').value, s('2').value)); };
}
function readKps(body) {
  return [...body.querySelectorAll('.kp-row')]
    .map(r => { const v = level => r.querySelector(`[data-kp="${level}"]`).value.trim(); return { level_1: v('1'), level_2: v('2'), level_3: v('3') }; })
    .filter(p => p.level_1 && p.level_2 && p.level_3);
}

function gotoReview(delta) {
  const queue = bankState.reviewQueue;
  if (!queue.length) return notify('当前没有可切换的题目', true);
  const next = bankState.reviewIndex + delta;
  if (next < 0) return notify('已经是第一道题');
  if (next >= queue.length) return notify('已经是最后一道题');
  openBankQuestion(queue[next]);
}

async function openBankQuestion(id) {
  await ensureCatalog();
  const inQueue = bankState.reviewQueue.includes(id);
  if (inQueue) bankState.reviewIndex = bankState.reviewQueue.indexOf(id);
  else bankState.reviewIndex = -1;
  let q;
  try { q = await api(`/api/bank/questions/${id}`); } catch (e) { return notify(e.message, true); }
  const body=document.querySelector('#questionDialogBody');
  const pointRows=q.knowledge_points.map(kpRowMarkup).join('');
  const quickOptions = bankState.catalog.entries.map(p=>`<option>${escapeHtml(kpText(p))}</option>`).join('');
  const position = inQueue ? `（第 ${bankState.reviewIndex+1} / ${bankState.reviewQueue.length} 道）` : '';
  body.innerHTML=`<div class="dialog-nav"><button id="prevQuestion" class="ghost" ${inQueue?'':'hidden'}>← 上一题</button><span class="hint">${escapeHtml(q.source_name)} · 原题 ${escapeHtml(q.original_number)} ${position}</span><button id="nextQuestion" class="ghost" ${inQueue?'':'hidden'}>下一题 →</button></div><h2 class="question-editor-title">${escapeHtml(q.source_name)} · 原题 ${escapeHtml(q.original_number)}</h2><div class="editor-grid"><label>原题号<input id="editNumber" value="${escapeHtml(q.original_number)}"></label><label>题型<input id="editType" value="${escapeHtml(q.question_type)}"></label><label>难度<select id="editDifficulty"><option value="">未设置</option><option>基础</option><option>进阶</option><option>高阶</option></select></label><label>审核状态<select id="editStatus"><option>待审核</option><option>审核通过</option><option>需要修改</option></select></label></div><label class="editor-field">题干（支持 LaTeX）<textarea id="editStem" rows="7">${escapeHtml(q.stem_markdown)}</textarea></label><div class="math-preview" id="stemLivePreview"></div><div class="original-images">${q.images.map(i=>`<img src="/api/bank/images/${i.id}" alt="原始插图">`).join('')}</div><label class="editor-field">原答案<textarea id="editAnswer" rows="4">${escapeHtml(q.answer_markdown)}</textarea></label><div class="math-preview" id="answerLivePreview"></div><label class="editor-field">原解析<textarea id="editAnalysis" rows="7">${escapeHtml(q.analysis_markdown)}</textarea></label><div class="editor-origin"><label>答案来源<select id="editOrigin"><option>原卷</option><option>AI生成</option><option>无答案</option></select></label></div><div class="section-title editor-section-title"><h3>考点 <span>从目录选择，共 ${bankState.catalog.total} 条</span></h3><button id="addKp" class="secondary">＋ 添加考点</button></div><div id="editKps">${pointRows}</div><div class="kp-quick"><label>从目录快速添加<select id="quickKp"><option value="">选择一条三级考点…</option>${quickOptions}</select></label></div><div class="dialog-actions">${q.source_pdf_path?`<a class="button-link secondary" href="/api/bank/questions/${id}/source-pdf" target="_blank">查看来源 PDF</a>`:''}<button id="deleteBankQuestion" class="danger">删除题目</button><button id="needFixButton" class="secondary">标记需要修改</button><button id="approveButton" class="ok">通过并下一题</button><button id="saveBankQuestion">保存修改</button></div><p class="hint editor-shortcuts">快捷键：Y 通过并下一题 · N 标记需要修改 · ← → 切换题目</p>`;
  body.querySelector('#editDifficulty').value=q.difficulty||''; body.querySelector('#editStatus').value=q.review_status; body.querySelector('#editOrigin').value=q.answer_origin||'原卷';
  const bindRemove=()=>body.querySelectorAll('[data-remove-kp]').forEach(b=>b.onclick=()=>b.closest('.kp-row').remove()); bindRemove();
  const stemBox=body.querySelector('#stemLivePreview'), answerBox=body.querySelector('#answerLivePreview');
  let previewTimer=null;
  const schedulePreview=()=>{ clearTimeout(previewTimer); previewTimer=setTimeout(()=>{ renderLivePreview(body.querySelector('#editStem'),stemBox); renderLivePreview(body.querySelector('#editAnswer'),answerBox); }, 300); };
  body.querySelector('#editStem').addEventListener('input', schedulePreview);
  body.querySelector('#editAnswer').addEventListener('input', schedulePreview);
  schedulePreview();
  body.querySelectorAll('.kp-row').forEach(bindKpRow);
  body.querySelector('#addKp').onclick=()=>{ const row=document.createElement('div'); row.className='kp-row'; row.innerHTML=kpRowMarkup(null).replace(/^<div class="kp-row">|<\/div>$/g,''); body.querySelector('#editKps').append(row); row.querySelector('[data-remove-kp]').onclick=()=>row.remove(); bindKpRow(row); };
  body.querySelector('#quickKp').onchange=e=>{ const point=parseKpOption(e.target.value); e.target.value=''; if(!point) return; const row=document.createElement('div'); row.className='kp-row'; row.innerHTML=kpRowMarkup(point).replace(/^<div class="kp-row">|<\/div>$/g,''); body.querySelector('#editKps').append(row); row.querySelector('[data-remove-kp]').onclick=()=>row.remove(); bindKpRow(row); };

  const collect = () => ({
    original_number: body.querySelector('#editNumber').value,
    question_type: body.querySelector('#editType').value,
    difficulty: body.querySelector('#editDifficulty').value,
    review_status: body.querySelector('#editStatus').value,
    stem: body.querySelector('#editStem').value,
    answer: body.querySelector('#editAnswer').value,
    analysis: body.querySelector('#editAnalysis').value,
    answer_origin: body.querySelector('#editOrigin').value,
    knowledge_points: readKps(body),
  });

  body.querySelector('#saveBankQuestion').onclick=async()=>{
    try {
      await api(`/api/bank/questions/${id}`,{method:'POST',body:JSON.stringify(collect())});
      notify('题目已保存');
      document.querySelector('#questionDialog').close();
      await Promise.all([loadDashboard(),loadBank(),loadReview(true)]);
    } catch(error){ notify(error.message, true); }
  };
  body.querySelector('#approveButton').onclick=async()=>{
    try {
      await api(`/api/bank/questions/${id}`,{method:'POST',body:JSON.stringify({...collect(), review_status:'审核通过'})});
      notify('已审核通过');
      if (inQueue && bankState.reviewIndex < bankState.reviewQueue.length - 1) { gotoReview(1); }
      else { document.querySelector('#questionDialog').close(); await Promise.all([loadDashboard(),loadBank(bankState.page),loadReview(true)]); }
    } catch(error){ notify(error.message, true); }
  };
  body.querySelector('#needFixButton').onclick=async()=>{
    try {
      await api(`/api/bank/questions/${id}`,{method:'POST',body:JSON.stringify({...collect(), review_status:'需要修改'})});
      notify('已标记为需要修改');
      document.querySelector('#questionDialog').close();
      await Promise.all([loadDashboard(),loadBank(bankState.page),loadReview(true)]);
    } catch(error){ notify(error.message, true); }
  };
  body.querySelector('#deleteBankQuestion').onclick=async()=>{if(!confirm('确定删除这道题吗？这是第一次确认。')||!confirm('请再次确认：删除后将从题库和组卷选择中隐藏。'))return; try{ const response=await fetch(`/api/bank/questions/${id}`,{method:'DELETE',headers:{'X-Confirm-Delete':'DELETE'}}); const result=await response.json(); if(!response.ok)throw new Error(result.error); notify('题目已删除'); document.querySelector('#questionDialog').close(); await Promise.all([loadDashboard(),loadBank(bankState.page),loadReview(true)]); }catch(error){notify(error.message,true);} };
  if (inQueue) {
    body.querySelector('#prevQuestion').onclick=()=>gotoReview(-1);
    body.querySelector('#nextQuestion').onclick=()=>gotoReview(1);
  }
  document.querySelector('#questionDialog').showModal();
}

document.addEventListener('keydown', e => {
  const dialog = document.querySelector('#questionDialog');
  if (!dialog.open) return;
  if (e.target.closest('input,textarea,select')) return;
  const key = e.key.toLowerCase();
  if (key === 'y') { e.preventDefault(); const b = document.querySelector('#approveButton'); if (b) b.click(); }
  else if (key === 'n') { e.preventDefault(); const b = document.querySelector('#needFixButton'); if (b) b.click(); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); const b = document.querySelector('#nextQuestion'); if (b && !b.hidden) b.click(); }
  else if (e.key === 'ArrowLeft') { e.preventDefault(); const b = document.querySelector('#prevQuestion'); if (b && !b.hidden) b.click(); }
});

// ===== 组卷 =====
// 挑题组卷只出「审核通过」的题：审核是进入组卷的闸门。
// 用户显式选择了审核状态时尊重其选择；勾选「包含未审核」时放开闸门。
function assembleGateOpen() { const el = document.querySelector('#assembleIncludePending'); return !!el && el.checked; }

async function loadRecommendations(){
  await ensureFilters();
  const p=readFilters('#assemblyFilters');
  const gated = !assembleGateOpen() && !p.get('review_status');
  if (gated) p.set('review_status','审核通过');
  p.set('page_size','50');
  const r=await api('/api/bank/questions?'+p);
  const root=document.querySelector('#recommendResults');
  root.innerHTML=r.items.map(q=>questionCard(q,'assembly')).join('')||'<div class="empty-card">没有符合当前条件的题目</div>';
  bindCards(root,'assembly'); typesetMath(root);
  await renderAssembleGate(gated, r.total);
}

async function renderAssembleGate(gated, shown) {
  const box=document.querySelector('#assembleGate'); if(!box) return;
  const s=await api('/api/dashboard');
  const approved = s.approved_count ?? 0;
  const pending = s.pending_count ?? 0;
  const needfix = s.needs_fix_count ?? 0;
  let text;
  if (gated) {
    text = `当前只显示<b>审核通过</b>的题目，可直接用于组卷。题库中还有 ${pending} 道未审核、${needfix} 道待修改，已自动排除。`;
    if (approved === 0 && pending > 0) {
      text += ` <span class="gate-warn">还没有任何题目通过审核，请先到「题目审核」处理。</span>`;
    }
  } else {
    text = `已放开闸门，当前结果<b>包含未审核题目</b>（未审核 ${pending} 道 · 待修改 ${needfix} 道）。这些题未经校对，请谨慎选用。`;
  }
  box.innerHTML = `<div class="gate-bar${gated?'':' open'}"><span>${text}</span></div><div class="gate-count">${shown} 道候选</div>`;
}
document.querySelector('#assembleIncludePending').onchange = () => loadRecommendations();
async function pushToPaper(id) {
  if (bankState.paperItems.some(q=>q.id===id)) return { result: 'dup' };
  const q = await api(`/api/bank/questions/${id}`);
  bankState.paperItems.push(q);
  return { result: q.review_status === '审核通过' ? 'ok' : 'warn', status: q.review_status };
}
async function addToPaper(id){
  try{
    const { result, status } = await pushToPaper(id);
    renderPaperItems();
    if (result === 'dup') notify('这道题已在组卷中', true);
    else if (result === 'warn') notify(`已加入，但这道题仍是「${status}」，建议先审核`, true);
    else notify('已加入组卷');
  }catch(e){notify(e.message,true);}
}
function renderPaperItems(){const root=document.querySelector('#paperItems');root.innerHTML=bankState.paperItems.map((q,i)=>`<div class="paper-item" data-i="${i}"><span>${i+1}. ${escapeHtml(q.source_name)} 第${escapeHtml(q.original_number)}题</span><div><button data-up class="ghost">↑</button><button data-down class="ghost">↓</button><button data-remove class="danger">删除</button></div></div>`).join('')||'<p class="hint">从左侧筛选结果加入题目。</p>';root.querySelectorAll('.paper-item').forEach(row=>{const i=Number(row.dataset.i);row.querySelector('[data-remove]').onclick=()=>{bankState.paperItems.splice(i,1);renderPaperItems()};row.querySelector('[data-up]').onclick=()=>{if(i){[bankState.paperItems[i-1],bankState.paperItems[i]]=[bankState.paperItems[i],bankState.paperItems[i-1]];renderPaperItems()}};row.querySelector('[data-down]').onclick=()=>{if(i<bankState.paperItems.length-1){[bankState.paperItems[i+1],bankState.paperItems[i]]=[bankState.paperItems[i],bankState.paperItems[i+1]];renderPaperItems()}};});}
document.querySelector('#newPaperButton').onclick=()=>{bankState.paperId=null;bankState.paperItems=[];document.querySelector('#paperTitle').value='小学奥数练习';renderPaperItems()};

function readExportOptions() {
  return {
    exam_time: document.querySelector('#optExamTime').value,
    total_score: document.querySelector('#optTotalScore').value,
    points: document.querySelector('#optPoints').value,
    answer_space: document.querySelector('#optAnswerSpace').value,
    show_header: document.querySelector('#optHeader').checked,
    show_meta: document.querySelector('#optMeta').checked,
    show_page_number: document.querySelector('#optPageNumber').checked,
  };
}
function applyExportOptions(options) {
  if (!options) return;
  document.querySelector('#optExamTime').value = options.exam_time || '';
  document.querySelector('#optTotalScore').value = options.total_score || '';
  document.querySelector('#optPoints').value = options.points || '';
  document.querySelector('#optAnswerSpace').value = String(options.answer_space ?? 0);
  document.querySelector('#optHeader').checked = !!options.show_header;
  document.querySelector('#optMeta').checked = !!options.show_meta;
  document.querySelector('#optPageNumber').checked = options.show_page_number !== false;
}

document.querySelector('#savePaperButton').onclick=async()=>{
  if(!bankState.paperItems.length)return notify('请先加入题目',true);
  try {
    if(!bankState.paperId){const r=await api('/api/papers',{method:'POST',body:JSON.stringify({title:document.querySelector('#paperTitle').value})});bankState.paperId=r.id;}
    await api(`/api/papers/${bankState.paperId}`,{method:'POST',body:JSON.stringify({title:document.querySelector('#paperTitle').value,include_answers:document.querySelector('#paperAnswers').checked,question_ids:bankState.paperItems.map(q=>q.id),export_options:readExportOptions()})});
    notify('组卷清单与版式已保存'); loadPapers();
  } catch(e){ notify(e.message,true); }
};
document.querySelector('#addSelectedToPaper').onclick=async()=>{
  const ids=[...bankState.selected]; if(!ids.length)return notify('请先勾选题目',true);
  let warn=0, dup=0;
  try{
    for(const id of ids){ const r=await pushToPaper(id); if(r.result==='warn')warn++; if(r.result==='dup')dup++; }
  }catch(e){ renderPaperItems(); return notify(e.message,true); }
  renderPaperItems(); showPage('assemble');
  const added=ids.length-dup-warn;
  if(warn) notify(`已加入 ${added} 道，另有 ${warn} 道尚未审核通过`, true);
  else notify(dup ? `已加入 ${added} 道，${dup} 道重复已跳过` : `已加入 ${added} 道题`);
};

async function loadPapers(){
  const papers=await api('/api/papers'),root=document.querySelector('#paperList');
  root.innerHTML=papers.map(p=>`<div class="table-row"><div><b>${escapeHtml(p.title)}</b><small>${p.item_count} 道题 · ${p.include_answers?'含答案':'不含答案'}</small></div><div class="row-actions"><button data-open="${p.id}" class="secondary">继续编辑</button><button data-copy="${p.id}" class="ghost">另存为</button><button data-export="docx" data-id="${p.id}">导出 Word</button><button data-export="pdf" data-id="${p.id}">导出 PDF</button><button data-del="${p.id}" class="danger ghost">删除</button></div></div>`).join('')||'<p class="hint">还没有保存的组卷清单。</p>';
  root.querySelectorAll('[data-open]').forEach(b=>b.onclick=async()=>{const p=await api(`/api/papers/${b.dataset.open}`);bankState.paperId=p.id;bankState.paperItems=p.items;document.querySelector('#paperTitle').value=p.title;document.querySelector('#paperAnswers').checked=!!p.include_answers;applyExportOptions(p.export_options);renderPaperItems();showPage('assemble')});
  root.querySelectorAll('[data-copy]').forEach(b=>b.onclick=async()=>{try{const r=await api(`/api/papers/${b.dataset.copy}/duplicate`,{method:'POST'});notify('已另存为新清单');loadPapers();}catch(e){notify(e.message,true);}});
  root.querySelectorAll('[data-del]').forEach(b=>b.onclick=async()=>{if(!confirm('确定删除这份组卷清单吗？题目本身不受影响。'))return;try{if(bankState.paperId===Number(b.dataset.del)){bankState.paperId=null;bankState.paperItems=[];renderPaperItems();}await api(`/api/papers/${b.dataset.del}`,{method:'DELETE'});notify('组卷清单已删除');loadPapers();}catch(e){notify(e.message,true);}});
  root.querySelectorAll('[data-export]').forEach(b=>b.onclick=()=>exportPaper(b.dataset.id,b.dataset.export));
}
async function exportPaper(id,format){notify('正在生成文件…');try{const r=await api(`/api/papers/${id}/export/${format}`,{method:'POST'});const box=document.querySelector('#exportWarnings');if(r.warnings.length){box.hidden=false;box.innerHTML='<b>导出提醒</b>'+r.warnings.map(x=>`<p>${escapeHtml(x)}</p>`).join('')}else box.hidden=true;window.location.href=r.download_url;notify('导出完成');}catch(e){notify(e.message,true);}}

// ===== 知识点目录维护 =====
const kpState = { data: null, expanded: new Set(), expanded2: new Set(), inited: false, q: '' };

async function loadKnowledgeTree() {
  kpState.data = await api('/api/knowledge-points');
  // 首次进入默认展开全部一级，否则看到的只是一排折叠着的分类名
  if (!kpState.inited) {
    kpState.data.tree.forEach(l1 => kpState.expanded.add(l1.level_1));
    kpState.inited = true;
  }
  bankState.catalog = null;          // 目录变了，让编辑端与筛选端重新拉取
  bankState.options = null;
  renderKpStats();
  renderKpTree();
}

function renderKpStats() {
  const d = kpState.data;
  if (!d) return;
  const pct = d.total ? Math.round((d.used / d.total) * 100) : 0;
  document.querySelector('#kpStats').innerHTML =
    `<div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
     <p class="hint">目录共 ${d.total} 条考点，已使用 ${d.used} 条（${pct}%） · 未标注考点的题 ${d.untagged_questions} 道 · 版本 ${escapeHtml(d.catalog_version || '1.0')}</p>`;
}

function filterKpTree(query, hideEmpty) {
  const hit = t => !query || String(t).includes(query);
  const out = [];
  for (const l1 of kpState.data.tree) {
    const l1Hit = hit(l1.level_1);
    const l2s = [];
    for (const l2 of l1.children) {
      const l2Hit = l1Hit || hit(l2.level_2);
      const leaves = l2.children.filter(leaf => {
        if (hideEmpty && leaf.question_count === 0) return false;
        return l2Hit || hit(leaf.level_3);
      });
      if (leaves.length) l2s.push({ ...l2, children: leaves });
    }
    if (l2s.length) out.push({ ...l1, children: l2s });
  }
  return out;
}

function renderKpTree() {
  if (!kpState.data) return;
  const query = (document.querySelector('#kpSearchInput').value || '').trim();
  const hideEmpty = document.querySelector('#kpHideEmpty').checked;
  kpState.q = query;
  const tree = filterKpTree(query, hideEmpty);
  const root = document.querySelector('#kpTree');
  if (!tree.length) {
    root.innerHTML = '<div class="empty-card">没有匹配的考点</div>';
    return;
  }
  const attr = v => escapeHtml(v).replace(/"/g, '&quot;');
  const parts = [];
  for (const l1 of tree) {
    const open = query ? true : kpState.expanded.has(l1.level_1);
    parts.push(`<div class="kp-group${open ? ' open' : ''}">
      <div class="kpt-row kpt-row-1" data-row-level="1" data-l1="${attr(l1.level_1)}">
        <button class="kp-fold" data-fold="${attr(l1.level_1)}" title="展开／收起" aria-label="展开或收起"></button>
        <span class="kp-grip" draggable="true" title="拖动调整顺序"></span>
        <span class="kp-name">${escapeHtml(l1.level_1)}</span>
        <span class="kp-count${l1.question_count ? '' : ' zero'}">${l1.question_count} 题</span>
        <span class="kp-btns">
          <button class="ghost" data-add-level="2" data-l1="${attr(l1.level_1)}" title="在这个一级下新增考点">＋ 二级/三级</button>
          <button class="ghost" data-level="1" data-l1="${attr(l1.level_1)}" data-label="${attr(l1.level_1)}" data-count="${l1.question_count}" data-rename="1">改名</button>
          <button class="danger" data-level="1" data-l1="${attr(l1.level_1)}" data-label="${attr(l1.level_1)}" data-count="${l1.question_count}" data-del="1">删除</button>
        </span>
      </div>`);
    if (open) {
      for (const l2 of l1.children) {
        const key2 = `${l1.level_1}||${l2.level_2}`;
        const open2 = query ? true : kpState.expanded2.has(key2);
        parts.push(`<div class="kpt-row kpt-row-2${open2 ? ' kp-open' : ''}" data-row-level="2" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}">
          <button class="kp-fold" data-fold2="${attr(key2)}" title="展开／收起" aria-label="展开或收起"></button>
          <span class="kp-grip" draggable="true" title="拖动调整顺序"></span>
          <span class="kp-key">${escapeHtml(l2.level_2)}</span>
          <span class="kp-count${l2.question_count ? '' : ' zero'}">${l2.question_count} 题</span>
          <span class="kp-btns">
            <button class="ghost" data-add-level="3" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" title="在这个二级下新增三级考点">＋ 三级</button>
            <button class="ghost" data-level="2" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" data-label="${attr(l2.level_2)}" data-count="${l2.question_count}" data-rename="1">改名</button>
            <button class="danger" data-level="2" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" data-label="${attr(l2.level_2)}" data-count="${l2.question_count}" data-del="1">删除</button>
          </span>
        </div>`);
        if (!open2) continue;
        for (const leaf of l2.children) {
          const meta = [leaf.applicable_grade, leaf.default_difficulty].filter(Boolean).join(' · ');
          parts.push(`<div class="kpt-row kpt-row-3" data-row-level="3" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" data-l3="${attr(leaf.level_3)}">
            <span class="kp-grip" draggable="true" title="拖动调整顺序"></span>
            <span class="kp-leaf">${escapeHtml(leaf.level_3)}</span>
            <span class="kp-count${leaf.question_count ? '' : ' zero'}">${leaf.question_count} 题</span>
            <span class="kp-meta">${escapeHtml(meta)}</span>
            <span class="kp-btns">
              <button class="ghost" data-level="3" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" data-l3="${attr(leaf.level_3)}" data-label="${attr(leaf.level_3)}" data-count="${leaf.question_count}" data-rename="1">改名</button>
              <button class="danger" data-level="3" data-l1="${attr(l1.level_1)}" data-l2="${attr(l2.level_2)}" data-l3="${attr(leaf.level_3)}" data-label="${attr(leaf.level_3)}" data-count="${leaf.question_count}" data-del="1">删除</button>
            </span>
          </div>`);
        }
      }
    }
    parts.push('</div>');
  }
  root.innerHTML = parts.join('');
}

// 行内新增：在某个一级或二级节点下面直接插入一行输入框
function kpAddRowHtml(level, l1, l2) {
  const l2Input = level === 2
    ? '<input class="kp-add-l2" placeholder="新二级名称（如 一元一次方程）">'
    : '';
  return `<div class="kp-add-row" data-add-level="${level}" data-l1="${escapeHtml(l1)}" data-l2="${escapeHtml(l2 || '')}">
    ${l2Input}
    <input class="kp-add-l3" placeholder="新三级名称（如 解方程）">
    <input class="kp-add-grade" placeholder="年级" maxlength="8">
    <select class="kp-add-diff"><option value="">难度</option><option>基础</option><option>进阶</option><option>高阶</option></select>
    <button class="ok" data-save-add>保存</button>
    <button class="ghost" data-cancel-add>取消</button>
  </div>`;
}

function openKpAddRow(button, level) {
  document.querySelectorAll('.kp-add-row').forEach(el => el.remove());
  const row = button.closest('.kpt-row');
  row.insertAdjacentHTML('afterend', kpAddRowHtml(level, button.dataset.l1 || '', button.dataset.l2 || ''));
  const addRow = row.nextElementSibling;
  addRow.querySelector('input').focus();
  addRow.querySelectorAll('input').forEach(input => {
    input.addEventListener('keydown', ev => {
      if (ev.key === 'Enter') { ev.preventDefault(); saveKpAddRow(addRow); }
      if (ev.key === 'Escape') { ev.preventDefault(); addRow.remove(); }
    });
  });
}

async function saveKpAddRow(row) {
  const level = Number(row.dataset.addLevel);
  const l1 = row.dataset.l1;
  const l2 = level === 2
    ? (row.querySelector('.kp-add-l2').value || '').trim()
    : row.dataset.l2;
  const l3 = (row.querySelector('.kp-add-l3').value || '').trim();
  const grade = (row.querySelector('.kp-add-grade').value || '').trim();
  const diff = row.querySelector('.kp-add-diff').value;
  if (level === 2 && !l2) return notify('二级名称不能为空', true);
  if (!l3) return notify('三级名称不能为空', true);
  try {
    await api('/api/knowledge-points', {
      method: 'POST',
      body: JSON.stringify({
        level_1: l1, level_2: l2, level_3: l3,
        applicable_grade: grade, default_difficulty: diff,
      }),
    });
    notify(`已新增「${l1} › ${l2} › ${l3}」`);
    kpState.expanded.add(l1);
    await loadKnowledgeTree();
  } catch (error) { notify(error.message, true); }
}

// ===== 同级拖动排序 =====
let kpDrag = null;

function kpRowName(row, level) {
  return level === 1 ? (row.dataset.l1 || '') : level === 2 ? (row.dataset.l2 || '') : (row.dataset.l3 || '');
}
function kpScopeRows(drag) {
  return [...document.querySelectorAll('#kpTree .kpt-row')].filter(r =>
    Number(r.dataset.rowLevel) === drag.level &&
    (drag.level < 2 || r.dataset.l1 === drag.l1) &&
    (drag.level < 3 || r.dataset.l2 === drag.l2));
}
function kpSameScope(row, drag) {
  if (Number(row.dataset.rowLevel) !== drag.level) return false;
  if (drag.level >= 2 && row.dataset.l1 !== drag.l1) return false;
  if (drag.level >= 3 && row.dataset.l2 !== drag.l2) return false;
  return true;
}

const kpTreeEl = document.querySelector('#kpTree');
kpTreeEl.addEventListener('dragstart', e => {
  const grip = e.target.closest('.kp-grip');
  if (!grip) return;
  const row = grip.closest('.kpt-row');
  if (!row) return;
  kpDrag = { level: Number(row.dataset.rowLevel), l1: row.dataset.l1 || '', l2: row.dataset.l2 || '', el: row };
  row.classList.add('dragging');
  e.dataTransfer.effectAllowed = 'move';
  try { e.dataTransfer.setData('text/plain', 'kp'); } catch (_) {}
});
kpTreeEl.addEventListener('dragover', e => {
  if (!kpDrag) return;
  const row = e.target.closest('.kpt-row');
  kpTreeEl.querySelectorAll('.kpt-row.drop-before,.kpt-row.drop-after')
    .forEach(r => r.classList.remove('drop-before', 'drop-after'));
  if (!row || row === kpDrag.el || !kpSameScope(row, kpDrag)) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = 'move';
  const rect = row.getBoundingClientRect();
  row.classList.add(e.clientY > rect.top + rect.height / 2 ? 'drop-after' : 'drop-before');
});
kpTreeEl.addEventListener('drop', async e => {
  const target = e.target.closest('.kpt-row');
  if (!kpDrag || !target || target === kpDrag.el || !kpSameScope(target, kpDrag)) return;
  e.preventDefault();
  const after = target.classList.contains('drop-after');
  const drag = kpDrag;
  kpDrag = null;
  const movedName = kpRowName(drag.el, drag.level);
  const order = kpScopeRows(drag)
    .map(r => kpRowName(r, drag.level))
    .filter(n => n !== movedName);
  const targetName = kpRowName(target, drag.level);
  let idx = order.indexOf(targetName);
  if (idx < 0) idx = order.length; else if (after) idx += 1;
  order.splice(idx, 0, movedName);
  try {
    await api('/api/knowledge-points/reorder', {
      method: 'POST',
      body: JSON.stringify({ level: drag.level, parent: { level_1: drag.l1, level_2: drag.l2 }, order }),
    });
    notify('顺序已保存');
    kpState.expanded.add(drag.l1);
    await loadKnowledgeTree();
  } catch (error) { notify(error.message, true); }
});
kpTreeEl.addEventListener('dragend', () => {
  kpTreeEl.querySelectorAll('.kpt-row').forEach(r => r.classList.remove('dragging', 'drop-before', 'drop-after'));
  kpDrag = null;
});

document.querySelector('#kpTree').addEventListener('click', async e => {
  const fold = e.target.closest('[data-fold]');
  if (fold) {
    const key = fold.dataset.fold;
    kpState.expanded.has(key) ? kpState.expanded.delete(key) : kpState.expanded.add(key);
    renderKpTree();
    return;
  }
  const fold2 = e.target.closest('[data-fold2]');
  if (fold2) {
    const key = fold2.dataset.fold2;
    kpState.expanded2.has(key) ? kpState.expanded2.delete(key) : kpState.expanded2.add(key);
    renderKpTree();
    return;
  }
  const addBtn = e.target.closest('[data-add-level]');
  if (addBtn) {
    if (!kpState.expanded.has(addBtn.dataset.l1)) {
      kpState.expanded.add(addBtn.dataset.l1);
      renderKpTree();
      const again = [...document.querySelectorAll('[data-add-level]')].find(
        b => b.dataset.addLevel === addBtn.dataset.addLevel
          && b.dataset.l1 === addBtn.dataset.l1
          && (b.dataset.l2 || '') === (addBtn.dataset.l2 || '')
      );
      if (again) openKpAddRow(again, Number(again.dataset.addLevel));
      return;
    }
    openKpAddRow(addBtn, Number(addBtn.dataset.addLevel));
    return;
  }
  const saveBtn = e.target.closest('[data-save-add]');
  if (saveBtn) { saveKpAddRow(saveBtn.closest('.kp-add-row')); return; }
  const cancelBtn = e.target.closest('[data-cancel-add]');
  if (cancelBtn) { cancelBtn.closest('.kp-add-row').remove(); return; }
  const renameBtn = e.target.closest('[data-rename]');
  if (renameBtn) {
    const level = Number(renameBtn.dataset.level);
    const target = { level_1: renameBtn.dataset.l1 || '', level_2: renameBtn.dataset.l2 || '', level_3: renameBtn.dataset.l3 || '' };
    const label = renameBtn.dataset.label || '';
    const count = Number(renameBtn.dataset.count || 0);
    const name = prompt(`把「${label}」改成：`, label);
    if (name === null) return;
    const trimmed = name.trim();
    if (!trimmed || trimmed === label) return;
    if (count > 0 && !confirm(`改名会同步更新 ${count} 道题上的这条考点记录，确定继续吗？`)) return;
    try {
      const r = await api('/api/knowledge-points/rename', { method: 'POST', body: JSON.stringify({ level, target, new_name: trimmed }) });
      notify(`已改名，同步更新 ${r.affected_questions_rows} 条题目引用`);
      await loadKnowledgeTree();
    } catch (error) { notify(error.message, true); }
    return;
  }
  const delBtn = e.target.closest('[data-del]');
  if (delBtn) {
    const level = Number(delBtn.dataset.level);
    const target = { level_1: delBtn.dataset.l1 || '', level_2: delBtn.dataset.l2 || '', level_3: delBtn.dataset.l3 || '' };
    const label = delBtn.dataset.label || '';
    const count = Number(delBtn.dataset.count || 0);
    const scope = level === 1 ? `「${label}」以及它下面的所有二级、三级考点` : `「${label}」`;
    if (!confirm(`删除${scope}？${count ? `\n\n有 ${count} 道题标了这个考点，删除后这些题会失去它。` : ''}`)) return;
    try {
      const r = await api('/api/knowledge-points/delete', { method: 'POST', body: JSON.stringify({ level, target }) });
      notify(`已删除 ${r.removed_entries} 条考点${r.affected_questions ? `，${r.affected_questions} 道题失去该考点` : ''}`);
      await loadKnowledgeTree();
    } catch (error) { notify(error.message, true); }
  }
});

document.querySelector('#kpSearchInput').addEventListener('input', renderKpTree);
document.querySelector('#kpHideEmpty').addEventListener('change', renderKpTree);

document.querySelector('#kpAddButton').onclick = () => {
  const d = kpState.data;
  if (!d) return;
  document.querySelector('#kpL1List').innerHTML = d.level_1_list.map(v => `<option value="${escapeHtml(v)}"></option>`).join('');
  document.querySelector('#kpL2List').innerHTML = d.level_2_list.map(v => `<option value="${escapeHtml(v)}"></option>`).join('');
  ['#kpNewL1', '#kpNewL2', '#kpNewL3', '#kpNewGrade', '#kpNewTypical'].forEach(sel => { document.querySelector(sel).value = ''; });
  document.querySelector('#kpNewDifficulty').value = '';
  document.querySelector('#kpDialog').showModal();
  document.querySelector('#kpNewL1').focus();
};
document.querySelector('#kpDialogCancel').onclick = () => document.querySelector('#kpDialog').close();
document.querySelector('#kpDialogSave').onclick = async () => {
  const payload = {
    level_1: document.querySelector('#kpNewL1').value,
    level_2: document.querySelector('#kpNewL2').value,
    level_3: document.querySelector('#kpNewL3').value,
    typical_question: document.querySelector('#kpNewTypical').value,
    applicable_grade: document.querySelector('#kpNewGrade').value,
    default_difficulty: document.querySelector('#kpNewDifficulty').value,
  };
  try {
    const r = await api('/api/knowledge-points', { method: 'POST', body: JSON.stringify(payload) });
    document.querySelector('#kpDialog').close();
    notify(`已新增考点，目录现有 ${r.total} 条`);
    await loadKnowledgeTree();
  } catch (error) { notify(error.message, true); }
};

document.querySelector('#kpExportButton').onclick = () => {
  window.location.href = '/api/knowledge-points/export';
  notify('已开始下载 knowledge_points.json');
};
document.querySelector('#kpImportButton').onclick = () => document.querySelector('#kpImportFile').click();
document.querySelector('#kpImportFile').onchange = async e => {
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  e.target.value = '';
  let catalog;
  try {
    catalog = JSON.parse(await file.text());
  } catch (error) {
    return notify('文件不是合法的 JSON。', true);
  }
  const incoming = Array.isArray(catalog) ? catalog : catalog.entries;
  if (!Array.isArray(incoming) || !incoming.length) return notify('文件里没有 entries 列表。', true);
  const key = it => `${it.level_1}›${it.level_2}›${it.level_3}`;
  const current = new Set();
  for (const l1 of kpState.data.tree) for (const l2 of l1.children) for (const leaf of l2.children) current.add(`${l1.level_1}›${l2.level_2}›${leaf.level_3}`);
  const newOnes = incoming.map(key).filter(k => !current.has(k));
  const missing = [...current].filter(k => !new Set(incoming.map(key)).has(k));
  const message = `文件里 ${incoming.length} 条，其中 ${newOnes.length} 条是新的。\n`
    + (missing.length ? `另有 ${missing.length} 条当前目录有、但文件里没有（不会被删除）。\n` : '')
    + `\n【确定】= 只补新增，保留现有目录\n【取消】= 不导入`;
  if (!confirm(message)) return;
  try {
    const r = await api('/api/knowledge-points/import', { method: 'POST', body: JSON.stringify({ catalog, mode: 'merge' }) });
    const box = document.querySelector('#kpImportReport');
    box.hidden = false;
    box.innerHTML = `<b>导入完成</b><p>新增 ${r.added} 条，目录现有 ${r.total} 条。</p>`;
    notify(`已导入，新增 ${r.added} 条考点`);
    await loadKnowledgeTree();
  } catch (error) { notify(error.message, true); }
};

// ===== 设置与备份 =====
function humanSize(value) {
  const n = Number(value || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)} MB`;
  return `${(n / 1024 / 1024 / 1024).toFixed(2)} GB`;
}

async function loadSettings() {
  try {
    const info = await api('/api/system-info');
    document.querySelector('#systemInfo').innerHTML = [
      ['程序版本', info.version],
      ['程序目录', info.app_root],
      ['数据目录', info.data_dir],
      ['数据库体积', humanSize(info.db_size)],
      ['数据总体积', humanSize(info.data_size)],
    ].map(([k, v]) => `<div class="table-row"><div><b>${escapeHtml(k)}</b><small>${escapeHtml(String(v))}</small></div></div>`).join('');
    renderBackups(info.backups);
  } catch (e) { notify(e.message, true); }
}
function renderBackups(backups) {
  const root = document.querySelector('#backupList');
  root.innerHTML = (backups || []).map(b => `<div class="table-row"><div><b>${escapeHtml(b.name)}</b><small>${b.created_at} · ${humanSize(b.size)}</small></div><div class="row-actions"><a class="button-link secondary" href="/api/backups/${encodeURIComponent(b.name)}">下载</a></div></div>`).join('') || '<p class="hint">还没有备份。</p>';
}

async function preflightLoose(){const manifest=document.querySelector('#looseManifest').files[0];if(!manifest)return notify('请先选择 JSON 文件',true);const data=new FormData();data.append('manifest',manifest);[...document.querySelector('#looseAssets').files].forEach(f=>data.append('assets',f));const response=await fetch('/api/loose-packages/preflight',{method:'POST',body:data}),report=await response.json();if(!response.ok)throw new Error(report.error);renderLooseReport(report);}
function renderLooseReport(report){const box=document.querySelector('#looseReport'),commit=document.querySelector('#commitLooseButton');box.hidden=false;box.innerHTML=`<b>${report.valid?`检查通过：${report.question_count} 道题`:`检查失败：${report.errors.length} 个错误`}</b>`+[...(report.errors||[]).map(x=>`<p class="report-error">错误：${escapeHtml(x)}</p>`),...(report.warnings||[]).map(x=>`<p class="report-warning">提醒：${escapeHtml(x)}</p>`)].join('');commit.hidden=!report.valid;commit.disabled=!report.valid;commit.dataset.token=report.token||'';commit.dataset.filename=report.original_filename||'questions.json';}
document.querySelector('#preflightLooseButton').onclick=()=>preflightLoose().catch(e=>notify(e.message,true));
document.querySelector('#commitLooseButton').onclick=async e=>{const b=e.currentTarget,response=await fetch(`/api/standard-packages/${b.dataset.token}/commit`,{method:'POST',headers:{'X-Filename':encodeURIComponent(b.dataset.filename)}}),r=await response.json();if(!response.ok)return notify(r.error,true);notify('题目已导入待审核区');b.hidden=true;document.querySelector('#looseReport').hidden=true;bankState.options=null;await Promise.all([loadDashboard(),loadStandardImports(),loadReviewProgress()]);};

document.querySelector('#createBackupButton').onclick=async()=>{try{const r=await api('/api/backups/create',{method:'POST'});window.location.href=r.download_url;notify('完整备份已创建');loadSettings();}catch(e){notify(e.message,true);}};
document.querySelector('#cleanupBackupsButton').onclick=async()=>{if(!confirm('将删除较早的备份，只保留最近 5 份。继续？'))return;try{const r=await api('/api/backups/cleanup',{method:'POST',body:JSON.stringify({keep:5})});notify(`已清理 ${r.removed.length} 份，保留 ${r.kept} 份`);loadSettings();}catch(e){notify(e.message,true);}};
document.querySelector('#restoreBackupButton').onclick=async()=>{const file=document.querySelector('#restoreFile').files[0];if(!file)return notify('请先选择备份 ZIP',true);if(!confirm('恢复会替换当前题库数据，系统会先创建安全备份。是否继续？')||!confirm('请第二次确认恢复操作。'))return;const response=await fetch('/api/backups/restore',{method:'POST',headers:{'X-Confirm-Restore':'RESTORE','Content-Type':'application/zip'},body:file}),r=await response.json();if(!response.ok)return notify(r.error,true);notify('恢复成功，即将刷新');setTimeout(()=>location.reload(),1000);};

document.querySelector('#selectPageButton').onclick=()=>{document.querySelectorAll('#bankResults .question-check').forEach(c=>{c.checked=true;bankState.selected.add(Number(c.closest('.question-card').dataset.id));});updateSelectionCount();};

loadDashboard().catch(e=>notify(e.message,true));
ensureFilters().catch(e=>notify(e.message,true));
renderPaperItems();
loadStandardImports().catch(e=>notify(e.message,true));
loadReviewProgress().catch(()=>{});
bindBulkBar('bank'); bindBulkBar('review');
const mathObserver=new MutationObserver(changes=>{changes.forEach(change=>change.addedNodes.forEach(node=>{if(node.nodeType===1)typesetMath(node.matches?.('.question-card-list')?node:node.parentElement||document)}))});
mathObserver.observe(document.querySelector('.page-container'),{childList:true,subtree:true});
