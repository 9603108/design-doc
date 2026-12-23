"""ダイアログの message 引数の C# 式から、出うる文面をすべて取り出す。

WHY: 文面は変数(検査結果の ErrorMessage)、+ の連結、共通クラスのメソッドの戻り、配列の foreach で渡るため、
リテラルと定数だけを読むと 6章メッセージ一覧が欠ける。1呼出しから複数の文面が出るので一覧で返す。
接続: _maui_design_facts.alert_messages と _maui_service_calls.prompt_calls が、読めない文面に使う。
呼出先は _maui_service_calls の _mask・_texts・_span・_methods・_args と extract_maui_draft.match_bracket。
型は正規表現で読む近似で、解決できない部分(ex.Message などの実行時の値)は飛ばす。
"""
import json
import re

from _maui_service_calls import _args, _mask, _methods, _span, _texts
from extract_maui_draft import match_bracket

# 変数・メソッドを辿る段数の上限(式の分解は数えない)
MAX_DEPTH = 6
LITERAL_RE = re.compile(r'\$?@?\$?"(?:\\.|""|[^"\\])*"')
CALL_RE = re.compile(r"(?:(\w+)\s*\.\s*)?(\w+)\s*\((.*)\)", re.S)
RESULT_RE = re.compile(r"\bnew\s+\w*Result\s*\(")
# WHY: 例外の内容は実行時の値なので、捨てずにこの表記で6章に残す
EXCEPTION_TEXT = "（例外の内容）"
EXCEPTION_RE = re.compile(r"\b(?:ex|e|exception|\w+Ex|\w+Exception)\s*[!?]?\.\s*(?:Message\b|ToString\(\))")


def _unique(values):
    return list(dict.fromkeys(v for v in values if v and v.strip()))


def _until(text, pos, stops):
    """text[pos:] の、括弧の外にある最初の stops の手前まで。"""
    code, depth = _mask(text, True), 0
    for i in range(pos, len(code)):
        if code[i] in "([{":
            depth += 1
        elif code[i] in ")]}":
            if not depth:
                return text[pos:i].strip()
            depth -= 1
        elif not depth and code[i] in stops:
            return text[pos:i].strip()
    return text[pos:].strip()


def _top(expr):
    """括弧と文字列の外の位置だけを残した伏せ字(演算子を探すため)。"""
    out, depth = [], 0
    for char in _mask(expr, True):
        if char in ")]}":
            depth -= 1
        out.append(char if depth == 0 else " ")
        if char in "([{":
            depth += 1
    return "".join(out)


def _split(expr, operator):
    top, parts, last = _top(expr), [], 0
    for hit in re.finditer(operator, top):
        parts.append(expr[last:hit.start()].strip())
        last = hit.end()
    return parts + [expr[last:].strip()]


def _literal(raw):
    verbatim = "@" in raw[:3]
    body = raw[raw.index('"') + 1:-1]
    if verbatim:
        return body.replace('""', '"')
    try:
        return json.loads(f'"{body}"')
    except json.JSONDecodeError:
        return body


def _constant(owner, name, types):
    """型 owner の const string name の値。無ければ None。"""
    for d in types.get(owner, []):
        const = re.search(rf"\bconst\s+string\s+{name}\s*=\s*({LITERAL_RE.pattern})", _texts(d["unit"])[0])
        if const:
            return _literal(const[1])
    return None


def _definitions(owner, name, ctx):
    """owner.name のメソッドの本体の一覧。自クラスで Services に無ければ呼出元のファイルから探す。"""
    types, cls, source = ctx
    found = [_span(_texts(u)[0], u, m) for u, m in _methods(types, owner, name)]
    if found or owner != cls:
        return found
    code = _mask(source, True)
    head = re.compile(rf"(?m)^[ \t]*(?:(?:public|private|protected|internal|static|async|override|virtual)\s+)+"
                      rf"[\w<>\[\]?,() .]+?\s+{name}\s*\(")
    for hit in head.finditer(code):
        close = match_bracket(code, hit.end() - 1)
        tail = re.compile(r"\s*(\{|=>)").match(code, close + 1)
        if not tail:
            continue
        if tail[1] == "{":
            end = match_bracket(code, tail.end() - 1) + 1
        else:
            end = tail.end() + len(_until(source[tail.end():], 0, ";")) + 2
        found.append(source[hit.start():end])
    return found


