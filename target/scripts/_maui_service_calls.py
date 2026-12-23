"""ViewModel から Services を経由する送受信と、共通部品が出すメッセージを拾う。

WHY: 通信と確認メッセージは ViewModel に直接は書かれず Services の中にあるため、ViewModel だけの走査では落ちる。
接続: 呼出元は設計書の下書きを作る側。units は extract_maui_draft.load_cs_units() の戻り(ViewModel 側)。
呼出先は extract_maui_draft の load_cs_units・find_methods・body_end・match_bracket。標準ライブラリのみ。
型は正規表現で読む近似で、画面名・クラス名は決め打ちしない(IDialogService などの境界の型名だけを使う)。
"""
import json
import re
from pathlib import Path

from extract_maui_draft import body_end, find_methods, load_cs_units, match_bracket

# コメントと文字列を1回で切り分ける。WHY: 文字列の中の // や { をコードと読まないため
TOKEN_RE = re.compile(r'(?P<str>\$?@\$?"(?:""|[^"])*"|\$?"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])+\')'
                      r'|(?P<com>//[^\n]*|/\*.*?\*/)', re.S)
TYPE_RE = re.compile(r"\b(static\s+(?:partial\s+)?)?(?:class|record)\s+(\w+)(?:<[^>{]*>)?(?:\([^)]*\))?\s*(:[^{]*)?\{")
FIELD_RE = re.compile(r"\bprivate\s+readonly\s+(\w+)\??\s+(_\w+)\s*[;=]")
TRANSFER_RE = re.compile(r"\b(\w+)\s*[?!]?\.\s*(Download|Upload)Async\s*\(")
# 同じクラス内の呼出し。前に . がある名前は他の型の呼出しなので、this. 以外は除く
LOCAL_CALL_RE = re.compile(r"(?:\bthis\s*\.\s*|(?<![.\w]))(\w+)\s*(?:<[^<>()]*>)?\(")
# 通信の境界の型と、対象から外すサービス(その経路は呼出元側が別に拾う)
TRANSPORT = "IFtpTransport"
SKIP_SERVICES = {"IFtpService"}
DIALOG = "IDialogService"


def _mask(src, strings):
    """コメント(strings=True なら文字列の中身も)を空白にする。長さと改行は変えない(位置と行番号を保つ)。"""
    def blank(m):
        if m.group("com") or strings:
            return re.sub(r"[^\n]", " ", m.group(0))
        return m.group(0)
    return TOKEN_RE.sub(blank, src)


def _texts(unit):
    """unit の (コメントを除いた本文, コメントと文字列を除いた本文)。"""
    src = "\n".join(unit["lines"])
    return _mask(src, False), _mask(src, True)


def _line_of(text, pos):
    return text.count("\n", 0, pos) + 1


def _span(text, unit, m):
    """メソッド m の本体(宣言の行から body_end まで)の、text の中の文字列。"""
    return "\n".join(text.split("\n")[m["line"] - 1:body_end(unit, m)])


def _types(units):
    """型名から、宣言の一覧 {unit, start, end(行), static, bases} を作る。partial は複数になる。"""
    out = {}
    for u in units:
        _, code = _texts(u)
        for t in TYPE_RE.finditer(code):
            close = match_bracket(code, t.end() - 1)
            out.setdefault(t.group(2), []).append({
                "unit": u, "start": _line_of(code, t.start()),
                "end": _line_of(code, close if close >= 0 else len(code) - 1),
                "static": bool(t.group(1)),
                "bases": re.findall(r"\w+", re.sub(r"<[^<>]*>", "", (t.group(3) or "").split(" where ")[0]))})
    return out


def _methods(types, cls, name):
    """型 cls の中(宣言の行の範囲)にある name という名前のメソッド。"""
    return [(u, m) for d in types.get(cls, []) for u, m in find_methods([d["unit"]], name)
            if d["start"] <= m["line"] <= d["end"]]


