'use strict';
// MAUI の設計書だけに出す章。接続: generate_docx.js の main が、部品(見出し・表)を渡して呼ぶ。
// 中身は compose_maui_design.py が中間 JSON の maui_overview・maui_revision_history・maui_navigation・maui_errors に書く。

function frontMatter(data, { h2, buildTable }) {
  const overview = data.maui_overview || {};
  const history = data.maui_revision_history || [];
  const rows = history.length
    ? history.map(row => [row['版'] || '', row['日付'] || '', row['作成者'] || '', row['変更内容'] || ''])
    : [['（未記入）', '', '', '']];
  return [
    h2('画面の概要'),
    buildTable(['項目', '内容'], [['目的', overview.purpose], ['使う人', overview.users], ['使う場面', overview.scene],
      ['前提', overview.premise]].map(([label, text]) => [label, text || '未確定']), [2, 10]),
    h2('改訂履歴'),
    buildTable(['版', '日付', '作成者', '変更内容'], rows, [2, 2, 3, 9])
  ];
}

function navigationAndErrors(data, { h2, h3, p, buildTable, note }) {
  const navigation = data.maui_navigation || {};
  const transitions = navigation.transitions || [];
  const items = navigation.items || [];
  const errors = data.maui_errors || [];
  const blocks = [h2('7. 画面遷移と引き継ぎ'), h3('7.1 画面遷移')];
  blocks.push(transitions.length
    ? buildTable(['区分', '画面', '遷移の条件', '根拠'],
      transitions.map(row => [row.direction, row.screen, row.condition, note(row.src)]), [2, 4, 6, 4])
    : p('（該当なし）'));
  blocks.push(h3('7.2 引き継ぐ項目'));
  blocks.push(items.length
    ? buildTable(['項目', 'この画面での扱い', '根拠'], items.map(row => [row.name, row.use, note(row.src)]), [6, 5, 5])
    : p('（該当なし）'));
  blocks.push(h2('8. 異常時の動き'));
  blocks.push(errors.length
    ? buildTable(['起きること', '表示する文面', '入力', '再操作', '根拠'],
      errors.map(row => [row.situation, row.message, row.input_kept, row.retry, note(row.src)]), [3, 6, 2, 2, 3])
    : p('（該当なし）'));
  return blocks;
}

module.exports = { frontMatter, navigationAndErrors };