def _returns(body):
    """メソッドの戻りの式。式形式は => の後ろ、ブロックは全 return。"""
    code = _mask(body, True)
    open_pos = code.find("(")
    arrow = re.compile(r"\s*=>").match(code, match_bracket(code, open_pos) + 1)
    if arrow:
        return [_until(body, arrow.end(), ";")]
    return [_until(body, hit.end(), ";") for hit in re.finditer(r"\breturn\b(?!\s*;)", code)]


def _result_messages(body, cls, ctx, depth, seen):
    """body が作る …Result の第1引数と ErrorMessage: の値。"""
    code, out = _mask(body, True), []
    for hit in RESULT_RE.finditer(code):
        for index, arg in enumerate(_args(body, code, hit.end() - 1)):
            named = re.match(r"(?:ErrorMessage|Message)\s*:\s*", arg)
            # WHY: CheckResult(IsValid, Messages.X, Field) のように文面が第1引数でない型がある
            if named or index == 0 or re.fullmatch(r"(?:\w+\.)*Messages\.\w+", arg.strip()):
                out += _resolve(arg[named.end():] if named else arg, body, cls, ctx, depth, seen)
    # 別のメソッドの戻りをそのまま返す場合は、その先の Result も読む
    for expr in _returns(body):
        call = CALL_RE.fullmatch(re.sub(r"^await\s+", "", expr))
        if call:
            out += _from_producer(call, cls, ctx, depth + 1, seen)
        elif re.fullmatch(r"\w+", expr):
            out += _from_variable(expr, body, code, cls, ctx, depth, seen)
    return out


def _from_variable(name, body, code, cls, ctx, depth, seen):
    """return する変数の作り元(代入した呼出し、out var で受けた呼出し)の Result を辿る。_result_messages が呼ぶ。"""
    out, calls = [], []
    for hit in re.finditer(rf"(?<![\w.]){name}\s*=(?![=>])\s*(?:await\s+)?", code):
        calls.append(CALL_RE.fullmatch(_until(body, hit.end(), ";")))
    for hit in re.finditer(rf"\bout\s+(?:var|\w+)\s+{name}\b", code):
        # out を受ける呼出しは、hit より前で開き、hit の後で閉じる最後の呼出し
        for head in reversed(list(re.finditer(r"(?:(\w+)\s*\.\s*)?(\w+)\s*\(", code[:hit.start()]))):
            if match_bracket(code, head.end() - 1) > hit.start():
                calls.append(head)
                break
    for call in calls:
        if call:
            out += _from_producer(call, cls, ctx, depth + 1, seen)
    return out


def _from_producer(call, cls, ctx, depth, seen):
    owner, name = call[1] or cls, call[2]
    if depth > MAX_DEPTH or ("result", owner, name) in seen:
        return []
    seen = seen | {("result", owner, name)}
    return [text for body in _definitions(owner, name, ctx)
            for text in _result_messages(body, owner, ctx, depth, seen)]


def _variable(name, body, cls, ctx, depth, seen):
    """ローカル変数の代入元(代入・タプル分解・foreach)をすべて解決する。"""
    out, code = [], _mask(body, True)
    for hit in re.finditer(rf"(?<![\w.]){name}\s*=(?![=>])", code):
        out += _resolve(_until(body, hit.end(), ";"), body, cls, ctx, depth, seen)
    for hit in re.finditer(r"\bvar\s*\(([^)]*)\)\s*=", code):
        names = [n.strip() for n in hit[1].split(",")]
        if name in names:
            out += _resolve(_until(body, hit.end(), ";"), body, cls, ctx, depth, seen, names.index(name))
    for hit in re.finditer(rf"\bforeach\s*\(\s*[\w<>?]+\s+{name}\s+in\s+", code):
        out += _resolve(_until(body, hit.end(), ""), body, cls, ctx, depth, seen)
    return out


