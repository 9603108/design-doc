#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const { parseArgs } = require('node:util');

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
    if (options.answers) {
        composeArgs.push('--answers', options.answers);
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
        python('verify_intermediate.py', [feature]);
        run(process.execPath, [path.join(scripts, 'generate_docx.js')], env, logPath);
        python('verify_docx_layout.py', [docx]);
        fs.renameSync(stage, destination);
        return { page, status: review.questions.length ? 'review' : 'complete', directory: destination,
            events: draft.events.length, extractorUnresolved: draft.unresolved.length, questions: review.questions.length };
    } catch (error) {
        return { page, status: 'failed', directory: stage, error: error.message,
            events: draft?.events.length, extractorUnresolved: draft?.unresolved.length, questions: review?.questions.length };
    }
}

function main() {
    const { values } = parseArgs({
        options: {
            page: { type: 'string' },
            dir: { type: 'string' },
            all: { type: 'boolean' },
            output: { type: 'string' },
            config: { type: 'string' },
            'project-config': { type: 'string' },
            answers: { type: 'string' },
            source: { type: 'string', multiple: true },
            help: { type: 'boolean' },
        },
    });
    if (values.help) {
        console.log('node target/scripts/generate_design.js (--page <XAML> | --dir <Views> --all) --output <出力先>\n'
            + '単画面オプション [--config <screen_config.json>] [--source <C#>] [--answers <answers.json>]\n'
            + '共通オプション [--project-config <project_config.json>]');
        return 0;
    }
    if (Boolean(values.page) === Boolean(values.dir) || Boolean(values.dir) !== Boolean(values.all) || !values.output
            || (values.dir && (values.config || values.answers || values.source))) {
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
        const expand = source => source.replace(/^~(?=\/|$)/, require('node:os').homedir())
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
    const results = pages.map(page => {
        try {
            return generate(page, output, values);
        } catch (error) {
            return { page, status: 'failed', error: error.message };
        }
    });
    const failed = results.filter(result => result.status === 'failed').length;
    const review = results.filter(result => result.status === 'review').length;
    console.log(JSON.stringify({ screens: results.length, failed, review, results }, null, 2));
    return failed ? 2 : review ? 1 : 0;
}

try {
    process.exitCode = main();
} catch (error) {
    console.error(error.message);
    process.exitCode = 2;
}
