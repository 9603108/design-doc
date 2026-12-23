#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { parseArgs } = require('node:util');
const os = require('node:os');
const { Worker, isMainThread, parentPort, workerData } = require('node:worker_threads');

const scripts = __dirname;

function run(command, args, env, logPath, allowed = [0]) {
    const result = spawnSync(command, args, { env, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 });
    fs.appendFileSync(logPath, JSON.stringify([command, ...args]) + '\n' + (result.stdout || '') + (result.stderr || ''));
    if (result.error) {
        throw result.error;
    }
    if (!allowed.includes(result.status)) {
        throw new Error(path.basename(args[0]) + ' 終了コード ' + (result.status ?? result.signal));
    }
}

function json(file) {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
}

// WHY: 構成図(2章・3.1)を docx に入れる。spec は compose_maui_design.py が screen_config の diagrams に書く。
//      add_diagrams_to_intermediate -> diagram_id ごとに build_generic_diagram_svg -> extract_svg -> svg_to_png の順は
//      SKILL.md の Phase 5 と同じ。図は target/diagrams/{機能名}_{id} に置かれる。
//      図が作れなかっても生成は止めない(docx は箇条書きの代替になる)。前回の図を誤って拾わないよう、先に消す。
//      返り値: PNG ができた図の数。
function buildDiagrams(feature, intermediate, python, logPath) {
    const ids = Object.keys(json(path.join(intermediate, feature + '_screen_config.json')).diagrams ?? {});
    const diagrams = path.join(scripts, '..', 'diagrams');
    fs.mkdirSync(diagrams, { recursive: true });
    for (const id of ids) {
        for (const ext of ['html', 'svg', 'png']) {
            fs.rmSync(path.join(diagrams, feature + '_' + id + '.' + ext), { force: true });
        }
    }
    const made = [];
    // WHY: 図は1枚ずつ作る。1枚の失敗で、ほかの図(3.1 の画面配置図と 2.1 の処理構成図)まで作られなくならないようにする。
    //      3.1 の画面配置図(screen_structure)が作れなかったときは、docx が同じ配置の ASCII 図を代替に出す。
    try {
        python('add_diagrams_to_intermediate.py', [feature]);
        for (const id of ids) {
            const base = path.join(diagrams, feature + '_' + id);
            try {
                python('build_generic_diagram_svg.py', [feature, id]);
                python('extract_svg.py', [base + '.html', base + '.svg']);
                python('svg_to_png.py', [base + '.svg', base + '.png', '1400']);
                made.push(id);
            } catch (error) {
                fs.appendFileSync(logPath, '[WARN] 構成図を作れなかった(代替表示で続行): ' + id + ' ' + error.message + '\n');
            }
        }
    } catch (error) {
        fs.appendFileSync(logPath, '[WARN] 構成図を作れなかった(代替表示で続行): ' + error.message + '\n');
    }
    // 作れなかった図は中間 JSON から外す(実在しない PNG を指さない)
    const file = path.join(intermediate, feature + '.json');
    const data = json(file);
    if (Array.isArray(data.diagrams)) {
        data.diagrams = data.diagrams.filter(d => made.includes(d.id));
        fs.writeFileSync(file, JSON.stringify(data, null, 2));
    }
    return made.length;
}

function futurePath(candidate) {
    let ancestor = path.resolve(candidate);
    const pending = [];
    while (!fs.existsSync(ancestor)) {
        pending.unshift(path.basename(ancestor));
        ancestor = path.dirname(ancestor);
    }
    return path.join(fs.realpathSync(ancestor), ...pending);
}

function contains(parent, candidate) {
    const relative = path.relative(parent, candidate);
    return !relative || (relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative));
}

