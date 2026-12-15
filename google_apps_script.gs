/**
 * Приёмник данных от бота Uzum: лист «Нет в наличии» со всеми данными закончившихся товаров.
 *
 * Установка (один раз):
 * 1. script.google.com → Новый проект, вставьте этот код. Язык таблицы — English (формулы с запятыми).
 * 2. Ниже в SECRET впишите любой пароль (такой же — в SHEETS_SECRET на сервере).
 * 3. Развернуть → Новое развёртывание → Тип: Веб-приложение →
 *    Выполнять от имени: «Я», Доступ: «Все» → Развернуть → разрешить доступ.
 * 4. Скопируйте URL веб-приложения (…/exec) — это SHEETS_WEBHOOK_URL.
 */
const SECRET = 'ПОМЕНЯЙТЕ_НА_СВОЙ_ПАРОЛЬ';
const SPREADSHEET_ID = 'ID_ТАБЛИЦЫ';  // из ссылки docs.google.com/spreadsheets/d/<ID>/edit
const SHEET_NAME = 'Нет в наличии';

function doPost(e) {
  const data = JSON.parse(e.postData.contents);
  if (data.secret !== SECRET) {
    return ContentService.createTextOutput('forbidden');
  }
  const ss = SpreadsheetApp.openById(SPREADSHEET_ID);
  const sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME, 0);
  const columns = ['Фото'].concat(data.columns);
  const rows = data.rows.map(function (r) { return [''].concat(r); });

  sh.clear();
  sh.getRange(1, 1, 1, columns.length).setValues([columns]);
  if (rows.length) {
    sh.getRange(2, 1, rows.length, columns.length).setValues(rows);
    // картинка товара из ссылки во 2-й колонке
    const formulas = rows.map(function (_, i) {
      return ['=IF(B' + (i + 2) + '="","",IMAGE(B' + (i + 2) + '))'];
    });
    sh.getRange(2, 1, rows.length, 1).setFormulas(formulas);
    sh.setRowHeights(2, rows.length, 60);
  }
  // оформление
  sh.setFrozenRows(1);
  sh.setFrozenColumns(3);
  sh.getRange(1, 1, 1, columns.length)
    .setFontWeight('bold').setBackground('#7000FF').setFontColor('#FFFFFF').setWrap(true);
  sh.setColumnWidth(1, 70);
  sh.hideColumns(2);  // сырая ссылка на фото
  sh.autoResizeColumns(3, columns.length - 2);
  return ContentService.createTextOutput('ok');
}
