/**
 * Google Apps Script — приёмник бота Uzum.
 *  1) лист «Нет в наличии» (закончившиеся товары) — запрос без kind;
 *  2) хранилище мини-приложения: снимок данных и очередь действий (скрытые листы _miniapp, _actions).
 * Установка: script.google.com → проект, вставить код, Развернуть → Веб-приложение
 * (Выполнять от имени: Я, Доступ: Все). Язык таблицы — English (формулы с запятыми).
 */
const SECRET = 'ПОМЕНЯЙТЕ_НА_СВОЙ_ПАРОЛЬ';
const SPREADSHEET_ID = 'ID_ТАБЛИЦЫ';
const SHEET_NAME = 'Нет в наличии';
const CHUNK = 45000;

function out(obj) {
  return ContentService.createTextOutput(typeof obj === 'string' ? obj : JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function hiddenSheet(ss, name) {
  let sh = ss.getSheetByName(name);
  if (!sh) { sh = ss.insertSheet(name); sh.hideSheet(); }
  return sh;
}

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  if (data.secret !== SECRET) return ContentService.createTextOutput('forbidden');
  const ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  const kind = data.kind || 'stock_sheet';

  if (kind === 'put_snapshot') {
    const sh = hiddenSheet(ss, '_miniapp');
    const text = JSON.stringify(data.snapshot);
    const parts = [];
    for (let i = 0; i < text.length; i += CHUNK) parts.push([text.slice(i, i + CHUNK)]);
    sh.clearContents();
    sh.getRange(1, 1, parts.length, 1).setNumberFormat('@').setValues(parts);
    return out({ ok: true, parts: parts.length });
  }
  if (kind === 'get_snapshot') {
    const sh = ss.getSheetByName('_miniapp');
    if (!sh || sh.getLastRow() === 0) return out({ ok: false, error: 'no_data' });
    const vals = sh.getRange(1, 1, sh.getLastRow(), 1).getValues().map(function (r) { return r[0]; });
    return out('{"ok":true,"snapshot":' + vals.join('') + '}');
  }
  if (kind === 'add_action') {
    const lock = LockService.getScriptLock(); lock.waitLock(10000);
    try {
      const sh = hiddenSheet(ss, '_actions');
      const id = Utilities.getUuid();
      sh.appendRow([id, JSON.stringify(data.action), new Date().toISOString()]);
      return out({ ok: true, id: id });
    } finally { lock.releaseLock(); }
  }
  if (kind === 'get_actions') {
    const sh = ss.getSheetByName('_actions');
    if (!sh || sh.getLastRow() === 0) return out({ ok: true, actions: [] });
    const rows = sh.getRange(1, 1, sh.getLastRow(), 2).getValues();
    return out({ ok: true, actions: rows.map(function (r) { return { id: r[0], action: JSON.parse(r[1]) }; }) });
  }
  if (kind === 'ack_actions') {
    const lock = LockService.getScriptLock(); lock.waitLock(10000);
    try {
      const sh = ss.getSheetByName('_actions');
      if (!sh || sh.getLastRow() === 0) return out({ ok: true });
      const ids = data.ids || [];
      const rows = sh.getRange(1, 1, sh.getLastRow(), 1).getValues();
      for (let i = rows.length - 1; i >= 0; i--) if (ids.indexOf(rows[i][0]) >= 0) sh.deleteRow(i + 1);
      return out({ ok: true });
    } finally { lock.releaseLock(); }
  }

  // --- лист «Нет в наличии»
  const sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME, 0);
  const columns = ['Фото'].concat(data.columns);
  const rows = data.rows.map(function (r) { return [''].concat(r); });
  sh.clear();
  if (sh.getMaxColumns() < columns.length) sh.insertColumnsAfter(sh.getMaxColumns(), columns.length - sh.getMaxColumns());
  sh.getRange(1, 1, 1, columns.length).setValues([columns]);
  if (rows.length) {
    sh.getRange(2, 1, rows.length, columns.length).setValues(rows);
    sh.getRange(2, 1, rows.length, 1).setFormulas(rows.map(function (_, i) {
      return ['=IF(B' + (i + 2) + '="","",IMAGE(B' + (i + 2) + '))'];
    }));
    sh.setRowHeights(2, rows.length, 60);
  }
  sh.setFrozenRows(1); sh.setFrozenColumns(3);
  sh.getRange(1, 1, 1, columns.length).setFontWeight('bold')
    .setBackground('#7000FF').setFontColor('#FFFFFF').setWrap(true);
  sh.setColumnWidth(1, 70); sh.hideColumns(2);
  sh.autoResizeColumns(3, columns.length - 2);
  return ContentService.createTextOutput('ok');
}