// WHY: 最終成果物の名前(フォルダ・docx)だけを画面の日本語論理名にする。中間ファイルは物理名のまま。
//      論理名が無い・物理名と同じ・ASCII だけのときは feature のまま(従来どおり)。
function logicalLabel(intermediate, feature) {
    const config = path.join(intermediate, feature + '_screen_config.json');
    const candidates = [fs.existsSync(config) ? json(config).screen_name : undefined, json(path.join(intermediate, feature + '.json')).meta?.screen_name];
    // WHY: compose_maui_design.py は回答が無い画面名を「論理名未定」で埋める。これは未確定なので物理名のままにする。
    const name = candidates.find(value => typeof value === 'string' && value.trim() && value.trim() !== '論理名未定');
    if (!name) {
        return feature;
    }
    const label = name.trim().replace(/画面$/, '').trim()
        .replace(/[\/\\:*?"<>|]/g, ch => ({ '/': '／', '\\': '＼', ':': '：', '*': '＊', '?': '？', '"': '＂', '<': '＜', '>': '＞', '|': '｜' })[ch]);
    return !label || label === feature || /^[\x00-\x7f]*$/.test(label) ? feature : label;
}

// WHY: 論理名が同じ画面は出力先が衝突する。該当する画面だけ、AppRoutes.cs の画面の行にある入庫・出庫を付け、
//      根拠が無い・付けても重なるときは連番にする。
function distinctLabels(results) {
    const count = label => results.filter(result => result.label === label).length;
    const names = results.map(result => {
        if (count(result.label) < 2) return result.label;
        const views = path.dirname(result.page);
        const routes = path.join(path.dirname(views), 'AppRoutes.cs');
        const route = path.basename(result.page, path.extname(result.page)).replace(/Page$/, '');
        const line = fs.existsSync(routes)
            ? fs.readFileSync(routes, 'utf8').split('\n').find(text => new RegExp('const string ' + route + '\\b').test(text)) : undefined;
        const side = line?.match(/入庫|出庫/)?.[0];
        return side ? result.label + '（' + side + '）' : result.label;
    });
    const used = new Set(results.filter(result => count(result.label) < 2).map(result => result.label));
    return names.map((name, index) => {
        if (count(results[index].label) < 2) return name;
        const shared = names.filter(other => other === name).length > 1 || name === results[index].label;
        let number = 1;
        let unique = shared ? name + number : name;
        while (used.has(unique)) unique = name + ++number;
        used.add(unique);
        return unique;
    });
}

// 全画面の生成後に、作業フォルダと docx を画面の論理名へ付け替える
function publish(results, output) {
    const done = results.filter(result => result.label);
    const names = distinctLabels(done);
    done.forEach((result, index) => {
        const label = names[index];
        delete result.label;
        try {
            const finalDirectory = path.join(output, label);
            if (fs.existsSync(finalDirectory)) {
                throw new Error('既存成果物を保護: ' + finalDirectory);
            }
            const finalDocx = '詳細設計書_' + (result.number ? result.number + '_' : '') + label + '.docx';
            fs.renameSync(result.docx, path.join(path.dirname(result.docx), finalDocx));
            fs.renameSync(result.directory, finalDirectory);
            result.directory = finalDirectory;
            result.docx = path.join(finalDirectory, 'output', finalDocx);
        } catch (error) {
            result.status = 'failed';
            result.error = error.message;
        }
    });
}

function generate(page, output, options) {
    const feature = path.basename(page, path.extname(page));
    const destination = path.join(output, feature);
    if (fs.existsSync(destination)) {
        throw new Error('既存成果物を保護: ' + destination);
    }
    const stage = fs.mkdtempSync(path.join(output, '.work-' + feature + '-'));
    const intermediate = path.join(stage, 'intermediate');
    const documents = path.join(stage, 'output');
    fs.mkdirSync(intermediate);
    fs.mkdirSync(documents);
    const logPath = path.join(stage, 'pipeline.log');
    const draftPath = path.join(intermediate, feature + '_maui_draft.json');
    const input = path.join(intermediate, feature + '.json');
    const docx = path.join(documents, '詳細設計書_' + feature + '.docx');
    const env = { ...process.env, DESIGN_DOC_INTERMEDIATE_DIR: intermediate, FEATURE_NAME: feature,
        INPUT_JSON: input, DOCX_OUTPUT_PATH: docx, PYTHONDONTWRITEBYTECODE: '1' };
    const python = (script, args, allowed) => run('python3', [path.join(scripts, script), ...args], env, logPath, allowed);
    const composeArgs = [page, intermediate, feature];
    if (options['project-config']) {
        composeArgs.push('--project-config', options['project-config']);
    }
    // --answers がディレクトリなら画面ごとの <ページ名>.json を使う(無い画面は回答なし)
    let answers = options.answers;
    if (answers && fs.existsSync(answers) && fs.statSync(answers).isDirectory()) {
        const file = path.join(answers, feature + '.json');
        answers = fs.existsSync(file) ? file : undefined;
    }
    if (answers) {
        composeArgs.push('--answers', answers);
    }
    const extractArgs = options.config ? ['--config', options.config] : ['--page', page];
    for (const source of options.source ?? []) {
        extractArgs.push('--source', source);
    }
    let draft;
    let review;
    try {
        python('extract_maui_draft.py', [...extractArgs, '--out', draftPath], [0, 1]);
        draft = json(draftPath);
        python('compose_maui_design.py', ['prepare', ...composeArgs]);
        python('merge_partials.py', [feature]);
        python('compose_maui_design.py', ['finish', ...composeArgs]);
        review = json(path.join(intermediate, 'unresolved.json'));
        python('verify_maui_design.py', [input, page]);
        const diagramCount = buildDiagrams(feature, intermediate, python, logPath);
        python('verify_intermediate.py', [feature]);
        run(process.execPath, [path.join(scripts, 'generate_docx.js')], env, logPath);
        python('verify_docx_layout.py', [docx]);
        const label = logicalLabel(intermediate, feature);
        // WHY: 画面番号は案件設定 maui_screen_numbers(ページ名→番号)だけから引く。設定の無い案件は番号なしのまま。
        const number = json(path.join(intermediate, feature + '_project_config.json')).maui_screen_numbers?.[feature];
        return { page, label, number, status: review.questions.length ? 'review' : 'complete', directory: stage, docx,
            events: draft.events.length, extractorUnresolved: draft.unresolved.length, questions: review.questions.length,
            diagrams: diagramCount };
    } catch (error) {
        return { page, status: 'failed', directory: stage, error: error.message,
            events: draft?.events.length, extractorUnresolved: draft?.unresolved.length, questions: review?.questions.length };
    }
}

// 別冊「共通部品一覧.docx」。3画面以上が使うファイルは各画面の 1.1 に出さず、ここに1回だけ書く
function buildCommonParts(views, output, projectConfig) {
    const docx = path.join(output, '共通部品一覧.docx');
    if (fs.existsSync(docx)) {
        throw new Error('既存成果物を保護: ' + docx);
    }
    const args = [path.join(scripts, '_maui_common_parts.py'), views];
    if (projectConfig) {
        args.push('--project-config', projectConfig);
    }
    const catalog = spawnSync('python3', args, { encoding: 'utf8', maxBuffer: 16 * 1024 * 1024,
        env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } });
    if (catalog.status !== 0) {
        throw new Error('共通部品の集計に失敗: ' + catalog.stderr);
    }
    const rows = path.join(output, '共通部品一覧.json');
    fs.writeFileSync(rows, catalog.stdout);
    const built = spawnSync(process.execPath, [path.join(scripts, '_maui_common_doc.js'), rows, docx], { encoding: 'utf8' });
    if (built.status !== 0) {
        throw new Error('共通部品一覧の作成に失敗: ' + built.stderr);
    }
    return docx;
}

// WHY: 画面どうしは独立なので並列に作る。generate は spawnSync の連なりのため、画面ごとにスレッドへ載せる。結果は入力順。
async function generateAll(pages, output, options) {
    const results = [];
    let next = 0;
    const one = page => new Promise(resolve => {
        const failed = error => resolve({ page, status: 'failed', error: error.message });
        new Worker(__filename, { workerData: { page, output, options: { ...options } } })
            .once('message', resolve).once('error', failed)
            .once('exit', code => failed(new Error('生成スレッド終了コード ' + code)));
    });
    const lane = async () => {
        while (next < pages.length) {
            const index = next++;
            results[index] = await one(pages[index]);
        }
    };
    await Promise.all(Array.from({ length: Math.min(pages.length, os.availableParallelism()) }, lane));
    return results;
}

async function main() {
    const { values } = parseArgs({
        options: {
            page: { type: 'string' },
            dir: { type: 'string' },
            all: { type: 'boolean' },
            output: { type: 'string' },
            config: { type: 'string' },
            'project-config': { type: 'string' },
            answers: { type: 'string' },
            'common-parts': { type: 'boolean' },
            source: { type: 'string', multiple: true },
            help: { type: 'boolean' },
        },
    });
    if (values.help) {
        console.log('node target/scripts/generate_design.js (--page <XAML> | --dir <Views> --all) --output <出力先>\n'
            + '単画面オプション [--config <screen_config.json>] [--source <C#>]\n'
            + '共通オプション [--project-config <project_config.json>] [--answers <answers.json、--dir では <ページ名>.json を置いたディレクトリ>]\n'
            + '別冊「共通部品一覧.docx」は --all で自動、単画面は --common-parts で出力先に作る');
        return 0;
    }
    if (Boolean(values.page) === Boolean(values.dir) || Boolean(values.dir) !== Boolean(values.all) || !values.output
            || (values.dir && (values.config || values.source
                || (values.answers && !(fs.existsSync(values.answers) && fs.statSync(values.answers).isDirectory()))))) {
        throw new Error('--page または --dir と --all の組を指定し、--output を指定してください。単画面オプションは --page 専用です。');
    }
    const pagePaths = values.page ? [values.page] : fs.readdirSync(values.dir, { withFileTypes: true })
        .filter(entry => entry.isFile() && entry.name.endsWith('Page.xaml'))
        .map(entry => path.join(values.dir, entry.name)).sort();
    if (!pagePaths.length || pagePaths.some(page => !page.toLowerCase().endsWith('.xaml'))) {
        throw new Error('対象の XAML がありません');
    }
    const pages = pagePaths.map(page => fs.realpathSync(page));
    if (values.config) {
        values.config = fs.realpathSync(values.config);
        const config = json(values.config);
        const xaml = (config.source_files || []).filter(source => source.toLowerCase().endsWith('.xaml'));
        const expand = source => source.replace(/^~(?=\/|$)/, os.homedir())
            .replace(/\$\{(\w+)\}|\$(\w+)/g, (match, name, short) => process.env[name || short] ?? match);
        if (xaml.length !== 1 || fs.realpathSync(path.resolve(path.dirname(values.config), expand(xaml[0]))) !== pages[0]) {
            throw new Error('--config の XAML と --page が一致しません');
        }
    }
    const output = futurePath(values.output);
    for (const page of pages) {
        const sourceRoot = path.basename(path.dirname(page)) === 'Views' ? path.dirname(path.dirname(page)) : path.dirname(page);
        if (contains(sourceRoot, output)) {
            throw new Error('出力先は MAUI ソースの外に指定してください');
        }
    }
    try {
        require.resolve('docx');
    } catch (error) {
        if (error.code !== 'MODULE_NOT_FOUND') throw error;
        const npm = spawnSync('npm', ['root', '-g'], { encoding: 'utf8' });
        if (!npm.error && npm.status === 0 && npm.stdout.trim()) {
            process.env.NODE_PATH = [process.env.NODE_PATH, npm.stdout.trim()].filter(Boolean).join(path.delimiter);
        }
    }
    fs.mkdirSync(output, { recursive: true });
    const results = await generateAll(pages, output, values);
    publish(results, output);
    const failed = results.filter(result => result.status === 'failed').length;
    const review = results.filter(result => result.status === 'review').length;
    const commonParts = values.all || values['common-parts']
        ? buildCommonParts(path.dirname(pages[0]), output, values['project-config']) : undefined;
    console.log(JSON.stringify({ screens: results.length, failed, review, commonParts, results }, null, 2));
    return failed ? 2 : review ? 1 : 0;
}

if (!isMainThread && workerData?.page) {
    try {
        parentPort.postMessage(generate(workerData.page, workerData.output, workerData.options));
    } catch (error) {
        parentPort.postMessage({ page: workerData.page, status: 'failed', error: error.message });
    }
} else if (require.main === module) {
    main().then(code => {
        process.exitCode = code;
    }, error => {
        console.error(error.message);
        process.exitCode = 2;
    });
}

module.exports = { distinctLabels };
