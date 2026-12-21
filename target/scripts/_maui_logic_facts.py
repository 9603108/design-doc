"""画面が使う Services の計算・共通処理、入力検査の箇所、発行元の操作を C# から機械で拾う。

接続: compose_maui_design.py の main が呼ぶ。式・内容・対象項目の解釈はここではせず、確認項目にする。
"""
import re
from hashlib import sha256
from pathlib import Path

from extract_maui_draft import load_cs_units
from _maui_design_facts import CSHARP_STRING, code_without_comments, ref

CONSTANT = r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"


def _end(unit, method):
    """メソッドの最後の行。括弧の対応で決める。

    WHY: _maui_design_facts.implementation_end は次のメソッドの行で切るため、中にローカル関数を持つ検査が1行になる。
    """
    start = method["line"] - 1
    text = _code_only(code_without_comments("\n".join(unit["lines"][start:])))
    depth, braces, arrow = 0, 0, False
    for token in re.finditer(r"'(?:[^'\\]|\\.)*'|=>|[(){};]", text):
        value = token[0]
        if value in "({":
            depth += 1
            braces += value == "{"
        elif value in ")}":
            depth -= 1
            if value == "}" and depth == 0 and not arrow:
                return start + text.count("\n", 0, token.start()) + 1
        elif value == "=>":
            arrow |= depth == 0 and not braces
        elif value == ";" and depth == 0 and (arrow or not braces):
            return start + text.count("\n", 0, token.start()) + 1
    return method["line"]


def _text(unit, method):
    """メソッドの行(コメントは空白)。行番号は method["line"] から数える。"""
    return code_without_comments("\n".join(unit["lines"][method["line"] - 1:_end(unit, method)]))


def _code_only(text):
    return re.sub(CSHARP_STRING, '""', text)


def called_services(source_files, page, hashes):
    """画面の .cs が呼ぶ Services の static クラスのメソッド(非同期の画面操作は除く)を、呼出し順に返す。"""
    services = Path(page).parent.parent / "Services"
    units, found = {}, {}
    for source in source_files:
        if not source.lower().endswith(".cs"):
            continue
        text = code_without_comments(Path(source).read_text(encoding="utf-8-sig"))
        for hit in re.finditer(r"\b([A-Z]\w*)\.([A-Z]\w*)\s*\(", text):
            owner, name = hit.groups()
            file = services / (owner + ".cs")
            if (owner, name) in found or not file.is_file():
                continue
            if owner not in units:
                data = file.read_bytes()
                if re.search(rf"\bstatic\s+(?:partial\s+)?class\s+{owner}\b", data.decode("utf-8-sig")):
                    hashes[str(file.resolve())] = sha256(data).hexdigest()
                    units[owner] = load_cs_units([str(file.resolve())])[0]
                else:
                    units[owner] = None
            unit = units[owner]
            method = unit and next((m for m in unit["methods"] if m["name"] == name), None)
            if not method:
                continue
            body = _text(unit, method)
            if re.search(r"\b(?:Task|ValueTask)\b", body.split("(", 1)[0]):
                continue
            code = _code_only(body)
            checks = "Messages." in code
            arithmetic = re.search(r"[\w)\]]\s+[*/%]\s+[\w(]|\+=|-=|\.Sum\(", code)
            found[(owner, name)] = {
                "owner": owner, "name": name, "unit": unit, "method": method,
                "kind": "check" if checks else "calculation" if arithmetic else "common",
                "src": ref(unit["path"], method["line"], _end(unit, method)),
            }
    return list(found.values())


def _condition(lines, index):
    """lines[index] を囲む一番近い if / else / case の条件と、その塊の終わりの行を返す。無ければ None。"""
    depth = 0
    for at in range(index - 1, -1, -1):
        for char in reversed(_code_only(lines[at])):
            if char == "}":
                depth += 1
            elif char == "{" and depth:
                depth -= 1
            elif char == "{":
                head = at
                while head >= 0 and lines[head].strip() in ("", "{"):
                    head -= 1
                first = head
                while first > 0 and not re.match(r"\s*(?:\}?\s*(?:else\s+)?if\b|else\b|catch\b|case\b|switch\b|try\b)", lines[first]) \
                        and lines[first].count(")") > lines[first].count("("):
                    first -= 1
                header = " ".join(line.strip() for line in lines[first:head + 1]).lstrip("{ }")
                if header.startswith("catch"):
                    return None
                if re.match(r"(?:else\s+)?if\b|else\b|case\b", header):
                    end, level = index, 1
                    while end + 1 < len(lines) and level:
                        end += 1
                        level += _code_only(lines[end]).count("{") - _code_only(lines[end]).count("}")
                    return header, end
    return None


