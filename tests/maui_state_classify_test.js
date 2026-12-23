'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');
const assert = require('node:assert/strict');
const os = require('node:os');
// 入力は maui_review_test に一時置き場へ作らせる(その出力の measurement-summary.json を読む)
const base = fs.mkdtempSync(path.join(os.tmpdir(), 'maui-classify-'));
process.on('exit', () => fs.rmSync(base, { recursive: true, force: true }));
const measured = spawnSync(process.execPath, [path.join(__dirname, 'maui_review_test.js'), base],
  { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 });
assert.equal(measured.status, 0, measured.stderr);
const summary = JSON.parse(fs.readFileSync(path.join(base, 'measurement-summary.json')));
const python = String.raw`
import sys,json,xml.parsers.expat
page=sys.argv[1]
p=xml.parsers.expat.ParserCreate(namespace_separator=' ')
stack=[]; nodes=[]
def start(tag,attrs):
 n={'tag':tag.split(' ')[-1], 'full':tag,'attrs':attrs,'line':p.CurrentLineNumber,'parent':stack[-1] if stack else None}
 stack.append(n);nodes.append(n)
p.StartElementHandler=start
p.EndElementHandler=lambda tag: stack.pop()
with open(page,'rb') as f:p.ParseFile(f)
def classify(q):
 source=q['evidence']['src'][0]; n=next((x for x in nodes if x['line']==source['line_start']),None)
 if n is None:return ['missing']
 key={'初期表示時の活性':'IsEnabled','初期表示時の表示':'IsVisible','初期表示時の値':'Text'}[q['question']]
 tags=[];cur=n
 while cur:
  a=cur['attrs']; prefix='element' if cur is n else 'ancestor'
  if key in a:tags.append(prefix+(':binding' if a[key].startswith('{') else ':literal'))
  if a.get('Style'):tags.append(prefix+':explicit_style')
  if cur['full'].startswith(('clr-namespace:','using:')):tags.append(prefix+':custom')
  cur=cur['parent']
 if any(x['tag']=='ResourceDictionary' and x['attrs'].get('Source') for x in nodes):tags.append('page:external_dictionary')
 if any(x['tag']=='Style' and not x['attrs'].get('http://schemas.microsoft.com/winfx/2009/xaml Key') for x in nodes):tags.append('page:implicit_style')
 return sorted(set(tags)) or ['no_local_indicators']
data=json.load(sys.stdin)
print(json.dumps([classify(q) for q in data],ensure_ascii=False))
`;
const totals = {}, indicators = {}, examples = {};
for (const screen of summary.byScreen) {
  const data = JSON.parse(fs.readFileSync(screen.unresolvedPath)).questions.filter(q =>
    ['初期表示時の活性', '初期表示時の表示', '初期表示時の値'].includes(q.question));
  const out = spawnSync('python3', ['-c', python, screen.page], {input: JSON.stringify(data), encoding:'utf8'});
  assert.equal(out.status, 0, out.stderr);
  const labels = JSON.parse(out.stdout);
  data.forEach((q,i) => {
    totals[q.question] = (totals[q.question] || 0) + 1;
    for (const label of labels[i]) {
      const k = q.question + '|' + label;
      indicators[k] = (indicators[k] || 0) + 1;
      examples[k] ||= {page: screen.page, field: q.field, src: q.evidence.src, binding: q.evidence.binding};
    }
  });
}
// 件数は入力のソースと抽出の改善で変わるので固定しない。計測の集計と、ここで分類した件数が合うことを見る
for (const question of ['初期表示時の活性', '初期表示時の表示', '初期表示時の値']) assert.equal(totals[question], summary.totals[question], question);
console.log(JSON.stringify({totals, indicators, examples}, null, 2));
