/* =========================================================================
 * 简记 · import.js
 * 统一导入与迁移中心：格式选择、拖拽、无副作用预检、确认写入和结果反馈。
 * ========================================================================= */
'use strict';

let importSelectedFiles = [];
let importSelectedSource = 'auto';
let importPreviewReports = [];
let importCenterBusy = false;

const IMPORT_ACCEPTED = /\.(zip|jex|md|markdown|txt|docx|html?|pdf|csv|enex)$/i;
const IMPORT_TOTAL_MAX = 100 * 1024 * 1024;

function importNoteTotal(reports) {
  return reports.reduce((n, r) => n + Number(r.notes || 0) + Number(r.trashed || 0), 0);
}

// 只滚动导入框；标题和底部动作保留在可视区，不影响背景页面。
function revealImportFeedback() {
  const box = $('#importBox');
  const target = box.querySelector('.import-error:not([hidden])') ||
    box.querySelector(':is(.import-progress,.import-preview,.import-result):not([hidden])');
  if (!target) return;
  if (target.id === 'importPreview' && !importCenterBusy) target.focus({ preventScroll: true });
  const header = box.querySelector('.import-head');
  box.scrollTop += target.getBoundingClientRect().top - header.getBoundingClientRect().bottom - 12;
}

function importSetBusy(busy, text) {
  importCenterBusy = !!busy;
  $('#importProgress').hidden = !busy;
  $('#importProgressText').textContent = text || '正在处理…';
  $('#btnImportApply').disabled = busy || !importNoteTotal(importPreviewReports);
  $('#btnImportChoose').disabled = busy;
  $('#importFiles').disabled = busy;
  document.querySelectorAll('.import-source').forEach(b => { b.disabled = busy; });
}

function importShowError(message) {
  const box = $('#importError');
  box.textContent = message || '导入失败';
  box.hidden = false;
  revealImportFeedback();
}

function importClearError() {
  $('#importError').hidden = true;
  $('#importError').textContent = '';
}

function importPopulateTargets() {
  const select = $('#importTarget');
  const previous = select.value;
  select.innerHTML = '<option value="">保留来源笔记本 / 目录</option>';
  (state.notebooks || []).forEach(nb => {
    const option = document.createElement('option');
    option.value = nb.name;
    option.textContent = nb.name;
    select.appendChild(option);
  });
  if ([...select.options].some(o => o.value === previous)) select.value = previous;
}

function resetImportCenter() {
  importPreviewReports = [];
  importSelectedFiles = [];
  $('#importPreview').hidden = true;
  $('#importResult').hidden = true;
  $('#importResult').textContent = '';
  $('#btnImportApply').disabled = true;
  $('#btnImportApply').textContent = '确认导入';
  importClearError();
  importSetBusy(false);
  $('#importFileLine').textContent = '尚未选择文件';
}

function openImportCenter() {
  if ($('#userManageModal')) $('#userManageModal').hidden = true;
  $('#importModal').hidden = false;
  importPopulateTargets();
  resetImportCenter();
  $('#importBox').scrollTop = 0;
  $('#importSources .on')?.focus({ preventScroll: true });
}

function closeImportCenter() {
  if (importCenterBusy) {
    importShowError('文件正在处理，请完成后再关闭。');
    return;
  }
  $('#importModal').hidden = true;
  resetImportCenter();
  $('#importFiles').value = '';
}

async function importRawRequest(path, file, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || 180000);
  let response;
  try {
    response = await fetch(API_BASE + path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/octet-stream', 'X-Jianji-CSRF': '1' },
      body: file,
      signal: controller.signal,
    });
  } catch (error) {
    if (error && error.name === 'AbortError') throw new Error('处理超时，请减少单次文件数量后重试');
    throw error;
  } finally {
    clearTimeout(timer);
  }
  let data = null;
  try { data = await response.json(); } catch (e) { /* 非 JSON 错误体 */ }
  if (!response.ok || !data || !data.ok) {
    throw new Error((data && (data.detail || data.error)) || ('HTTP ' + response.status));
  }
  return data;
}

function importPath(endpoint, file, extra) {
  const params = new URLSearchParams(Object.assign({
    filename: file.name,
    source: importSelectedSource,
  }, extra || {}));
  return endpoint + '?' + params.toString();
}

function renderImportPreview() {
  const total = key => importPreviewReports.reduce((sum, report) => sum + Number(report[key] || 0), 0);
  const warnings = importPreviewReports.flatMap(report => report.warnings || []);
  const items = importPreviewReports.flatMap(report => report.items || []);
  const noteCount = importNoteTotal(importPreviewReports);
  $('#importNoteCount').textContent = noteCount;
  $('#importNotebookCount').textContent = total('notebooks');
  $('#importTagCount').textContent = total('tags');
  $('#importAttachmentCount').textContent = total('attachments');
  $('#importDuplicateCount').textContent = total('duplicates');
  $('#btnImportApply').textContent = '确认导入 ' + noteCount + ' 篇';
  const warningBox = $('#importWarnings');
  warningBox.hidden = !warnings.length;
  $('#importWarningList').innerHTML = warnings.map(w =>
    '<li>' + esc((w.path ? w.path + '：' : '') + (w.message || '需要确认')) + '</li>').join('');
  $('#importItemList').innerHTML = items.slice(0, 100).map(item =>
    '<div class="import-item"><span>' + esc(item.title || '无标题笔记') + '</span><small>' +
    esc((item.deleted ? '回收站 · ' : '') + (item.notebook || '导入')) + '</small></div>').join('') +
    (items.length > 100 ? '<div class="import-item"><small>另有 ' + (items.length - 100) + ' 篇未展开</small></div>' : '');
  $('#importPreview').hidden = false;
  $('#importPreview .import-items').open = false;
}

