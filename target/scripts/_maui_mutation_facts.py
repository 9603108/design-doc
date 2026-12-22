"""送信より前に、引き継いだデータや入力を書き換える呼び出しを探す。

接続: _maui_error_facts.Errors が catch の「入力・再操作」を決めるときに呼ぶ。見つかれば機械で「残る・できる」にしない。
"""
import re

from extract_maui_draft import find_methods, load_cs_units
from _maui_flow_facts import UPLOAD, method_lines

# 型名.メソッド(…_フィールド…) の形の呼び出し
CALL = re.compile(r"(?<![\w.])([A-Z]\w+)\.([A-Z]\w+)\s*\(([^;]*)")
# 要素のプロパティへの代入(row.Value = / list[i].Value -= )。オブジェクト初期化子は「.」が無いので当たらない
WRITE = re.compile(r"^\s*\w+(?:\[[^\]]*\])?\.[A-Z]\w*\s*[-+]?=(?!=)", re.M)
OWN = re.compile(r"(?<![\w.])([A-Z]\w*)\s*\(")


def _writes(root, type_name, method_name):
    files = [f for f in (root / "Services", root / "Models") if (f / f"{type_name}.cs").is_file()]
    if not files:
        return False
    units = load_cs_units([str(files[0] / f"{type_name}.cs")])
    bodies, names, seen = [], [method_name], set()
    while names:
        name = names.pop()
        if name in seen:
            continue
        seen.add(name)
        for hit in find_methods(units, name):
            body = "\n".join(method_lines(*hit))
            bodies.append(body)
            names += OWN.findall(body)
    return bool(WRITE.search("\n".join(bodies)))


def mutations(root, units, path, line):
    """line を含むメソッドが送信より前に行う書き換えの呼び出し。戻りは (行番号, 文) の並び。"""
    for unit in units:
        if unit["path"] != path:
            continue
        for method in unit["methods"]:
            lines = method_lines(unit, method)
            if not method["line"] <= line < method["line"] + len(lines):
                continue
            upload = next((n for n, text in enumerate(lines) if UPLOAD.search(text)), None)
            if upload is None:
                return []
            return [(method["line"] + n, text.strip()) for n, text in enumerate(lines[:upload])
                    if any(re.search(r"(?<![\w.])_\w+", args) and _writes(root, owner, name)
                           for owner, name, args in CALL.findall(text))]
    return []
