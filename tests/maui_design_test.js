'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const root = path.resolve(__dirname, '..');
const scripts = path.join(root, 'target/scripts');
const config = path.join(root, 'target/intermediate/InquiryShelf_screen_config.json');
const json = file => JSON.parse(fs.readFileSync(file, 'utf8'));
const page = json(config).source_files[0];
const views = path.dirname(page);

function run(command, args, expected, env = process.env) {
    const result = spawnSync(command, args, { cwd: root, env, encoding: 'utf8', maxBuffer: 8 * 1024 * 1024 });
    if (result.error) throw result.error;
    if (expected !== undefined) {
        assert.equal(result.status, expected, result.stdout + result.stderr);
    }
    return result;
}

function xmlPart(docx, part = 'word/document.xml') {
    return run('python3', ['-c', 'import sys,zipfile; print(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]).decode())',
        docx, part], 0).stdout;
}

// WHY: 最終フォルダ名は画面の日本語論理名になる。中間 JSON の位置で画面のフォルダを探す。
function screenDir(root, feature) {
    // 再実行で残る作業フォルダ(.work-*)は最終成果物ではないので除く
    const found = fs.readdirSync(root).filter(name => !name.startsWith('.')).map(name => path.join(root, name))
        .find(dir => fs.existsSync(path.join(dir, 'intermediate', feature + '.json')));
    if (!found) {
        throw new Error('no directory for ' + feature);
    }
    return found;
}

function generatedFile(location, feature, kind, file) {
    return path.join(screenDir(location, feature), kind, file);
}