async function previewImportFiles(files) {
  if (importCenterBusy) return;
  files = Array.from(files || []);
  if (!files.length) return;
  resetImportCenter();
  const unsupported = files.find(file => !IMPORT_ACCEPTED.test(file.name));
  if (unsupported) {
    importShowError('不支持“' + unsupported.name + '”。请选择 ZIP、MD、TXT、DOCX、HTML、PDF、CSV 或 ENEX。');
    return;
  }
  const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
  if (totalBytes > IMPORT_TOTAL_MAX) {
    importShowError('本次选择合计超过 100MB，请分批导入。');
    return;
  }
  importSelectedFiles = files;
  $('#importFileLine').textContent = files.map(file => file.name + '（' + fmtBytes(file.size) + '）').join('、');
  importSetBusy(true, '正在扫描 1 / ' + files.length + '…');
  revealImportFeedback();
  try {
    for (let index = 0; index < files.length; index++) {
      $('#importProgressText').textContent = '正在扫描 ' + (index + 1) + ' / ' + files.length + '：' + files[index].name;
      importPreviewReports.push(await importRawRequest(
        importPath('/api/import/preview', files[index]), files[index], 180000));
    }
    renderImportPreview();
  } catch (error) {
    importPreviewReports = [];
    $('#importPreview').hidden = true;
    importShowError(error.message || '扫描失败');
  } finally {
    importSetBusy(false);
    revealImportFeedback();
  }
}

async function applyImportFiles() {
  if (importCenterBusy || !importSelectedFiles.length || !importNoteTotal(importPreviewReports)) return;
  importClearError();
  $('#importResult').hidden = true;
  const totals = { notes: 0, trashed: 0, notebooks: 0, attachments: 0, duplicatesSkipped: 0 };
  importSetBusy(true, '正在导入 1 / ' + importSelectedFiles.length + '…');
  revealImportFeedback();
  try {
    for (let index = 0; index < importSelectedFiles.length; index++) {
      const file = importSelectedFiles[index];
      $('#importProgressText').textContent = '正在导入 ' + (index + 1) + ' / ' + importSelectedFiles.length + '：' + file.name;
      const result = await importRawRequest(importPath('/api/import/apply', file, {
        duplicate: $('#importDuplicate').value,
        target: $('#importTarget').value,
      }), file, 600000);
      Object.keys(totals).forEach(key => { totals[key] += Number(result[key] || 0); });
    }
    await reloadAllFromServer();
    $('#importPreview').hidden = true;
    const resultBox = $('#importResult');
    resultBox.innerHTML = '<b>✓ 导入完成</b><br>新增笔记 ' + totals.notes + ' 篇 · 回收站 ' + totals.trashed +
      ' 篇 · 附件 ' + totals.attachments + ' 个 · 跳过重复 ' + totals.duplicatesSkipped + ' 篇';
    resultBox.hidden = false;
    $('#btnImportApply').textContent = '导入完成';
    toast('导入完成：新增 ' + totals.notes + ' 篇，跳过重复 ' + totals.duplicatesSkipped + ' 篇');
    importPreviewReports = [];
  } catch (error) {
    importShowError(error.message || '导入失败；已完成的文件会保留，当前文件没有写入');
  } finally {
    importSetBusy(false);
    revealImportFeedback();
  }
}

function bindImportCenter() {
  $('#btnImportCenterSide').addEventListener('click', openImportCenter);
  $('#btnImportZip').addEventListener('click', openImportCenter);
  $('#btnImportClose').addEventListener('click', closeImportCenter);
  $('#btnImportCancel').addEventListener('click', closeImportCenter);
  $('#btnImportApply').addEventListener('click', applyImportFiles);
  $('#btnImportChoose').addEventListener('click', e => {
    e.stopPropagation();
    $('#importFiles').value = '';
    $('#importFiles').click();
  });
  $('#importFiles').addEventListener('change', e => previewImportFiles(e.target.files));
  $('#importSources').addEventListener('click', e => {
    const button = e.target.closest('.import-source');
    if (!button || importCenterBusy) return;
    importSelectedSource = button.dataset.source || 'auto';
    document.querySelectorAll('.import-source').forEach(item => item.classList.toggle('on', item === button));
    if (importSelectedFiles.length) previewImportFiles(importSelectedFiles);
  });
  const drop = $('#importDrop');
  drop.addEventListener('click', e => { if (!e.target.closest('button')) $('#importFiles').click(); });
  drop.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('#importFiles').click(); }
  });
  ['dragenter', 'dragover'].forEach(name => drop.addEventListener(name, e => {
    e.preventDefault(); drop.classList.add('drag');
  }));
  ['dragleave', 'drop'].forEach(name => drop.addEventListener(name, e => {
    e.preventDefault(); drop.classList.remove('drag');
  }));
  drop.addEventListener('drop', e => previewImportFiles(e.dataTransfer.files));
}