def _resolve(expr, body, cls, ctx, depth, seen, pick=None):
    """expr の文面の一覧。pick はタプルの何番目を読むか。"""
    expr = re.sub(r"^(?:await\s+|message\s*:\s*)", "", expr.strip()).rstrip("!").strip()
    if not expr or depth > MAX_DEPTH:
        return []

    def again(value, keep=pick):
        return _resolve(value, body, cls, ctx, depth, seen, keep)

    switch = re.search(r"\bswitch\s*(\{)", _top(expr))
    if switch:
        code = _mask(expr, True)
        out = []
        for arm in _args(expr, code, switch.start(1)):
            parts = _split(arm, r"=>")
            if len(parts) == 2:
                out += again(parts[1])
        return _unique(out)
    if expr.startswith("(") and match_bracket(_mask(expr, True), 0) == len(expr) - 1:
        items = _args(expr, _mask(expr, True), 0)
        if pick is not None and len(items) > pick:
            return again(items[pick], None)
        return again(items[0]) if len(items) == 1 else []
    parts = _split(expr, r"\?\?")
    if len(parts) > 1:
        return _unique(t for part in parts for t in again(part))
    top = _top(expr)
    question = re.search(r"\?(?![.\[])", top)
    if question:
        colon = top.find(":", question.end())
        if colon >= 0:
            return _unique(again(expr[question.end():colon]) + again(expr[colon + 1:]))
    parts = _split(expr, r"\+")
    if len(parts) > 1:
        # 改行などの空白だけのリテラルも連結には要るので、ここでは捨てずに読む
        values = [[""] if part == "string.Empty" else
                  [_literal(part)] if LITERAL_RE.fullmatch(part) and not part.startswith("$") else again(part)
                  for part in parts]
        if all(len(v) == 1 for v in values):
            return _unique(["".join(v[0] for v in values)])
        return _unique(t for v in values for t in v)
    if LITERAL_RE.fullmatch(expr):
        text = _literal(expr)
        if expr.startswith("$"):
            text = re.sub(r"\{\s*" + EXCEPTION_RE.pattern + r"\s*\}", EXCEPTION_TEXT, text)
            # 補間の穴が同じ型の定数なら値にする。実行時の値は {名前} を残す
            text = re.sub(r"\{(\w+)\}", lambda hole: _constant(cls, hole[1], ctx[0]) or hole[0], text)
        return _unique([text])
    array = re.match(r"new\s*(?:string\s*)?\[\s*\]\s*(\{)", expr)
    if array:
        return _unique(t for item in _args(expr, _mask(expr, True), array.start(1)) for t in again(item))
    types = ctx[0]
    if EXCEPTION_RE.fullmatch(expr):
        return [EXCEPTION_TEXT]
    member = re.fullmatch(r"(\w+)\s*[!?]?\.\s*(\w*Message)", expr)
    if member and member[1] not in types:
        out = []
        for hit in re.finditer(rf"(?<![\w.]){member[1]}\s*=(?![=>])\s*(?:await\s+)?", _mask(body, True)):
            call = CALL_RE.fullmatch(_until(body, hit.end(), ";"))
            if call:
                out += _from_producer(call, cls, ctx, depth + 1, seen)
        return _unique(out)
    # Rules.Messages.X のような修飾は、直前の型名と名前だけを見る
    name = re.fullmatch(r"(?:(?:\w+\s*\.\s*)*(\w+)\s*\.\s*)?(\w+)", expr)
    if name:
        constant = _constant(name[1] or cls, name[2], types)
        if constant is not None:
            return _unique([constant])
        if name[1] or ("var", name[2]) in seen:
            return []
        return _unique(_variable(name[2], body, cls, ctx, depth + 1, seen | {("var", name[2])}))
    call = CALL_RE.fullmatch(expr)
    if call and call[1] == "string" and call[2] == "Format":
        items = _args(expr, _mask(expr, True), expr.index("("))

        def filled(hole):
            value = items[int(hole[1]) + 1] if int(hole[1]) + 1 < len(items) else ""
            return "（日付）" if "Date" in value else "（値）"

        return _unique(re.sub(r"\{(\d+)[^{}]*\}", filled, t) for t in again(items[0], None)) if items else []
    if call:
        owner, method = call[1] or cls, call[2]
        if ("call", owner, method) in seen:
            return []
        seen = seen | {("call", owner, method)}
        return _unique(text for inner in _definitions(owner, method, ctx) for value in _returns(inner)
                       for text in _resolve(value, inner, owner, ctx, depth + 1, seen, pick))
    return []


def message_texts(expr, body, types, cls, source=""):
    """message の式 expr から出うる文面の一覧(重複なし・出現順)。1件も読めなければ空。

    body は呼出しを含むメソッドの本文(コメント除去済み)、types は _types(Services の units)、
    cls は呼出元のクラス名、source は呼出元ファイルの本文(同じファイル内のメソッドを引くため)。
    """
    return _unique(_resolve(expr, body, cls, (types, cls, source), 0, frozenset()))