def _service_units(services_dir):
    return load_cs_units(sorted(Path(services_dir).rglob("*.cs")))


def _reach(types, cls, name):
    """cls.name から同じクラス内の呼出しを辿り、到達する IFtpTransport の送受信の向きの集合を返す。"""
    receivers = set()
    for d in types.get(cls, []):
        _, code = _texts(d["unit"])
        receivers |= set(re.findall(rf"\b{TRANSPORT}\??\s+(\w+)", code))
        # var で受ける生成は、ファクトリの Create() の戻りとみなす
        factories = re.findall(rf"\b{TRANSPORT}Factory\??\s+(\w+)", code)
        for f in factories:
            receivers |= set(re.findall(rf"\bvar\s+(\w+)\s*=\s*{f}\s*\.\s*Create\s*\(", code))
    found, seen, todo = set(), set(), [name]
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for u, m in _methods(types, cls, n):
            body = _span(_texts(u)[1], u, m)
            found |= {d.lower() for r, d in TRANSFER_RE.findall(body) if r in receivers}
            todo += LOCAL_CALL_RE.findall(body)
    return found


def _record(unit, line, service):
    """呼出し位置の共通の形。method は呼出しを含む ViewModel 側のメソッド名。"""
    encl = [m for m in unit["methods"] if m["line"] <= line <= body_end(unit, m)]
    method = max(encl, key=lambda m: m["line"])["name"] if encl else ""
    return {"file": unit["file"], "line": line, "method": method, "service": service,
            "src": [{"file": unit["file"], "line_start": line, "line_end": line}]}


def transfer_calls(units, services_dir):
    """ViewModel のサービスのフィールド経由で、FTP の送受信に達する呼出しを返す。

    戻り値: [{file, line, method, service("型.メソッド"), kind: download|upload|both, src}]。
    """
    types = _types(_service_units(services_dir))
    # partial class はフィールドの宣言と呼出しが別ファイルになるので、クラス名で合わせる
    by_class = {}
    for u in units:
        code = _texts(u)[1]
        for c in TYPE_RE.finditer(code):
            by_class.setdefault(c.group(2), {}).update({f: t for t, f in FIELD_RE.findall(code)})
    out, cache = [], {}
    for u in units:
        code = _texts(u)[1]
        fields = {}
        for c in TYPE_RE.finditer(code):
            fields.update(by_class[c.group(2)])
        for field, type_name in fields.items():
            if type_name in SKIP_SERVICES:
                continue
            impls = [n for n, ds in types.items() if n == type_name or any(type_name in d["bases"] for d in ds)]
            for c in re.finditer(rf"(?<![\w.]){field}\s*[?!]?\.\s*(\w+)\s*(?:<[^<>()]*>)?\(", code):
                name = c.group(1)
                kinds = set()
                for impl in impls:
                    if (impl, name) not in cache:
                        cache[impl, name] = _reach(types, impl, name)
                    kinds |= cache[impl, name]
                if kinds:
                    rec = _record(u, _line_of(code, c.start()), f"{type_name}.{name}")
                    rec["kind"] = "both" if len(kinds) == 2 else kinds.pop()
                    out.append(rec)
    return sorted(out, key=lambda r: (r["file"], r["line"]))


def _args(text, code, open_pos):
    """code[open_pos] の ( の引数を、text 側の文字列で返す。"""
    close = match_bracket(code, open_pos)
    if close < 0:
        return []
    out, depth, last = [], 0, open_pos + 1
    for i in range(open_pos + 1, close):
        if code[i] in "([{":
            depth += 1
        elif code[i] in ")]}":
            depth -= 1
        elif code[i] == "," and depth == 0:
            out.append(text[last:i].strip())
            last = i + 1
    out.append(text[last:close].strip())
    return [a for a in out if a]