const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'maui-design-test-'));
try {
    const extractor = path.join(scripts, 'extract_maui_draft.py');
    const exact = path.join(temp, 'explicit.json');
    const automatic = path.join(temp, 'automatic.json');
    const merged = path.join(temp, 'merged.json');
    const all = path.join(temp, 'all');
    run('python3', [extractor, '--config', config, '--explicit-only', '--out', exact], 1);
    run('python3', [extractor, '--page', page, '--out', automatic], 0);
    run('python3', [extractor, '--config', config, '--out', merged], 0);
    assert.deepEqual([json(exact).events.length, json(exact).unresolved.length], [1, 4]);
    assert.deepEqual([json(automatic).events.length, json(automatic).unresolved.length], [5, 0]);
    assert.deepEqual(json(automatic).events, json(merged).events);
    const batch = run('python3', [extractor, '--dir', views, '--out-dir', all], 1);
    console.log(batch.stdout);
    const drafts = fs.readdirSync(all).map(file => json(path.join(all, file)));
    assert.deepEqual([
        drafts.length,
        drafts.reduce((sum, draft) => sum + draft.events.length, 0),
        drafts.reduce((sum, draft) => sum + draft.unresolved.length, 0),
        drafts.filter(draft => draft.unresolved.length === 0).length,
    // 移動依頼準備(出庫)・棚卸準備は、F3 が補助の呼出し(コマンドを渡す形)で ViewModel の確定へ辿れるようになり、未解決が2件減った(22→20、未解決0の画面 24→26)
    // マスタ取込の受信(Services 経由)は ServiceSettingsPage の操作。ViewModel を共有する SettingsPage では辿れない未解決になる
    ], [27, 138, 21, 25]);

    // 架空の画面: Services のクラス経由の受信と、共通 static クラス経由のメッセージを拾う(実ソースの名前に依存しないことの検査)
    const fake = path.join(temp, 'fake');
    for (const [file, text] of Object.entries({
        'Views/SyncPage.xaml': '<ContentPage xmlns="http://schemas.microsoft.com/dotnet/2021/maui" xmlns:x="http://schemas.microsoft.com/winfx/2009/xaml" x:DataType="vm:SyncViewModel" xmlns:vm="clr-namespace:App.ViewModels">\n  <Button x:Name="SyncButton" Text="取込" Command="{Binding SyncCommand}" />\n</ContentPage>\n',
        'ViewModels/SyncViewModel.cs': 'public partial class SyncViewModel\n{\n    private readonly CatalogLoader _loader;\n    private readonly IDialogService _dialog;\n\n    [RelayCommand]\n    private async Task SyncAsync()\n    {\n        await _loader.LoadAsync();\n        await Notices.DoneAsync(_dialog);\n    }\n}\n',
        'Services/CatalogLoader.cs': 'public sealed class CatalogLoader\n{\n    private readonly IFtpTransport _transport;\n\n    public async Task LoadAsync()\n    {\n        await _transport.DownloadAsync("a", "b");\n    }\n}\n',
        'Services/IDialogService.cs': 'public interface IDialogService\n{\n    Task ShowAlertAsync(string title, string message);\n}\n',
        'Services/Notices.cs': 'public static class Notices\n{\n    public static async Task DoneAsync(IDialogService dialog)\n    {\n        await dialog.ShowAlertAsync(string.Empty, "取込が完了しました");\n    }\n}\n',
    })) {
        fs.mkdirSync(path.dirname(path.join(fake, file)), { recursive: true });
        fs.writeFileSync(path.join(fake, file), text);
    }
    const fakeDraft = path.join(temp, 'fake.json');
    run('python3', [extractor, '--page', path.join(fake, 'Views/SyncPage.xaml'), '--out', fakeDraft], 0);
    const synced = json(fakeDraft);
    assert.deepEqual(synced.service_transfers.map(call => [call.service, call.kind, call.trigger_events]),
        [['CatalogLoader.LoadAsync', 'download', ['EV01']]]);
    assert.deepEqual(synced.prompt_calls.map(call => [call.text, call.trigger_events]), [['取込が完了しました', ['EV01']]]);
    assert.equal(synced.events.find(event => event.event_code === 'EV01').classification, 'サーバー(ファイル連携)');
    // 変数・補間・別クラスの関数の文言: 読めるものは6章の行、読めないものは確認項目になり、回答すれば行になる
    const talk = path.join(temp, 'talk', 'ViewModels', 'TalkViewModel.cs');
    fs.mkdirSync(path.dirname(talk), { recursive: true });
    fs.writeFileSync(talk, 'public class TalkViewModel\n{\n    public async Task RunAsync()\n    {\n'
        + '        await _dialog.ShowAlertAsync(string.Empty, error);\n'
        + '        await _dialog.ShowAlertAsync(string.Empty, $"最初にマスタ({name})取込を行って下さい。");\n'
        + '        await _dialog.ShowAlertAsync(\n            string.Empty,\n            Notice.FailedMessage(code));\n    }\n}\n');
    const checked = JSON.parse(run('python3', ['-c', [
        'import json,sys', 'sys.path.insert(0, sys.argv[1])', 'sys.dont_write_bytecode = True',
        'from _maui_design_facts import alert_messages', 'from compose_maui_design import Review, add_prompt_messages',
        'file, unread = sys.argv[2], []', 'rows = alert_messages([file], file, {}, (), unread)',
        'calls = [dict(call, file="TalkViewModel.cs") for call in unread]',
        'paths = {"TalkViewModel.cs": file}', 'first = Review("x", {}, {})',
        'add_prompt_messages(list(rows), calls, paths, first)',
        'answers = {key: "回答した文面" for key in first.questions}', 'answered = list(rows)',
        'add_prompt_messages(answered, calls, paths, Review("x", {}, answers))',
        'print(json.dumps([[r["message"] for r in rows], [u["line"] for u in unread], len(first.questions), [r["message"] for r in answered]]))',
    ].join('\n'), scripts, talk], 0).stdout);
    assert.deepEqual(checked, [['最初にマスタ(（名称）)取込を行って下さい。'], [5, 7], 2,
        ['最初にマスタ(（名称）)取込を行って下さい。', '回答した文面']]);
    // 複数文面: 委譲先の拡張の foreach、検査結果の ErrorMessage、定数の連結が、1呼出しからすべて6章の行になる
    const many = path.join(temp, 'many');
    for (const [file, lines] of Object.entries({
        'Services/IDialogService.cs': ['public interface IDialogService', '{', '    Task ShowAlertAsync(string title, string message);', '}'],
        'Services/Msg.cs': ['public static class Msg', '{', '    public const string Login = "ログイン失敗";', '    public const string Send = "送信できません";',
            '    public const string Applied = "取込みました";', '    public const string Retry = "再度実行してください";',
            '    public static IReadOnlyList<string> For(int code) => code switch', '    {', '        1 => new[] { Login, Send },', '        _ => new[] { Send },', '    };', '}'],
        'Services/A.cs': ['public static class A', '{', '    public static async Task ShowAsync(IDialogService dialog, int code)', '    {',
            '        await dialog.ShowFailureAsync(code);', '    }', '}'],
        'Services/Failures.cs': ['public static class Failures', '{', '    public static async Task ShowFailureAsync(this IDialogService dialog, int code)', '    {',
            '        foreach (var m in Msg.For(code))', '        {', '            await dialog.ShowAlertAsync(string.Empty, m);', '        }', '    }', '}'],
        'Services/Rules.cs': ['public static class Rules', '{', '    public const string NoDate = "日付を入力してください";', '    public const string Same = "同じ倉庫です";',
            '    public static CheckResult Validate(string value)', '    {', '        if (value == "")', '        {', '            return new CheckResult(NoDate);', '        }', '',
            '        return new CheckResult(Same);', '    }', '}'],
        'ViewModels/ManyViewModel.cs': ['public class ManyViewModel', '{', '    private readonly IDialogService _dialog;', '',
            '    public async Task RunAsync()', '    {', '        await A.ShowAsync(_dialog, 1);', '        var v = Rules.Validate(value);',
            '        await _dialog.ShowAlertAsync(string.Empty, v.ErrorMessage!);', '        await _dialog.ShowAlertAsync(string.Empty, Msg.Applied + "\\n" + Msg.Retry);', '    }', '}'],
        'Views/ManyPage.xaml': ['<ContentPage />'],
    })) {
        fs.mkdirSync(path.dirname(path.join(many, file)), { recursive: true });
        fs.writeFileSync(path.join(many, file), lines.join('\n') + '\n');
    }
    const [texts, unreadLines] = JSON.parse(run('python3', ['-c', [
        'import json,sys', 'sys.path.insert(0, sys.argv[1])', 'sys.dont_write_bytecode = True',
        'from _maui_design_facts import alert_messages', 'from _maui_service_calls import prompt_calls',
        'from compose_maui_design import Review, add_prompt_messages', 'from extract_maui_draft import load_cs_units',
        'root, unread = sys.argv[2], []', 'file = root + "/ViewModels/ManyViewModel.cs"',
        'rows = alert_messages([file], root + "/Views/ManyPage.xaml", {}, (), unread)',
        'calls = [dict(c, file="ManyViewModel.cs") for c in prompt_calls(load_cs_units([file]), root + "/Services")]',
        'add_prompt_messages(rows, calls, {"ManyViewModel.cs": file}, Review("x", {}, {}))',
        'print(json.dumps([[r["message"] for r in rows], [u["line"] for u in unread]]))',
    ].join('\n'), scripts, many], 0).stdout);
    assert.deepEqual(texts.sort(), ['ログイン失敗', '送信できません', '日付を入力してください', '同じ倉庫です', '取込みました\n再度実行してください'].sort());
    assert.deepEqual(unreadLines, []);
    // 変数・out 引数を return する検査、string.Format の定数、例外の内容も 6章の行になる
    const chain = path.join(temp, 'chain');
    for (const [file, lines] of Object.entries({
        'Services/LotRules.cs': ['public static class LotRules', '{', '    public static class Messages', '    {',
            '        public const string EnterQuantity = "数量を入力してください";', '        public const string BadInput = "入力に誤りがあります";',
            '        public const string LastMoveFormat = "最終移動日{0}以前の日付です。よろしいですか？";', '    }', '',
            '    public static LotResult CheckData(string value)', '    {', '        if (!TryRead(value, out var parseError))', '        {',
            '            return parseError;', '        }', '        var row = CheckRow(value);', '        return row;', '    }', '',
            '    private static LotResult CheckRow(string value)', '    {', '        return new LotResult(false, Messages.EnterQuantity, 1);', '    }', '',
            '    private static bool TryRead(string value, out LotResult parseError)', '    {',
            '        parseError = new LotResult(false, Messages.BadInput, 0);', '        return false;', '    }', '}'],
        'ViewModels/LotViewModel.cs': ['public class LotViewModel', '{', '    public async Task RunAsync()', '    {',
            '        var result = LotRules.CheckData(value);', '        await _dialog.ShowAlertAsync(string.Empty, result.Message!);',
            '        var message = string.Format(LotRules.Messages.LastMoveFormat, _lastTransferDate);',
            '        await _dialog.ShowAlertAsync(string.Empty, message);', '        try { Send(); }', '        catch (Exception ex)', '        {',
            '            await _dialog.ShowAlertAsync(string.Empty, ex.Message);', '            await _dialog.ShowAlertAsync(string.Empty, ex.ToString());',
            '        }', '    }', '}'],
        'Views/LotPage.xaml': ['<ContentPage />'],
    })) {
        fs.mkdirSync(path.dirname(path.join(chain, file)), { recursive: true });
        fs.writeFileSync(path.join(chain, file), lines.join('\n') + '\n');
    }
    const [chainTexts, chainUnread] = JSON.parse(run('python3', ['-c', [
        'import json,sys', 'sys.path.insert(0, sys.argv[1])', 'sys.dont_write_bytecode = True',
        'from _maui_design_facts import alert_messages', 'root, unread = sys.argv[2], []',
        'rows = alert_messages([root + "/ViewModels/LotViewModel.cs"], root + "/Views/LotPage.xaml", {}, (), unread)',
        'print(json.dumps([[r["message"] for r in rows], [u["line"] for u in unread]]))',
    ].join('\n'), scripts, chain], 0).stdout);
    assert.deepEqual(chainTexts.sort(), ['数量を入力してください', '入力に誤りがあります', '最終移動日（日付）以前の日付です。よろしいですか？', '（例外の内容）'].sort());
    assert.deepEqual(chainUnread, []);
    const output = path.join(temp, 'design');
    const batchStart = performance.now();
    const generation = run(process.execPath, [path.join(scripts, 'generate_design.js'), '--dir', views, '--all',
        '--output', output]);
    const summary = JSON.parse(generation.stdout);
    for (const result of summary.results.filter(result => result.status === 'failed')) {
        const log = fs.readFileSync(path.join(result.directory, 'pipeline.log'), 'utf8');
        const errors = log.split('\n').filter(line => /\[ERROR\]|Error:|^FATAL:/.test(line));
        console.log(path.basename(result.page), result.error, errors.slice(0, 10));
    }
    console.log(JSON.stringify({ screens: summary.screens, failed: summary.failed, review: summary.review,
        seconds: Math.round((performance.now() - batchStart) / 100) / 10 }));
    assert.equal(generation.status, 1, generation.stderr);
    assert.equal(summary.failed, 0);
    const issueCounts = [];
    let resultUploads = 0;
    for (const result of summary.results) {
        const feature = path.parse(result.page).name;
        const log = fs.readFileSync(path.join(result.directory, 'pipeline.log'), 'utf8');
        assert.match(log, /S1: \d+ 項目、ERROR 0 件/);
        assert.match(log, /検証結果: ERROR 0 件/);
        assert.match(log, /verify_docx_layout\.py/);
        const docx = result.docx;
        assert.ok(fs.statSync(docx).size > 0, feature);
        // 章番号は 1 から欠番なく続く(中身の無い章も「該当なし」で出す)
        const chapters = xmlPart(docx).split('</w:p>').filter(p => p.includes('w:pStyle w:val="Heading2"'))
            .map(p => p.replace(/<[^>]+>/g, '').match(/^(\d+)\. /)).filter(Boolean).map(found => Number(found[1]));
        assert.ok(chapters.length > 0, feature);
        assert.deepEqual(chapters, chapters.map((_, index) => index + 1), feature);
        const mergedDocument = json(generatedFile(output, feature, 'intermediate', feature + '.json'));
        issueCounts.push(mergedDocument.maui_review.pending.length);
        const uploads = mergedDocument.backend_processes.filter(row => row.file_exchange.upload_only);
        resultUploads += uploads.length;
        // 結果ファイルの送信は応答ファイルが無い。応答なしを明記し(警告にしない)、先頭行の種類コードと明細行の項目を要求項目に載せる
        for (const row of uploads) {
            assert.equal(row.response_spec.none_reason, '応答なし(送信専用)', feature);
            assert.equal(row.request_spec.params[0].name, '業務種類コード', feature);
            assert.ok(row.request_spec.params.length >= 5, feature);
            assert.doesNotMatch(log, /\[WARN\] backend_processes\[BE\d+\] 結果ファイル送信/, feature);
            assert.match(xmlPart(docx), /応答: 応答なし\(送信専用\)/, feature);
        }
        // 3.1 の配置図: 欄の中の薄い文字が、同じエリアのラベルと同じ名前にならない(二重に出ない)
        const mock = json(generatedFile(output, feature, 'intermediate', feature + '_screen_config.json')).diagrams.screen_structure.spec;
        const leaves = node => !node ? [] : node.k === 'v' ? node.c.flatMap(leaves)
            : node.k === 'h' ? node.c.flatMap(cell => leaves(cell.e))
                : (node.k === 'card' || node.k === 'repeat') ? leaves(node.c) : [node];
        for (const area of mock.areas) {
            const cells = leaves(area.tree);
            const labels = new Set(cells.filter(node => node.k === 'label' && !node.bound).map(node => node.text));
            for (const node of cells.filter(node => node.k === 'input' || node.k === 'select')) {
                assert.ok(!labels.has(node.text), feature + ' ' + node.text);
            }
        }
    }
    console.log('設計書の未確定項目: ' + issueCounts.reduce((sum, count) => sum + count, 0) + ' 件');
    console.log('結果ファイルの送信: ' + resultUploads + ' 件');
    assert.equal(resultUploads, 6);
    // 移動依頼準備: 日本語の docx 名、1.1、3.3 の選択欄、計算式、バリデーション、章番号、生成日時
    const prepResult = summary.results.find(result => path.parse(result.page).name === 'TransferOutPrepPage');
    assert.equal(path.basename(prepResult.docx), '詳細設計書_移動依頼準備（出庫）.docx');
    // 論理名が同じ画面だけ、入庫・出庫(根拠が無ければ連番)を付けて出力名を分ける
    const { distinctLabels } = require(path.join(scripts, 'generate_design.js'));
    const named = (name, label) => ({ page: path.join(views, name + '.xaml'), label });
    assert.deepEqual(distinctLabels([named('TransferInLotDetailPage', '移動詳細'), named('TransferOutLotDetailPage', '移動詳細'),
        named('TransferOutPrepPage', '移動依頼準備（出庫）'), named('NoRouteAPage', '詳細'), named('NoRouteBPage', '詳細')]),
    ['移動詳細（入庫）', '移動詳細（出庫）', '移動依頼準備（出庫）', '詳細1', '詳細2']);
    const prep = json(generatedFile(output, 'TransferOutPrepPage', 'intermediate', 'TransferOutPrepPage.json'));
    const viewRow = prep.meta.frontend_files.find(row => row.path === 'Views/TransferOutPrepPage.xaml');
    assert.equal(viewRow.kind, 'xaml');
    assert.match(viewRow.description, /画面配置定義/);
    const dropDowns = prep.screen_layout.items.filter(item => item.element.endsWith('DropDown'));
    assert.deepEqual(dropDowns.map(item => [item.item_name, item.item_type, item.data_type]),
        [['検品担当', 'ComboBox', 'string'], ['入庫倉庫', 'ComboBox', 'string']]);
    assert.ok(prep.initialization.items.some(item => item.no === dropDowns[0].no));
    assert.ok(prep.calculations.length > 0 && prep.calculations.every(row => row.formula === '未確定'));
    assert.ok(prep.common_logic.every(row => /^CL\d+$/.test(row.no)));
    assert.deepEqual(prep.validations.map(row => row.no), prep.validations.map((row, index) => 'VL' + (index + 1)));
    assert.equal(prep.validations.filter(row => row.message_id).length, 6);
    assert.ok(prep.meta.generated_at);
    const prepBody = xmlPart(prepResult.docx);
    assert.match(prepBody, /1\.2 色凡例/);
    assert.match(prepBody, /※ 例示値: 型・書式・桁数準拠のサンプル値/);
    assert.match(prepBody, /yyyy\/MM\/dd/);
    assert.match(prepBody, /2026\/12\/22/);
    for (const term of ['発行 API', 'エラー code', 'TransferOutPrepPage画面']) {
        const at = prepBody.indexOf(term);
        assert.equal(at, -1, term + ': ' + prepBody.slice(Math.max(0, at - 600), at + 50).replace(/<[^>]+>/g, ' '));
    }
    assert.doesNotMatch(xmlPart(prepResult.docx, 'word/footer1.xml'), /生成日時/);
    // 足した章と消した文言(設計書の構成の見直し)
    for (const heading of ['画面概要', '改訂履歴', '（未記入）', '7. 画面遷移・パラメーター', '8. 異常時動作',
        '共通部品: 別冊「共通部品一覧.docx」参照', 'F3 キー押下', '画面離脱操作']) {
        assert.ok(prepBody.includes(heading), heading);
    }
    for (const term of ['backend_call', '時の処理を実行する（', 'その他</w:t>', '上図は画面操作から', '当画面の論理エリアを定義します', 'DialogService.cs', 'フロント', 'バックエンド', '引き継ぎ']) {
        assert.ok(!prepBody.includes(term), term);
    }
    assert.doesNotMatch(JSON.stringify(prep.screen_layout.areas), /項目\d+件/);
    assert.ok(prep.maui_navigation.transitions.some(row => row.direction === '次画面'));
    assert.ok(prep.maui_errors.some(row => row.situation === '受信タイムアウト'));
    const list = json(generatedFile(output, 'TransferOutListPage', 'intermediate', 'TransferOutListPage.json'));
    const send = list.front_processes.find(row => row.name === '送信操作');
    for (const phase of ['検査', '確認', '振り分け', '送信', '成功時', '失敗時']) {
        assert.ok(send.steps.some(step => step.description.startsWith('【' + phase + '】')), phase);
    }
    assert.ok(list.front_processes.find(row => row.name === '初期表示').steps.length > 5);
    // 送信前にデータを書き換える流れは、失敗後を「保持・可」と機械で決めない
    const uploadFailure = list.maui_errors.find(row => row.situation === '要求・結果送信失敗');
    assert.deepEqual([uploadFailure.input_kept, uploadFailure.retry], ['未確定', '未確定']);
    assert.ok(send.steps.at(-1).description.startsWith('【失敗時】'));
    const listBody = xmlPart(summary.results.find(result => path.parse(result.page).name === 'TransferOutListPage').docx);
    assert.ok(listBody.includes('画面全体'));
    assert.ok(fs.statSync(summary.commonParts).size > 0);
    assert.match(xmlPart(summary.commonParts), /ExitPrompt\.cs/);
    const feature = 'InquiryShelfPage';
    const outputForPage = path.join(temp, 'single');
    const command = path.join(scripts, 'generate_design.js');
    const generated = (dir, relative) => path.join(screenDir(dir, feature), relative);
    const inter = 'intermediate/' + feature + '.json';
    const docx = 'output/' + path.basename(summary.results.find(result => path.parse(result.page).name === feature).docx);
    const probe = ['--page', page];
    run(process.execPath, [command, ...probe, '--output', outputForPage], 1);
    const withoutTime = file => { const data = json(file); delete data.meta.generated_at; return data; };
    assert.deepEqual(withoutTime(generated(output, inter)), withoutTime(generated(outputForPage, inter)));
    const batchXml = xmlPart(generated(output, docx));
    assert.equal(batchXml, xmlPart(generated(outputForPage, docx)));
    assert.match(batchXml, /商品情報・棚情報/);
    assert.match(batchXml, /初期表示後画面項目/);
    assert.doesNotMatch(batchXml, /未確定の点/);
    assert.doesNotMatch(batchXml, /SearchCommand|Current\.Tanaban1/);
    const prepXml = xmlPart(summary.results.find(result => path.parse(result.page).name === 'InquiryPrepPage').docx);
    assert.match(prepXml, /要求ファイル書込み・送信/);
    assert.match(prepXml, /応答ファイル取得/);

    // 画面番号(案件設定)は docx 名と目次の見出しに付く。画面名の装飾記号は除き、XAML の引用は変えない
    const numbered = path.join(temp, 'numbered.json');
    fs.writeFileSync(numbered, JSON.stringify({ maui_screen_numbers: { ReceivingListPage: '2-2' } }));
    const starred = JSON.parse(run(process.execPath, [command, '--page', path.join(views, 'ReceivingListPage.xaml'),
        '--project-config', numbered, '--output', path.join(temp, 'numbered')], 1).stdout).results[0];
    assert.equal(path.basename(starred.docx), '詳細設計書_2-2_入荷検品.docx');
    assert.match(xmlPart(starred.docx), />目次　2-2 入荷検品</);

    const fixed = fs.readFileSync(generated(output, inter));
    run(process.execPath, [command, ...probe, '--output', output], 2);
    assert.deepEqual(fs.readFileSync(generated(output, inter)), fixed);
    const questionFile = 'intermediate/unresolved.json';
    const questions = json(generated(output, questionFile));
    const question = questions.questions.find(entry => /^IT\d+\.item_name$/.test(entry.field));
    assert.ok(question);
    const answers = path.join(temp, 'answers.json');
    const answer = '確認済み商品項目';
    fs.writeFileSync(answers, JSON.stringify({ input_hash: questions.input_hash, answers: { [question.id]: answer } }));
    const resumed = path.join(temp, 'resumed');
    run(process.execPath, [command, ...probe, '--output', resumed, '--answers', answers], 1);
    const confirmed = json(generated(resumed, inter));
    assert.ok(confirmed.screen_layout.items.some(item => item.item_name === answer));
    assert.equal(confirmed.maui_review.pending.length, questions.questions.length - 1);
    assert.equal(json(generated(resumed, questionFile)).questions.some(entry => entry.id === question.id), false);
    assert.match(xmlPart(generated(resumed, docx)), /確認済み商品項目/);
    fs.writeFileSync(answers, JSON.stringify({ input_hash: questions.input_hash, answers: { screen_name: '上書き' } }));
    run(process.execPath, [command, ...probe, '--output', path.join(temp, 'forged'), '--answers', answers], 2);
    fs.writeFileSync(answers, JSON.stringify({ input_hash: 'stale', answers: { [question.id]: answer } }));
    run(process.execPath, [command, ...probe, '--output', path.join(temp, 'stale'), '--answers', answers], 2);

    const invalidS1 = path.join(temp, 'invalid-s1.json');
    confirmed.initialization.items[0].initial_value = '改変値';
    fs.writeFileSync(invalidS1, JSON.stringify(confirmed));
    run('python3', [path.join(scripts, 'verify_maui_design.py'), invalidS1, page], 1);

    const pythonEnv = { ...process.env, PYTHONDONTWRITEBYTECODE: '1' };
    // 欄の中の薄い文字: ラベルの右の欄は空、Placeholderは残す、ラベルの無い単独の欄だけ項目名を出す
    run('python3', ['-c', [
        'import sys; sys.path.insert(0, "target/scripts")',
        'from _maui_mock_layout import _fill_hints',
        'leaf = lambda k, text, **f: {"k": k, "key": ["", ""], "text": text, **f}',
        'tree = {"k": "v", "c": [leaf("label", "検品担当", bound=False), leaf("input", "", hint="検品担当"),',
        '    leaf("button", "OK"), leaf("input", "", hint="単独"), leaf("input", "yyyy/MM/dd", hint="日")]}',
        '_fill_hints(tree)',
        'assert [c["text"] for c in tree["c"]] == ["検品担当", "", "OK", "単独", "yyyy/MM/dd"], tree',
        'assert all("hint" not in c for c in tree["c"])',
    ].join('\n')], 0, pythonEnv);
    run('python3', [path.join(scripts, 'extract_react_draft.py'), '--selftest'], 0, pythonEnv);
    run('python3', [path.join(scripts, 'verify_intermediate.py'), '--selftest'], 0, pythonEnv);
    run('python3', [path.join(scripts, 'merge_partials.py'), '--selftest'], 0, pythonEnv);

    // Compare the shared renderer for a non-MAUI intermediate input against the checkout baseline.
    const baseline = path.join(temp, 'baseline');
    const baselineScripts = path.join(baseline, 'target/scripts');
    fs.mkdirSync(baselineScripts, { recursive: true });
    fs.copyFileSync(path.join(root, 'id_scheme.json'), path.join(baseline, 'id_scheme.json'));
    const oldRenderer = path.join(baselineScripts, 'generate_docx.js');
    fs.writeFileSync(oldRenderer, run('git', ['show', 'HEAD:target/scripts/generate_docx.js'], 0).stdout);
    // 描画が読み込む章の部品も、同じ版のものを並べる
    fs.writeFileSync(path.join(baselineScripts, '_maui_docx_sections.js'),
        run('git', ['show', 'HEAD:target/scripts/_maui_docx_sections.js'], 0).stdout);
    const reactInput = path.join(temp, 'ReactExample.json');
    fs.writeFileSync(reactInput, JSON.stringify({
        meta: { feature_name: 'ReactExample', frontend_files: [{ name: 'Screen.tsx', description: '画面定義' }] },
        screen_layout: {
            areas: [{ area_no: 'AR1', area_name: '商品一覧', screen_no: '1' }],
            items: [{ no: 'IT1', item_name: '商品名', item_type: 'Label', screen_no: '1', area_ref: 'AR1' }],
        },
        events: [{ no: 'EV1', trigger: '商品一覧画面を表示する。', action: '表示' }],
        front_processes: [{ process_id: 'FR1', name: '初期表示', area: '商品一覧', overview: '一覧を表示する' }],
    }));
    const npmRoot = run('npm', ['root', '-g'], 0).stdout.trim();
    const reactEnv = { ...process.env, INPUT_JSON: reactInput,
        NODE_PATH: [process.env.NODE_PATH, npmRoot].filter(Boolean).join(path.delimiter) };
    const oldDoc = path.join(temp, 'react-old.docx');
    const newDoc = path.join(temp, 'react-new.docx');
    run(process.execPath, [oldRenderer], 0, { ...reactEnv, DOCX_OUTPUT_PATH: oldDoc });
    run(process.execPath, [path.join(scripts, 'generate_docx.js')], 0, { ...reactEnv, DOCX_OUTPUT_PATH: newDoc });
    assert.equal(xmlPart(newDoc), xmlPart(oldDoc));
    console.log('MAUI DOCX 文書 XML 再現性、回答の取込みと拒否、S1、React 既存レンダリング比較: OK');
} finally {
    fs.rmSync(temp, { recursive: true, force: true });
}