def check_sites(source_files, services):
    """エラーメッセージを出して止める箇所。画面の .cs の警告の呼出しと、呼ばれる *Rules などの検査の戻り。"""
    targets = []
    for source in source_files:
        if source.lower().endswith(".cs"):
            unit = load_cs_units([source])[0]
            targets += [(unit, method, False) for method in unit["methods"]]
    targets += [(s["unit"], s["method"], True) for s in services if s["kind"] == "check"]
    alert = re.compile(rf"\b(?:ShowAlertAsync|ShowErrorAsync|ShowWarningAsync|DisplayAlert)\s*\(\s*"
                       rf"(?:{CSHARP_STRING}|[\w.]+)\s*,\s*({CSHARP_STRING}|{CONSTANT})\s*[,)]")
    rule = re.compile(r"\b((?:\w+\.)*Messages\.\w+)")
    sites, seen = [], set()
    for unit, method, is_rule in targets:
        lines = _text(unit, method).splitlines()
        for index, line in enumerate(lines):
            for hit in (rule if is_rule else alert).finditer(line):
                raw = hit.group(1)
                # 結果の文面を持ち回る呼出し(result.ErrorMessage)は、*Rules の側で数える
                if not raw.startswith('"') and "Messages." not in raw:
                    continue
                found = _condition(lines, index)
                if not found or not any(re.search(r"\breturn\b", text) for text in lines[index:found[1] + 1]):
                    continue
                number = method["line"] + index
                if (unit["path"], number) in seen:
                    continue
                seen.add((unit["path"], number))
                sites.append({"raw": raw, "file": unit["path"], "line": number, "condition": found[0],
                              "method": method["name"], "owner": Path(unit["path"]).stem, "rule": is_rule})
    return sites


def issuers(source_files, implementation, event_names):
    """(ファイル, 行) の発行元になる操作の名前を返す関数を作る。

    操作のハンドラの中か、ハンドラから同じ画面の中の呼出しを辿って届くメソッドなら、その操作の名前。
    """
    methods = []
    for source in source_files:
        if source.lower().endswith(".cs"):
            unit = load_cs_units([source])[0]
            methods += [(unit, m, _end(unit, m), _code_only(_text(unit, m))) for m in unit["methods"]]
    handlers = {(row["src"][0]["file"], row["src"][0]["line_start"]): event_names[code]
                for code, row in implementation.items() if code in event_names}

    def of(file, line):
        owner = Path(file).stem
        start = [(u, m) for u, m, end, _ in methods if u["path"] == file and m["line"] <= line <= end]
        queue = [(u["path"], m["line"], m["name"], "") for u, m in start]
        if not queue:
            here = load_cs_units([file])[0]
            queue = [(file, m["line"], m["name"], owner + ".") for m in here["methods"]
                     if m["line"] <= line <= _end(here, m)]
        names, visited = [], set()
        while queue:
            path, first, name, prefix = queue.pop(0)
            if (path, first) in visited:
                continue
            visited.add((path, first))
            if (path, first) in handlers:
                names.append(handlers[(path, first)])
                continue
            # 生成型のコマンド(FooCommand)経由の呼出しも、元のメソッド(FooAsync)への呼出しとして辿る
            call = re.compile(rf"(?<![\w]){re.escape(prefix)}(?:{re.escape(name)}\s*\(|{re.escape(name.removesuffix('Async'))}Command\b)")
            queue += [(u["path"], m["line"], m["name"], "") for u, m, _, code in methods
                      if (u["path"], m["line"]) != (path, first) and call.search(code.split("{", 1)[-1])]
        return "・".join(dict.fromkeys(names))

    return of
