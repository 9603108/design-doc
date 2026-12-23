'use strict';

// Capture an isolated, reproducible measurement without changing the source scripts.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const { spawnSync } = require('node:child_process');

const root = path.resolve(__dirname, '..');
const baselineDir = '/tmp/wf-scratch-r4d47deefb755c15f-t9-QK7Mw2';
const scratch = fs.mkdtempSync(path.join(baselineDir, 'remeasure-'));
const snapshot = path.join(scratch, 'snapshot');
const scripts = path.join(snapshot, 'target/scripts');
const output = path.join(scratch, 'measurement');
if (fs.existsSync(snapshot) || fs.existsSync(output)) throw new Error('Measurement already exists; preserve it');
fs.mkdirSync(path.dirname(scripts), { recursive: true });
fs.cpSync(path.join(root, 'target/scripts'), scripts, { recursive: true });
fs.copyFileSync(path.join(root, 'id_scheme.json'), path.join(snapshot, 'id_scheme.json'));
const sha256 = file => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const originals = ['compose_maui_design.py', '_maui_design_facts.py'];
const hashes = Object.fromEntries(originals.map(name => [name, sha256(path.join(scripts, name))]));
const config = JSON.parse(fs.readFileSync(path.join(root, 'target/intermediate/InquiryShelf_screen_config.json'), 'utf8'));
const views = path.dirname(config.source_files[0]);
const result = spawnSync(process.execPath, [path.join(scripts, 'generate_design.js'), '--dir', views, '--all', '--output', output],
    { cwd: snapshot, encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } });
if (result.error) throw result.error;
fs.writeFileSync(path.join(scratch, 'generation.stdout.json'), result.stdout);
fs.writeFileSync(path.join(scratch, 'generation.stderr.txt'), result.stderr);
const generation = JSON.parse(result.stdout);
const byScreen = [];
const totals = {};
for (const entry of generation.results) {
    const unresolvedPath = path.join(entry.directory, 'intermediate/unresolved.json');
    const draftPath = path.join(entry.directory, 'intermediate', path.parse(entry.page).name + '_maui_draft.json');
    const questions = fs.existsSync(unresolvedPath) ? JSON.parse(fs.readFileSync(unresolvedPath, 'utf8')).questions : [];
    const draft = fs.existsSync(draftPath) ? JSON.parse(fs.readFileSync(draftPath, 'utf8')) : null;
    const causes = {};
    for (const question of questions) {
        const cause = question.question;
        causes[cause] = (causes[cause] || 0) + 1;
        totals[cause] = (totals[cause] || 0) + 1;
    }
    byScreen.push({ page: entry.page, status: entry.status, error: entry.error, questions: questions.length,
        extractorUnresolved: draft ? draft.unresolved.length : null, causes, unresolvedPath });
}
const report = { baseline: 'current isolated snapshot; historical state and plan-4 baseline unverified',
    hashes, generationExit: result.status, screens: generation.screens, failed: generation.failed,
    totalQuestions: byScreen.reduce((n, screen) => n + screen.questions, 0), totals, byScreen };
const baseline = JSON.parse(fs.readFileSync(path.join(baselineDir, 'measurement-summary.json'), 'utf8'));
const oldScreens = new Map(baseline.byScreen.map(screen => [screen.page, screen]));
const delta = (before, after) => Object.fromEntries([...new Set([...Object.keys(before), ...Object.keys(after)])].sort().map(key => [key, (after[key] || 0) - (before[key] || 0)]));
report.comparison = { baseline: path.join(baselineDir, 'measurement-summary.json'), totalDelta: report.totalQuestions - baseline.totalQuestions,
    causes: delta(baseline.totals, report.totals), screens: byScreen.map(screen => { const old = oldScreens.get(screen.page);
        if (!old) throw new Error('Screen missing from baseline: ' + screen.page);
        return { page: screen.page, before: old.questions, after: screen.questions, delta: screen.questions - old.questions,
            causes: delta(old.causes, screen.causes) }; }) };
if (baseline.byScreen.length !== byScreen.length || Object.values(report.totals).reduce((a, b) => a + b, 0) !== report.totalQuestions) throw new Error('Counts do not reconcile');
fs.writeFileSync(path.join(scratch, 'measurement-summary.json'), JSON.stringify(report, null, 2) + '\n');
console.log(JSON.stringify(report, null, 2));
if (generation.screens !== 27 || generation.failed) process.exitCode = 1;