def _params(body):
    """メソッド宣言の引数の (型, 名前) の一覧。body はコメントと文字列を除いた本体。"""
    p = body.find("(")
    if p < 0:
        return []
    out = []
    for a in _args(body, body, p):
        words = a.split("=")[0].split()
        if len(words) >= 2:
            out.append((" ".join(words[:-1]), words[-1]))
    return out


def _resolve(expr, env, types, cls, depth=0):
    """文字列の式 expr を読む。(文面, None) か (None, 読めない理由)。

    env は式の中の名前 -> 呼出元で渡された式。読むのは、文字列定数・const・ローカル変数の代入・
    switch 式の該当分岐・同じクラスの式形式メソッドだけ。
    """
    expr = expr.strip()
    lit = re.fullmatch(r'@?"((?:\\.|""|[^"\\])*)"', expr)
    if lit:
        try:
            # \n などの C# のエスケープは alert_messages と同じ形に戻す(同じ文面が2行に割れないように)
            return json.loads(f'"{lit.group(1)}"'), None
        except json.JSONDecodeError:
            return lit.group(1).replace('\\"', '"'), None
    if depth > 6:
        return None, f"参照が深すぎて読めない: {expr}"
    if expr in env:
        value, inner = env[expr]
        return _resolve(value, inner, types, cls, depth + 1)
    name = expr.split(".")[-1]
    if re.fullmatch(r"(?:\w+\.)?\w+", expr):
        owner = expr.split(".")[0] if "." in expr else cls
        for d in types.get(owner, []):
            text = _texts(d["unit"])[0]
            c = re.search(rf'\bconst\s+string\s+{name}\s*=\s*(@?"(?:\\.|""|[^"\\])*")\s*;', text)
            if c:
                return _resolve(c.group(1), {}, types, owner, depth + 1)
    call = re.fullmatch(r"(\w+)\s*\((.*)\)", expr, re.S)
    if call:
        for u, m in _methods(types, cls, call.group(1)):
            text, code = _texts(u)
            body, bcode = _span(text, u, m), _span(code, u, m)
            names = [n for _, n in _params(bcode)]
            values = _args(expr, _mask(expr, True), expr.find("("))
            inner = {n: (v, env) for n, v in zip(names, values)}
            arrow = re.search(r"\)\s*=>\s*", bcode)
            sw = re.search(r"\b(\w+)\s+switch\s*\{", bcode)
            if sw:
                actual = sw.group(1)
                scope = inner
                while actual in scope:
                    actual, scope = scope[actual]
                close = match_bracket(bcode, sw.end() - 1)
                for arm in _args("(" + body[sw.end():close] + ")", "(" + bcode[sw.end():close] + ")", 0):
                    key, _, value = arm.partition("=>")
                    if key.strip() == actual:
                        return _resolve(value, inner, types, cls, depth + 1)
                return None, f"switch の該当分岐が決まらない: {actual}"
            if arrow:
                return _resolve(body[arrow.end():].split(";")[0], inner, types, cls, depth + 1)
    return None, f"式が読めない: {expr}"


def _message_index(units, show):
    """IDialogService の宣言から、show の引数のうち message の位置を返す。無ければ None。"""
    for d in _types_interface(units, DIALOG):
        m = re.search(rf"\b{show}\s*\(([^)]*)\)", d)
        if m:
            names = [p.split("=")[0].split()[-1] for p in m.group(1).split(",") if p.split()]
            return names.index("message") if "message" in names else None
    return None


def _types_interface(units, name):
    """interface name の本体の文字列の一覧。"""
    out = []
    for u in units:
        code = _texts(u)[1]
        for m in re.finditer(rf"\binterface\s+{name}\b[^{{]*\{{", code):
            out.append(code[m.end():match_bracket(code, m.end() - 1)])
    return out


def prompt_calls(units, services_dir):
    """Services の static クラスを通して出すメッセージの、ViewModel 側の呼出し位置と文面を返す。

    戻り値: [{file, line, method, service("型.メソッド"), text, why, src}]。文面が読めなければ text は None で why に理由。
    中の Show*Async が複数あれば、呼出し位置ごとにその数だけ返す。拡張メソッド(this IDialogService)は
    ダイアログのフィールドから呼ぶ形を拾う。中の呼出しが別の拡張メソッドなら、その中の呼出しまで展開する。
    """
    # WHY: _maui_message_texts はこのモジュールを読むので、循環 import を避けて関数内で読む
    from _maui_message_texts import message_texts

    service_units = _service_units(services_dir)
    types = _types(service_units)
    prompts = []
    for cls, decls in types.items():
        if not any(d["static"] for d in decls):
            continue
        for d in decls:
            u = d["unit"]
            text, code = _texts(u)
            for m in u["methods"]:
                if not d["start"] <= m["line"] <= d["end"]:
                    continue
                body, bcode = _span(text, u, m), _span(code, u, m)
                params = _params(bcode)
                dialog = next((i for i, (t, _) in enumerate(params) if t.split()[-1].rstrip("?") == DIALOG), None)
                if dialog is None:
                    continue
                shows = []
                for s in re.finditer(rf"\b{params[dialog][1]}\s*\.\s*(Show\w*Async)\s*\(", bcode):
                    shows.append((s.group(1), _args(body, bcode, s.end() - 1)))
                if shows:
                    local = {k: v for k, v in re.findall(r"\b(?:var|string)\s+(\w+)\s*=\s*([^;]+);", body)}
                    prompts.append((cls, m["name"], params, "this " in params[dialog][0], shows, local, body, text))
    extensions = {p[1]: p for p in prompts if p[3]}

    def expand(prompt, env, seen):
        """prompt の中の呼出しを (呼出し名, 引数, scope, cls, body, source) に展開する。委譲先の拡張は中へ辿る。"""
        cls, name, _, _, shows, local, body, source = prompt
        for show, args in shows:
            scope = dict(env)
            scope.update({k: (v, env if v.strip() not in local else scope) for k, v in local.items()})
            inner = extensions.get(show)
            if _message_index(service_units, show) is None and inner and show not in seen:
                passed = {n: (v, scope) for (_, n), v in zip(inner[2][1:], args)}
                yield from expand(inner, passed, seen | {name})
            else:
                yield show, args, scope, cls, body, source

    out = []
    for u in units:
        text, code = _texts(u)
        dialogs = re.findall(rf"\b{DIALOG}\??\s+(\w+)", code)
        for prompt in prompts:
            cls, name, params, extension = prompt[:4]
            heads = [(rf"(?<![\w.]){cls}\s*\.\s*{name}\s*\(", params)]
            if extension and dialogs:
                heads.append((rf"(?<![\w.])(?:{'|'.join(dialogs)})\s*\.\s*{name}\s*\(", params[1:]))
            for pattern, names in heads:
                for c in re.finditer(pattern, code):
                    env = {n: (v, {}) for (_, n), v in zip(names, _args(text, code, c.end() - 1))}
                    for show, args, scope, owner, body, source in expand(prompt, env, set()):
                        i = _message_index(service_units, show)
                        if i is None or i >= len(args):
                            values, why = [], f"{show} の message の引数が特定できない"
                        else:
                            value, why = _resolve(args[i], scope, types, owner)
                            # 1つに決まらない式(分岐・配列の foreach・連結)は、出うる文面を全部取る
                            values = [value] if value is not None else message_texts(args[i], body, types, owner, source)
                        for value in values or [None]:
                            rec = _record(u, _line_of(code, c.start()), f"{cls}.{name}")
                            rec.update({"text": value, "why": None if value is not None else why})
                            # 別々の分岐が同じ文面を出すと同じ行が重なるので、1件にまとめる
                            if rec not in out:
                                out.append(rec)
    return sorted(out, key=lambda r: (r["file"], r["line"]))
