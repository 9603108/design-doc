#!/usr/bin/env python3
"""MAUI 画面(XAML と C#)から Phase 1 の下書き JSON を作る。

目的: extract_react_draft.py と同じ形(events・db_operations・event_processes・unresolved)を MAUI 画面で出す。
意味: 項目のイベントとハンドラの対応、ハンドラから呼ぶ UploadThenDownloadAsync の流れ名を、
      ソースから機械的に決めるため。推測で埋めず、結べないものは unresolved に出す。
入力: --config <screen_config.json>(screen_name と source_files を読む)。出力: --out <JSON>。
終了コード: 0=未解決なし / 1=unresolved が1件以上(下書きは書く) / 2=入力不正。
接続: 呼出元は手動の実行。呼出先は同じフォルダの maui_xaml_scan.py(X_NAME・local_name・is_event_attr)と
      maui_cs_scan.py(scan_file)。標準ライブラリのみを使う。

対応規則(_MAUI.md の §1 と §2 に従う。この下書きは events の部分だけを書く)
1. 操作の単位: XAML のイベント属性・Command のバインド1つを、events の1行にする(x:Name の無い要素も、Command のバインド名からハンドラを結べれば1行にする)。初期表示(EV00)は除く。
2. 動作の語: Clicked・Tapped は『タップ』、ReturnCommand（Enter）は『Enter 押下』、x:Name の無い SwipeGestureRecognizer の Command は『スワイプ(上)』『スワイプ(下)』(Direction=Up・Down)、x:Name の無い TapGestureRecognizer の Command は『行タップ』(ACTION_BY_ATTR)。ほかのイベント属性は events に入れず unresolved に出す。スキャン・F キー押下は XAML のイベントからは出ないので、このスクリプトは作らない。
   Command の束ね: Button・TapGestureRecognizer の Command はタップ(親に x:Name がある場合)。ほかの Command(ActivateCommand など)は動作の語が決まらないので unresolved に出す。
3. 項目名と表示名: trigger の項目名は x:Name の値。x:Name が無い要素は xaml_items の決め方(スワイプは『親タグの上/下スワイプ』、行タップは『行』、ReturnCommand は親要素の x:Name か要素の種類)。ui_label は同じ要素の Text・Content・Title の値(無ければ空)。
4. 動作場所: ハンドラ本体(1段先まで)にある UploadThenDownloadAsync の呼出しが有れば『サーバー(ファイル連携)』、無ければ『端末アプリ』。端末ファイル・定義のみは、このスクリプトでは判定しない。
5. 初期表示(EV00): OnAppearing に結ぶ。画面の操作ではないので、動作は『初期表示』のまま。
6. 結べないもの: 動作の語が決まらない属性(x:Name の無い Button の Command・ActivateCommand・Direction が Up・Down 以外など)・Command の名前が読めない・ハンドラが .cs に無いものは、unresolved に『ソースで判断できなかった所』と理由を書く。events には入れない。
7. FTP 交換: 流れ名は db_operations に残すだけ。要求(st_)と応答(ed_)の対、結果送信(Up_)、db_operations の分け方は、このスクリプトは作らず、prompts/_MAUI.md の §2 に従って書く。
"""
import argparse
from contextvars import ContextVar
from hashlib import sha256
import json
from pathlib import Path
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from maui_cs_scan import first_arg, scan_file as cs_scan  # noqa: E402
from maui_xaml_scan import X_NAME, is_event_attr, local_name  # noqa: E402

# 画面と ViewModel の対応を表す XAML の属性（x:DataType）
X_DATA_TYPE = "{http://schemas.microsoft.com/winfx/2009/xaml}DataType"

# XAML のイベント属性から動作の語を選ぶ表。_MAUI.md §1 の3語のうち、XAML から出るのはタップだけ。ここに無い属性は unresolved に出す
# 追加分: xaml_items が x:Name の無い要素に付ける key(SwipeUp・SwipeDown・RowTap)も同じ表で引く
ACTION_BY_ATTR = {"Clicked": "タップ", "Tapped": "タップ", "ReturnCommand": "Enter 押下",
                  "SwipeUp": "スワイプ(上)", "SwipeDown": "スワイプ(下)", "RowTap": "行タップ"}
# SwipeGestureRecognizer の Direction から項目名に使う日本語を選ぶ表(Up・Down 以外は動作の語が決まらず unresolved に出る)
SWIPE_LABEL = {"Up": "上", "Down": "下"}
# x:Name を持たず、親の要素の x:Name を項目名にするジェスチャー要素
GESTURE_ELEMENTS = {"TapGestureRecognizer", "SwipeGestureRecognizer"}
# 初期表示(EV00)はこのハンドラ名に結ぶ
INIT_HANDLER = "OnAppearing"
COMMAND_ATTRS = {"Command", "ReturnCommand", "ActivateCommand"}
TAP_ELEMENTS = {"Button", "TapGestureRecognizer"}
# 操作のハンドラから FTP 呼出までたどる段数の上限（ハンドラ本体を0段目とする）
MAX_DEPTH = 4


_inputs = ContextVar("maui_inputs", default=None)


def read_input(path):
    path = Path(path).resolve()
    inputs = _inputs.get()
    if inputs is None:
        return path.read_bytes()
    if path not in inputs:
        inputs[path] = path.read_bytes()
    return inputs[path]


def read_lines(path):
    return read_input(path).decode("utf-8-sig").splitlines()


def command_name(value):
    """{Binding X} または {Binding Source=..., Path=X} の X を返す。読めなければ None。

    WHY: Path= を先に見る。Source={...} の中の語を名前と誤らないため。
    """
    m = re.search(r"Path=([A-Za-z_]\w*)", value) or re.search(r"Binding\s+([A-Za-z_]\w*)\b(?!\s*=)", value)
    return m.group(1) if m else None


def method_candidates(name):
    """Command の名前から探すメソッド名の候補。完全一致だけで照合する。末尾の Command を外した名も候補にする。

    WHY: 生成型のコマンドは Async を外した名で作られるため。
    """
    c = [name]
    if name.endswith("Command"):
        base = name[: -len("Command")]
        c += [base, base + "Async"]
    return c


def action_of(it):
    """操作属性 it の動作の語を返す。決められなければ None。呼出元: build_rows()。

    WHY: key(xaml_items が決める。スワイプ・行タップは Direction などを含む)を先に引く。x:Name 付きの要素は key が属性名のままなので従来と同じ結果になる。
    """
    if it["key"] in ACTION_BY_ATTR:
        return ACTION_BY_ATTR[it["key"]]
    if it["attr"] == "Command" and it["element"] in TAP_ELEMENTS:
        return "タップ"
    return None


def load_cs_units(paths):
    """C# の各ファイルを maui_cs_scan で読み、メソッドと UploadThenDownloadAsync 呼出を返す。

    呼出元: main()。呼出先: maui_cs_scan.scan_file()。
    """
    units = []
    for p in paths:
        info = cs_scan(p, os.path.basename(p))
        units.append({"file": os.path.basename(p), "path": p, "lines": read_lines(p),
                      "methods": info["methods"], "uploads": info["uploadThenDownload"]})
    return units


def xaml_lines_no_comments(path):
    """XAML の行の一覧を返す。<!-- --> の中の文字は空白に置き換える(改行は残すので行番号は変わらない)。

    WHY: 行番号を値の文字列で探すとき、コメントの中の同じ文字列に当たらないようにするため。
    呼出元: xaml_items()・xaml_bindings()。
    """
    src = read_input(path).decode("utf-8-sig")
    blank = re.sub(r"<!--.*?-->", lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)
    return blank.splitlines()


def find_line(text, value, used):
    """value を含む行のうち、同じ値で使っていない最初の行の番号を返す。無ければ 0。使った行は used に足す。

    WHY: 同じ値の属性が複数ある(JAN 欄20件の Completed など)ときに先頭から探すと全部同じ行になるため、使った行を外して文書順に当てる。
    呼出元: xaml_items()・xaml_bindings()。
    """
    taken = used.setdefault(value, set())
    line = next((i for i, l in enumerate(text, 1) if f'"{value}"' in l and i not in taken), 0)
    if line:
        taken.add(line)
    return line


def xaml_items(path):
    """XAML の操作属性(イベント属性と Command の束ね)を、文書順の一覧にする。

    WHY: TapGestureRecognizer・SwipeGestureRecognizer は x:Name を持たず名前は親の要素にあるため祖先をたどる。Button は祖先をたどらず、自分の x:Name か Text のみ。
    行番号は ET が持たないので、コメントを除いた行で、同じ値で使っていない最初に値を含む行にする(find_line)。表示文言 display は同じ要素の Text・Content・Title の値。
    x:Name が最後まで無い要素の項目名の決め方(x:Name が付く要素の出力は変えない):
      SwipeGestureRecognizer の Command: 『親タグの種類の上/下スワイプ』(例 Gridの上スワイプ)。key は Swipe+Direction。
      TapGestureRecognizer の Command: 『行』(一覧の行のタップ)。key は RowTap。
      ReturnCommand: 直上の親要素(.GestureRecognizers など属性要素は飛ばす)の x:Name。無ければ自分の要素の種類(例 AppEntry)。
    key は ACTION_BY_ATTR を引く語。x:Name があるときや上記に当たらないときは属性名のまま。
    """
    text = xaml_lines_no_comments(path)
    root = ET.fromstring(read_input(path))
    parent = {c: p for p in root.iter() for c in p}

    def owner_of(node):
        """node の祖先のうち、属性要素(Grid.GestureRecognizers など)でない最初の要素。"""
        p = parent.get(node)
        while p is not None and "." in local_name(p.tag):
            p = parent.get(p)
        return p

    items = []
    used = {}
    for el in root.iter():
        for attr, value in el.attrib.items():
            a = local_name(attr)
            if not (is_event_attr(a) or a in COMMAND_ATTRS):
                continue
            tag = local_name(el.tag)
            name = el.attrib.get(X_NAME)
            key = a
            if name is None and tag == "Button":
                label = el.attrib.get("Text", "")
                name = None if label.startswith("{") else (label or None)
            node = el if name is None and tag in GESTURE_ELEMENTS else None
            while node is not None and name is None:
                name = node.attrib.get(X_NAME)
                node = parent.get(node)
            if name is None and a == "Command":
                if tag == "SwipeGestureRecognizer":
                    d = el.attrib.get("Direction", "")
                    key = f"Swipe{d}"
                    own = owner_of(el)
                    if own is not None and d in SWIPE_LABEL:
                        name = f"{local_name(own.tag)}の{SWIPE_LABEL[d]}スワイプ"
                elif tag == "TapGestureRecognizer":
                    key, name = "RowTap", "行"
            elif name is None and a == "ReturnCommand":
                own = owner_of(el)
                name = (own.attrib.get(X_NAME) if own is not None else None) or tag
            line = find_line(text, value, used)
            items.append({"name": name, "element": tag, "attr": a, "key": key,
                          "handler": command_name(value) if a in COMMAND_ATTRS else value, "line": line,
                          "display": el.attrib.get("Text") or el.attrib.get("Content") or el.attrib.get("Title") or ""})
    return items


def xaml_bindings(path):
    """XAML の全要素の全属性のうち、値が {Binding で始まるものを文書順の一覧にする。

    目的: 画面項目が参照するバインディング名を、XAML から機械的に集める。
    WHY: 読めない Binding 式は名前が決まらないので除く。行番号は ET が持たないので、xaml_items と同じく、コメントを除いた行で、同じ値で使っていない最初の行にする。
    呼出先: xaml_lines_no_comments・find_line・ET・local_name・X_NAME。この変更では既存の経路(main など)には接続していない。
    """
    text = xaml_lines_no_comments(path)
    root = ET.fromstring(read_input(path))
    items = []
    used = {}
    for el in root.iter():
        for value in el.attrib.values():
            if not value.startswith("{Binding"):
                continue
            # WHY: Path= を先に見る。{Binding X} の直書きは Source= などを含むと名前が読めないので、末尾が , か } の語だけを取る
            m = re.search(r"Path=([^,}\s]+)", value) or re.match(r"\{Binding\s+([A-Za-z_][\w.\[\]]*)\s*(?:,|\})", value)
            if m is None:
                continue
            line = find_line(text, value, used)
            items.append({"path": m.group(1), "element": local_name(el.tag), "name": el.attrib.get(X_NAME),
                          "line": line, "display": el.attrib.get("Text", "")})
    return items


def find_methods(units, name):
    """名前が一致するメソッドを (unit, method) の一覧で返す。呼出元: flows_of()。"""
    return [(u, m) for u in units for m in u["methods"] if m["name"] == name]


def body_end(unit, m):
    """メソッド m の本体の最後の行。次のメソッド宣言の手前までを近似とする。"""
    later = [x["line"] for x in unit["methods"] if x["line"] > m["line"]]
    return min(later) - 1 if later else len(unit["lines"])


# ToSV2PDAString の読み取りに使う正規表現。for は int VAR = 0; VAR < N; VAR++ の形だけを展開する
FOR_RE = re.compile(r"\bfor\s*\(")
FOR_HEAD_RE = re.compile(r"int\s+(\w+)\s*=\s*0\s*;\s*\1\s*<\s*(\w+)\s*;\s*\1\s*\+\+")
APPEND_RE = re.compile(r"\bsb\s*\.\s*Append\s*\(")
CHAIN_RE = re.compile(r"\s*\.\s*Append\s*\(")
# WHY: 要求(ToSV2PDAString)の区切りは RequestSeparatorChar、結果送信(ToUploadString)の区切りは文字列の FieldSeparator。どちらも項目に数えない
SEPARATOR_RE = re.compile(r"PdaProtocol\.\w*Separator(?:Char)?")
TERNARY_RE = re.compile(r"\s\?\s+(.+?)\s+:\s")
NAME_RE = re.compile(r"\w+(?:\[\d+\])?")


def match_bracket(s, i):
    """s[i] の ( または { に対応する閉じ括弧の位置を返す。無ければ -1。呼出元: request_items()。"""
    close, depth = {"(": ")", "{": "}"}[s[i]], 0
    for k in range(i, len(s)):
        if s[k] == s[i]:
            depth += 1
        elif s[k] == close:
            depth -= 1
            if depth == 0:
                return k
    return -1


def request_items(body):
    """ToSV2PDAString の本体 body から、要求の項目名の並びと、読めなかった所の注記を返す。

    WHY: 先頭の1語だけでは、区切り(PdaProtocol.RequestSeparatorChar)・for の本体の添字・連鎖の .Append を取り違える。
    sb.Append(...) とそれに連なる .Append(...) の引数を括弧の対応を数えて全文で取り、
    区切りは項目にせず、for (int VAR = 0; VAR < 数字; VAR++) は本体を回数ぶん並べる(VAR は 0..N-1 に置換)。
    項目の名前は引数の式で、三項式なら ? と : の間の真の側。回数が数字でない for は展開せず注記に出す。
    呼出元: uploads_in()。呼出先: match_bracket()・maui_cs_scan.first_arg。
    """
    names, notes, pos = [], [], 0
    while True:
        hits = [h for h in (FOR_RE.search(body, pos), APPEND_RE.search(body, pos)) if h]
        if not hits:
            return names, notes
        hit = min(hits, key=lambda h: h.start())
        open_i = hit.end() - 1
        close_i = match_bracket(body, open_i)
        if close_i < 0:
            return names, notes
        if hit.re is APPEND_RE:
            while True:
                expr = first_arg(body[open_i + 1:close_i])
                if not SEPARATOR_RE.fullmatch(expr):
                    t = TERNARY_RE.search(expr)
                    # WHY: 項目名は式の先頭の名前(添字つき)。SkDate.ToString(...) は SkDate で、VM の初期化子の名前と引き合う
                    e = t.group(1) if t else expr
                    n = NAME_RE.match(e)
                    names.append(n.group(0) if n else e)
                nxt = CHAIN_RE.match(body, close_i + 1)
                if not nxt:
                    break
                open_i = nxt.end() - 1
                close_i = match_bracket(body, open_i)
                if close_i < 0:
                    return names, notes
            pos = close_i + 1
            continue
        # for: 本体は { } の中か、; までの1文
        j = close_i + 1
        while j < len(body) and body[j].isspace():
            j += 1
        if j < len(body) and body[j] == "{":
            e = match_bracket(body, j)
            e = len(body) - 1 if e < 0 else e
            seg = body[j + 1:e]
        else:
            e = body.find(";", j)
            e = len(body) - 1 if e < 0 else e
            seg = body[j:e + 1]
        pos = e + 1
        head = FOR_HEAD_RE.fullmatch(body[open_i + 1:close_i].strip())
        if head and head.group(2).isdigit():
            for k in range(int(head.group(2))):
                n, nt = request_items(re.sub(r"\b" + re.escape(head.group(1)) + r"\b", str(k), seg))
                names += n
                notes += nt
        else:
            notes.append("for 反復（件数不明）")


def _collect_field_assigns(unit, m, depth, seen, exprs, direct):
    """メソッド m の本体から、「名前 = 式」の代入(式に f[N]、または f[N] を持つ一時変数を含むもの)を集める。

    目的: model_layout の欄の対応を、解析メソッドの本体と、そこから f を渡して呼ばれる同じファイル内のメソッドから集める。
    WHY: 欄の代入が MapDisplayFields21(f) のように別メソッドへ切り出されていることがあるため。深さは2段までに限る。欄を一時変数に受けてから使う(var x = ...f[16]; m.P = x - y)こともあるため、右辺が f[N] を持つ一時変数を含む代入も拾う。
    呼出元: model_layout()、および自身(再帰)。呼出先: body_end()。seen は訪問済みのメソッド名(循環防止)。
    """
    seen.add(m["name"])
    lines = unit["lines"][m["line"] - 1:body_end(unit, m)]
    for l in lines:
        mm = re.search(r"(?<![\w!<>=])(\w+)\s*=(?![=>])\s*(.*)", l)
        # 右辺が f[N] を直接持つ代入と、f[N] を持つ一時変数を右辺に使う代入(m.P = x - y)の両方を拾う
        if mm and (re.search(r"f\[\d+\]", mm.group(2)) or any(w in direct and w[:1].islower() for w in re.findall(r"\w+", mm.group(2)))):
            exprs.setdefault(mm.group(1), mm.group(2))
            direct.setdefault(mm.group(1), set()).update(int(n) for n in re.findall(r"f\[(\d+)\]", mm.group(2)))
    if depth >= 2:
        return
    for l in lines:
        for call in re.finditer(r"(\w+)\s*\(\s*f\s*[,)]", l):
            callee = call.group(1)
            for x in unit["methods"]:
                if re.match(re.escape(callee) + r"\b", x["name"]) and x["name"] not in seen:
                    _collect_field_assigns(unit, x, depth + 1, seen, exprs, direct)


def model_layout(xcs_path):
    """ParseServerResponse で始まる全メソッド(WithLots・Raw を含む)の本体から、項目ごとの電文の欄の添字(f[N] の N)を集める。

    目的: 応答の電文を読む式から、各項目が何番目の欄かを機械的に得る。
    WHY: 欄の番号は式中の f[N] に出る。項目が中間変数を経由するときは、その変数の添字も1段だけ取り込む。
    呼出先: load_cs_units・_collect_field_assigns。呼出元: uploads_in()。
    戻り値: {'method', 'props', 'exprs'}。対象のメソッドが無ければ None。
    """
    unit = load_cs_units([xcs_path])[0]
    ms = [x for x in unit["methods"] if x["name"].startswith("ParseServerResponse")]
    if not ms:
        return None
    m = ms[0]
    exprs, direct = {}, {}
    # WHY: 同じ電文を読むメソッドが複数ある(PDAF02Model.cs の ParseServerResponse・ParseServerResponseWithLots・ParseServerResponseRaw)。1つだけ見ると欄が欠けるので、全部から集める。
    for x in ms:
        _collect_field_assigns(unit, x, 0, set(), exprs, direct)
    props = {}
    for name, expr in exprs.items():
        if not name[:1].isupper():
            continue  # 一時変数(先頭が小文字)は項目にしない。その添字は下の1段の取り込みで項目に含める
        idx = set(direct[name])
        for w in re.findall(r"\w+", expr):
            # WHY: 一時変数(先頭が小文字)だけ取り込む。m.Iriasu0 のような別の項目の参照を取り込むと、その項目の位置が混ざるため
            if w != name and w in direct and w[:1].islower():
                idx |= direct[w]
        if idx:
            props[name] = sorted(idx)
    return {"method": m["name"], "props": props, "exprs": {k: exprs[k] for k in props}}


def vm_assignments(units):
    """各 unit の代入文(先頭が var でないもの)を、名前から式の一覧に引けるようにする。

    目的: ViewModel の「項目 = 式」の代入から、式が参照する欄の名前を追えるようにする。
    WHY: 同じ名前が複数箇所で代入されうるので、全部の式を残す。var 宣言は除く(型付きの局所変数の宣言で、項目への代入ではないため)。
    呼出先: なし(正規表現のみ)。呼出元は本変更では未接続。
    """
    assigns = {}
    for unit in units:
        for line in unit["lines"]:
            # WHY: 行末の // の注釈(例: Title = ...;   // lblTitle by TitleFlg)を外してから、代入の文として読む。外さないと注釈付きの代入を落とす。
            code = re.sub(r"\s+//.*$", "", line)
            mm = re.match(r"^\s*(?:[\w.\[\]]+\.)?(\w+)\s*=\s*(?!=)(.+?)\s*;\s*$", code)
            if mm and not code.lstrip().startswith("var "):
                assigns.setdefault(mm.group(1), []).append(mm.group(2))
    return assigns


def field_origins(layout, assigns):
    """VM の名前ごとに、その値を作る電文の項目名のリストを返す(代入を何段か経由するものを含む)。

    目的: 画面の Binding が、代入を経由した先で電文の項目を使う場合も追えるようにする。
    WHY: 項目は VM の私用フィールドや一時変数を経由して画面に出る。例: _datePtn = first.DatePtn; と IsPeriodEnabled = f(_datePtn); の組。
    右辺の語が項目名(layout['props'])か、既に項目を持つ名前なら、左辺の名前も同じ項目を持つ。変化が無くなるまで繰り返す。
    呼出元: response_fields_of()。呼出先: なし。戻り値: {名前: [項目名, ...]}(項目を持つ名前だけ)。
    """
    props = set(layout["props"])
    origin = {}
    changed = True
    while changed:
        changed = False
        for lhs, exprs in assigns.items():
            cur = set(origin.get(lhs, []))
            for expr in exprs:
                for w in re.findall(r"\w+", expr):
                    if w in props:
                        cur.add(w)
                    cur.update(origin.get(w, []))
            if cur != set(origin.get(lhs, [])):
                origin[lhs] = sorted(cur)
                changed = True
    return origin


def bind_fields(path, layout, origin):
    """Binding 式 path が指す項目から、電文のプロパティ名のリストを返す。

    目的: 画面の Binding が、どの電文プロパティを使うかを決める。
    WHY: Binding の先頭語が代入で別の式に変わることがあるので、field_origins で推移的に元の項目を得る(1段では追えないため)。
    呼出元: response_fields_of()。呼出先: なし。対応が無ければ []。
    """
    base = re.sub(r"\[[^\]]*\]$", "", path.rsplit(".", 1)[-1])
    if origin.get(base):
        return list(origin[base])
    if "." in path and base in layout["props"]:
        return [base]
    return []


def destination_pages(units, xaml_files):
    """画面のコード(units)が GoToAsync(AppRoutes.X) で遷移する先の Page の XAML のパスを返す(自画面は除く)。
    GoToAsync の引数が変数のときは、その呼出しを含むメソッドを AppRoutes.X で呼ぶ箇所の X を遷移先にする。

    目的: 応答の値が遷移先の画面に表示される場合も、Binding を辿れるようにする。
    WHY: 経路名 X と Page の対応は AppShell.xaml.cs の Routing.RegisterRoute(AppRoutes.X, typeof(YPage)) にあるので、
    それを読んで Views/YPage.xaml に結ぶ。XAML の親フォルダ(Views の親)を MAUI プロジェクトの根とみなす(page_sources と同じ)。
    呼出元: build_rows()。呼出先: read_lines()。見つからなければ []。
    """
    if not xaml_files:
        return []
    own = {os.path.abspath(p) for p in xaml_files}
    root = os.path.dirname(os.path.dirname(os.path.abspath(xaml_files[0])))
    shell = os.path.join(root, "AppShell.xaml.cs")
    if not os.path.isfile(shell):
        return []
    pages = dict(re.findall(r"RegisterRoute\(\s*AppRoutes\.(\w+)\s*,\s*typeof\((\w+)\)\s*\)", "\n".join(read_lines(shell))))
    out = []
    for u in units:
        text = "\n".join(u["lines"])
        routes = re.findall(r"GoToAsync\(\s*AppRoutes\.(\w+)", text)
        # 引数が変数(GoToAsync(route))のときは、その GoToAsync を含むメソッド M を M(AppRoutes.X) で呼ぶ箇所の X を遷移先にする
        for mm in re.finditer(r"GoToAsync\(\s*[A-Za-z_]\w*\s*\)", text):
            line_no = text.count("\n", 0, mm.start()) + 1
            encl = [x for x in u["methods"] if x["line"] <= line_no <= body_end(u, x)]
            if encl:
                name = max(encl, key=lambda x: x["line"])["name"]
                routes += re.findall(r"\b" + re.escape(name) + r"\(\s*AppRoutes\.(\w+)", text)
        for route in routes:
            path = os.path.join(root, "Views", pages.get(route, "") + ".xaml")
            if route in pages and os.path.isfile(path) and path not in own and path not in out:
                out.append(path)
    return out


_ASSIGN = re.compile(r'^(?:var\s+)?(?:[\w.\[\]]+\.)?(\w+)\s*=\s*(?!=)(.+?)\s*;$')

def _joined_statements(lines):
    out, buf, start = [], [], None
    for i, l in enumerate(lines):
        code = re.sub(r'\s+//.*$', '', l).strip()
        if not code:
            continue
        if start is None:
            start = i
        buf.append(code)
        if code.endswith((';', '{', '}')):
            out.append((start, ' '.join(buf)))
            buf, start = [], None
    if buf:
        out.append((start, ' '.join(buf)))
    return out

def dialog_calls(units):
    # ダイアログ呼出しの引数の識別子と、その値の代入を集める。
    # 文は複数行を連結して読む。識別子はそのメソッドの代入（var を含む）を先に、
    # 無ければ VM 全体のフィールド・プロパティの代入で解く（C# のスコープどおり）。
    out, seen = [], set()
    for unit in units:
        field_assigns, per_method = {}, []
        for m in unit['methods']:
            lines = unit['lines'][m['line'] - 1:body_end(unit, m)]
            stmts = _joined_statements(lines)
            per_method.append((m, stmts))
            for _, s in stmts:
                mm = _ASSIGN.match(s)
                if mm and not s.startswith('var '):
                    field_assigns.setdefault(mm.group(1), []).append(mm.group(2))
        for m, stmts in per_method:
            local = {}
            for _, s in stmts:
                mm = _ASSIGN.match(s)
                if mm:
                    local.setdefault(mm.group(1), []).append(mm.group(2))
            for start, s in stmts:
                call = re.search(r'_dialog\.Show\w*Async\((.*)\)', s)
                if not call:
                    continue
                line = m['line'] + start
                if (unit['file'], line) in seen:
                    continue
                seen.add((unit['file'], line))
                out.append({'file': unit['file'], 'line': line, 'expr': s,
                            'names': re.findall(r'[A-Za-z_]\w*', call.group(1)),
                            'assigns': {**field_assigns, **local}})
    return out


def response_fields_of(layout, sources, dialogs=()):
    """応答の電文の欄(f[N])→ Model のプロパティ→ VM の代入式→ XAML の Binding を、位置(N)ごとに1件で返す。

    目的: 応答側の画面対応を決定的に出す。pos は model_layout の props にある f[N] の N(整数の昇順リスト)で、
    bind_fields の対象と同じ添字。Binding が無い位置も display を空にして残し、画面に出ない欄を見落とさせない。
    WHY: 同じ位置を複数の Binding が指すことがあるので、display は配列にする。
    sources は [(screen, bindings, assigns)]。screen が None の組は呼出元の画面で、キー screen を付けない。
    遷移先の画面の組は screen に遷移先の XAML のファイル名を入れ、各 Binding に screen を載せる。
    呼出元: build_rows()。呼出先: bind_fields()。layout が None なら []。
    """
    if not layout:
        return []
    by_prop = {p: [] for p in layout["props"]}
    for screen, bindings, assigns in sources:
        origin = field_origins(layout, assigns)
        for b in bindings:
            base = re.sub(r"\[[^\]]*\]$", "", b["path"].rsplit(".", 1)[-1])
            for p in bind_fields(b["path"], layout, origin):
                hit = {"path": b["path"], "element": b["element"], "name": b["name"], "line": b["line"],
                       "vm_expr": list(assigns.get(base, []))}
                if screen:
                    hit["screen"] = screen
                by_prop[p].append(hit)
    by_pos = {}
    for p, positions in layout["props"].items():
        for n in positions:
            e = by_pos.setdefault(n, {"fields": [], "display": []})
            if p not in e["fields"]:
                e["fields"].append(p)
            e["display"].extend(h for h in by_prop[p] if h not in e["display"])
    # WHY: ダイアログの文言は Binding を通らず VM の引数に出るので、引数の語を応答の欄に結んで display に足す。
    # 結べるのは、語が同じメソッド内の代入を経て応答の項目に至るときだけ(field_origins と同じ推移)。
    for d in dialogs:
        origin = field_origins(layout, d["assigns"])
        for w in d["names"]:
            for p in origin.get(w, []) or ([w] if w in layout["props"] else []):
                for n in layout["props"][p]:
                    hit = {"element": "dialog", "name": w, "line": d["line"], "vm_expr": d["expr"]}
                    if hit not in by_pos[n]["display"]:
                        by_pos[n]["display"].append(hit)
    return [{"pos": n, "fields": e["fields"], "display": e["display"]} for n, e in sorted(by_pos.items())]


def project_cs(unit_path):
    """呼出元ファイルから上へたどり、直下に Models を持つ最初のフォルダ(MAUI の根)と、その下の Models・Services・ViewModels の .cs 一覧を返す。

    WHY: 要求の型(PDAFnnModel)の宣言元は、ViewModel の外(Services の検査クラス・Models)にあることがある。Tests・bin・obj は読まない。
    呼出元: request_model_of()。
    """
    d = os.path.dirname(unit_path)
    while not os.path.isdir(os.path.join(d, "Models")) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    files = [os.path.join(d, sub, f) for sub in ("Models", "Services", "ViewModels")
             if os.path.isdir(os.path.join(d, sub)) for f in sorted(os.listdir(os.path.join(d, sub))) if f.endswith(".cs")]
    return d, files


def request_model_of(unit, text, var):
    """要求の変数 var の型(PDAFnnModel)を、呼出しのあるメソッドの本文 text から決める。戻り: (クラス名, 初期化子を読むメソッドの (unit, m) または None, 読めない理由)。

    WHY: 要求は var r = new PDAFnnModel なら VM の中で作るが、var r = result.Request!(検査結果の欄)や var r = Rules.BuildRequest(...)(検査クラスの戻り値)のこともある。
    後者は欄・メソッドの宣言の型を Models・Services・ViewModels の .cs から1つに決め、その宣言元メソッドの new PDAFnnModel の初期化子を読む。型が複数に割れるなら推測せず理由に残す。
    呼出元: uploads_in()。呼出先: project_cs()・load_cs_units()・find_methods()。
    """
    x = re.search(r"var\s+" + re.escape(var) + r"\s*=\s*new\s+(PDAF\d+Model)\b", text)
    if x:
        return x.group(1), None, ""
    e = re.search(r"var\s+" + re.escape(var) + r"\s*=\s*([^;]+);", text)
    if not e:
        return None, None, f"変数 {var} の代入(var {var} = …;)が呼出しと同じメソッドに無い"
    expr = e.group(1).strip().rstrip("!").strip()
    prop = re.fullmatch(r"(?:[\w?]+\.)+(\w+)", expr)
    call = re.fullmatch(r"(?:[\w?]+\.)*(\w+)\s*\(.*\)", expr, re.S)
    name = (prop or call).group(1) if prop or call else None
    if not name:
        return None, None, f"変数 {var} の代入式({expr})が、欄の参照(a.B)でもメソッド呼出しでもない"
    decl = re.compile((r"\b(PDAF\d+Model)\??\s+" + name + r"\s*\(") if call and not prop
                      else (r"\b(PDAF\d+Model)\??\s+" + name + r"\b(?!\s*\()"))
    d, files = project_cs(unit["path"])
    found = [(p, mm.group(1)) for p in files for line in read_lines(p) for mm in [decl.search(line)] if mm]
    classes = sorted({c for _, c in found})
    if len(classes) != 1:
        return None, None, (f"{name} を戻り値・欄の型に持つ PDAFnnModel の宣言が{'見つからない' if not classes else '複数(' + '・'.join(classes) + ')で1つに決まらない'}")
    cls, owner = classes[0], load_cs_units([found[0][0]])[0]
    # WHY: 戻り値の型が cls のメソッドは、その本体が初期化子(new cls { … } または target-typed の new() { … })を持つ。欄の型が cls の場合は、new cls を含むメソッドを探す
    if call and not prop:
        holders = [(owner, mm) for mm in owner["methods"] if mm["name"] == name]
    else:
        holders = [(owner, mm) for mm in owner["methods"]
                   if re.search(r"\bnew\s+" + cls + r"\b", "\n".join(owner["lines"][mm["line"] - 1:body_end(owner, mm)]))]
    return cls, (holders[0] if len(holders) == 1 else None), ""


def model_values(lines, var, cls, typed=False):
    """メソッドの行 lines から、変数 var(型 cls)の欄の代入式を 名前 → 式 で返す(new cls の初期化子の行と var.名前 = 式; の行)。

    WHY: 初期化子の { は new の行と同じとは限らない(次の行に来る)ので、new cls を見たら { の行まで待つ。呼出元: uploads_in()。
    """
    vals, init, pending = {}, False, False
    # typed=True: 型を書かない new() も初期化子の始まりとする(戻り値の型が cls のメソッドの本体を読むときだけ)
    start = re.compile(r"new\s+" + cls + r"\b" + (r"|new\s*\(\s*\)" if typed else ""))
    for line in lines:
        if not init and not pending and start.search(line):
            pending = True
        if pending and "{" in line:
            init, pending, seg = True, False, line.split("{", 1)[1]
        elif init:
            seg = line
        else:
            mm = re.match(r"\s*" + re.escape(var) + r"\.(\w+)\s*=\s*(.+?)\s*[,;]?\s*$", line)
            if mm:
                vals[mm.group(1)] = mm.group(2)
            continue
        init = "}" not in seg
        mm = re.match(r"\s*(\w+)\s*=\s*(.+?)\s*[,;]?\s*$", seg.split("}")[0])
        if mm:
            vals[mm.group(1)] = mm.group(2)
    return vals


def uploads_in(unit, m):
    """メソッド m の本体にある UploadThenDownloadAsync 呼出を、流れ名(flow)と出典つきで返す。"""
    end = body_end(unit, m)
    # WHY: 第1引数 a は電文コードの定数ではなく、要求の型の変数から決まる。型 → Models の定義 → Services の定数の順にたどって電文コードを得る。
    # 文字列リテラルの時は従来どおり流れ名にする。解決できないものは流れ名を None にし、読めない理由(flow_why)を残して呼出元が unresolved に出す。
    out = []
    text = "\n".join(unit["lines"][m["line"] - 1:end])
    for u in unit["uploads"]:
        if m["line"] <= u["line"] <= end:
            a = u["firstArg"]
            lit = re.fullmatch(r'"([^"\\]*)"', a)
            flow, label, fields, notes = (lit.group(1) if lit else None), None, [], []
            why = "" if lit else f"第1引数 {a} が、文字列でも 変数.ToSV2PDAString() の形でもない"
            layout = None  # 応答の電文の欄の対応(model_layout)。build_rows が XAML・VM と突き合わせて response_fields にする
            # (a) a が v.ToSV2PDAString()、(b) a が1語の変数 r で var r = v.ToSV2PDAString(); なら v を取る
            hit = re.fullmatch(r"(\w+)\.ToSV2PDAString\(\)", a)
            if not hit and re.fullmatch(r"\w+", a):
                hit = re.search(r"var\s+" + re.escape(a) + r"\s*=\s*(\w+)\.ToSV2PDAString\(\)\s*;", text)
                if not hit:
                    why = f"第1引数の変数 {a} が、同じメソッドの var {a} = 変数.ToSV2PDAString(); で作られていない"
            # (c) 要求の変数 v の型 X を取る(同じメソッドの new PDAFnnModel、無ければ欄・戻り値の宣言の型。request_model_of)
            cls, holder, cwhy = request_model_of(unit, text, hit.group(1)) if hit else (None, None, "")
            if hit and not cls:
                why = cwhy
            if cls:
                # (d) 呼出元ファイルから上へたどり、直下に Models を持つ最初のフォルダを P とする
                d, _ = project_cs(unit["path"])
                xcs = os.path.join(d, "Models", cls + ".cs")
                pa = os.path.join(d, "Services", "PdaProtocol.cs")
                t = re.search(r"Type\s*=\s*PdaProtocol\.MessageType\.(\w+)\s*;", "\n".join(read_lines(xcs))) if os.path.isfile(xcs) else None
                why = "" if t and os.path.isfile(pa) else f"{cls} に Type = PdaProtocol.MessageType.○○; の指定が読めない"
                # (e) Type の定数名 N から、PdaProtocol.cs の電文コード C を得る
                if t and os.path.isfile(pa):
                    label = t.group(1)
                    c = re.search(r'const\s+string\s+' + label + r'\s*=\s*"(\d\d)"\s*;', "\n".join(read_lines(pa)))
                    flow = c.group(1) if c else None
                    why = "" if c else f"電文種別の定数 {label} が PdaProtocol に2桁の文字列として定義されていない"
                    # (f) ToSV2PDAString の sb.Append の並びが要求の項目の順（1番目は Type）
                    layout = model_layout(xcs)
                    cs = load_cs_units([xcs])[0]
                    names = []
                    for cu, cm in find_methods([cs], "ToSV2PDAString")[:1]:
                        names, notes = request_items("\n".join(cu["lines"][cm["line"] - 1:body_end(cu, cm)]))
                    # (g) 要求を作るメソッドの本体から 名前 → 式 を取る(model_values)。VM の中で new するなら VM のメソッド、
                    # 検査クラスなど別の所で new するなら、その宣言元メソッドを読む(request_model_of が決めた holder)
                    if holder:
                        hu, hm = holder
                        hlines = hu["lines"][hm["line"] - 1:body_end(hu, hm)]
                        hvar = re.search(r"var\s+(\w+)\s*=\s*new\s+" + cls + r"\b", "\n".join(hlines))
                        vals = model_values(hlines, hvar.group(1) if hvar else hit.group(1), cls, typed=True)
                    else:
                        vals = model_values(unit["lines"][m["line"] - 1:end], hit.group(1), cls)
                        if not vals and not re.search(r"\bnew\s+" + cls + r"\b", text):
                            notes = notes + [f"要求の各項目の代入式を読めない({cls} の初期化子の宣言元メソッドが1つに決まらない)"]
                    fields = [{"pos": i, "field": n, "source": "PdaProtocol.MessageType." + label if n == "Type" else vals.get(n, "(未設定)")}
                              for i, n in enumerate(names, 1)]
            out.append({"file": unit["file"], "line": u["line"], "flow": flow, "flow_label": label, "method": m["name"],
                        "flow_why": why, "request_fields": fields, "expr": a, "field_notes": notes, "response_layout": layout})
    return out


JAPANESE_RE = re.compile(r"[ぁ-んァ-ン一-鿿]")
PROPERTY_RE = re.compile(r"\bpublic\s+[\w<>?\[\],\s]+?\s+(\w+)\s*\{[^}]*\}[^/]*//(.*)$")
LIST_OF_MODEL_RE = r"(?:List|IList|IReadOnlyList|IEnumerable|ObservableCollection)<(PDAF\d+Model)>\s+"


def japanese_label(comment):
    """行末コメントの中で、日本語を含む最初の括弧の中身を返す(入れ子の括弧は対応を数える)。無ければ空。例: "Shipped quantity (出荷数(上段)) - ..." → "出荷数(上段)"。"""
    for i, ch in enumerate(comment):
        if ch != "(":
            continue
        depth = 0
        for j in range(i, len(comment)):
            depth += (comment[j] == "(") - (comment[j] == ")")
            if depth == 0:
                if JAPANESE_RE.search(comment[i + 1:j]):
                    return comment[i + 1:j].strip()
                break
    return ""


def property_labels(path):
    """Models の .cs のプロパティ宣言の行末コメントにある日本語の項目名を 名前 → 日本語 で返す。呼出元: upload_files_in()。"""
    out = {}
    for line in read_lines(path):
        m = PROPERTY_RE.search(line)
        label = japanese_label(m.group(2)) if m else ""
        if label:
            out[m.group(1)] = label
    return out


def upload_files_in(unit, m):
    """メソッド m の本体にある UploadOnlyAsync(結果ファイルの送信。応答ファイルは無い)の呼出しごとに、送るファイルの中身を返す。

    WHY: 送信の行は var lines = PdaUploadFile.BuildLines(業務の種類コード, 明細行) で作る。先頭行は PdaProtocol.MessageType.○○ のコード、
    明細行は PDAFnnModel の ToUploadString の sb.Append の並び(request_items と同じ読み方)。モデルは BuildLines の引数の PDAFnnModel か、
    引数の変数の宣言(List<PDAFnnModel> 変数)から決める。項目名はモデルのプロパティ宣言の行末コメントの日本語。
    読めないところは推測せず、why に理由を残して items を空にする。呼出元: upload_files()。呼出先: request_items()・project_cs()。
    """
    text = "\n".join(unit["lines"][m["line"] - 1:body_end(unit, m)])
    out = []
    for call in re.finditer(r"\bUploadOnlyAsync\s*\(\s*(\w+)", text):
        var = call.group(1)
        entry = {"file": unit["path"], "line": m["line"] + text.count("\n", 0, call.start()),
                 "flow": None, "flow_label": None, "model": None, "items": [], "notes": [], "why": ""}
        out.append(entry)
        build = re.search(r"var\s+" + re.escape(var) + r"\s*=\s*PdaUploadFile\.BuildLines\s*\(", text)
        close = match_bracket(text, build.end() - 1) if build else -1
        if close < 0:
            entry["why"] = f"送る行の変数 {var} が、同じメソッドの var {var} = PdaUploadFile.BuildLines(…); で作られていない"
            continue
        statement = text[build.end() - 1:close + 1]
        d, _ = project_cs(unit["path"])
        label = re.search(r"PdaProtocol\.MessageType\.(\w+)", statement)
        protocol = os.path.join(d, "Services", "PdaProtocol.cs")
        if label and os.path.isfile(protocol):
            code = re.search(r"const\s+string\s+" + label.group(1) + r'\s*=\s*"(\d\d)"\s*;', "\n".join(read_lines(protocol)))
            entry["flow_label"], entry["flow"] = label.group(1), code.group(1) if code else None
        if not entry["flow"]:
            entry["why"] = "送信ファイルの先頭行の業務の種類コード(PdaProtocol.MessageType.○○)が読めない"
        model = re.search(r"PDAF\d+Model\b", statement)
        cls = model.group(0) if model else None
        for word in ([] if cls else dict.fromkeys(re.findall(r"\b[A-Za-z_]\w*\b", statement))):
            decl = re.search(LIST_OF_MODEL_RE + re.escape(word) + r"\b", "\n".join(unit["lines"]))
            if decl:
                cls = decl.group(1)
                break
        xcs = os.path.join(d, "Models", f"{cls}.cs") if cls else ""
        if not cls or not os.path.isfile(xcs):
            entry["why"] = entry["why"] or "送る明細行のモデル(PDAFnnModel)が読めない"
            continue
        entry["model"] = cls
        owner = load_cs_units([xcs])[0]
        found = find_methods([owner], "ToUploadString")
        if not found:
            entry["why"] = entry["why"] or f"{cls} に ToUploadString が無い"
            continue
        unit_cs, method = found[0]
        body = "\n".join(unit_cs["lines"][method["line"] - 1:body_end(unit_cs, method)])
        names, entry["notes"] = request_items(body)
        labels = property_labels(xcs)
        for pos, name in enumerate(names, 1):
            # 局所変数(var prefix = WarehouseNamePrefix …)は、代入式の先頭のプロパティ名で引く
            local = re.search(r"var\s+" + re.escape(name) + r"\s*=\s*(\w+)", body)
            entry["items"].append({"pos": pos, "field": name,
                                   "label": labels.get(name) or (labels.get(local.group(1), "") if local else "")})
    return out


def upload_files(units):
    """全 ViewModel の UploadOnlyAsync の呼出しごとに、送るファイルの中身を返す(下書きの upload_files)。呼出元: run_one()。"""
    return [e for u in units if any("UploadOnlyAsync" in line for line in u["lines"])
            for m in u["methods"] for e in upload_files_in(u, m)]


def flows_of(units, handler):
    """ハンドラの本体の UploadThenDownloadAsync 呼出を返す。本体に無ければ呼出先を MAX_DEPTH 段まで広げてたどる。

    WHY: 画面の操作から FTP 呼出までは、ViewModel の中で何段か挟まる。1段だけでは見つからない。
    呼出元: build_rows()。ハンドラの定義が無いときは None(呼出元が unresolved に出す)。
    """
    hits = []
    for cand in method_candidates(handler):
        hits = find_methods(units, cand)
        if hits:
            break
    if not hits:
        return None
    names = {x["name"] for u in units for x in u["methods"]}
    found, seen = [], set()
    frontier = hits[:1]
    for _ in range(MAX_DEPTH + 1):
        nxt = []
        for unit, m in frontier:
            key = (unit["file"], m["line"])
            if key in seen:
                continue
            seen.add(key)
            found += uploads_in(unit, m)
            text = "\n".join(unit["lines"][m["line"] - 1:body_end(unit, m)])
            for callee in dict.fromkeys(re.findall(r"\b(\w+)\s*\(", text)):
                if callee in names and callee != handler:
                    nxt += find_methods(units, callee)
        if found or not nxt:
            break
        frontier = nxt
    return found


# await する補助の呼出しの引数から、本来の処理(ViewModel のコマンド・メソッド)を取り出す形。上から順に最初に当たったもの。
# 例: await RunWithoutFieldEventsAsync(_viewModel.ConfirmCommand)(コマンドを渡す)、
#     await Guard(() => _viewModel.SaveAsync())(ラムダ)、await Guard(_viewModel.SaveAsync)(メソッドグループ)
FORWARD_COMMAND_RE = re.compile(r"\b(\w+Command)\b")
FORWARD_LAMBDA_RE = re.compile(r"=>\s*(?:await\s+)?(?:[\w?!]+\.)*(\w+)\s*\(")
FORWARD_GROUP_RE = re.compile(r"\s*(?:[\w?!]+\.)+(\w+)\s*")
AWAIT_ARGS_RE = re.compile(r"(.*)\)\s*;")


def forwarded_name(args):
    """await する補助の呼出しの引数 args から、渡している処理の名前を返す(コマンド名・ラムダの中の呼出し・メソッドグループ)。無ければ None。

    WHY: F3 のハンドラが RunWithoutFieldEventsAsync(_viewModel.ConfirmCommand) のように補助を挟むと、補助の本体(command.ExecuteAsync)から ViewModel へは辿れない。
    引数に渡された名前を先に ViewModel のメソッドとして引く。呼出元: key_handlers()。
    """
    for rx in (FORWARD_COMMAND_RE, FORWARD_LAMBDA_RE):
        m = rx.search(args)
        if m:
            return m.group(1)
    m = FORWARD_GROUP_RE.fullmatch(args)
    return m.group(1) if m else None


def key_handlers(unit):
    """コードビハインドの PdaKey.Fn の case から、押したときに呼ばれるコマンド名（または await するメソッド名）を拾う。

    WHY: F キー押下は XAML のイベントに出ない。_MAUI.md §1 の動作の語（F キー押下）に当てるため、コードビハインドを読む。
    キーの直後の行から、次の case・default・switch の閉じ括弧・次のメンバーに当たるまでの間を読む。
    コマンドの Execute を優先し、無ければ await の呼出。同じ種類が複数あれば最後のもの（確定は後ろに来るため）。
    await の呼出しの引数にコマンド・ラムダ・メソッドグループが渡されていれば、その名前を呼出し名にし、補助の名前は4番目に残す(forwarded_name)。
    本体の中の if や break では止めない(出荷準備の F3 は if の後に呼ぶ)。同じ行に次の PdaKey が続くときは、その手前までを読む。
    呼出元: build_rows()。呼出先: forwarded_name()。
    戻り: [(キー名, 呼出し名, 行番号, 補助の名前または None)]。
    """
    key_re = re.compile(r"PdaKey\.(F\d+)\b")
    pk_re = re.compile(r"PdaKey\.\w+")
    cmd_re = re.compile(r"\b(\w+Command)\.Execute\(")
    await_re = re.compile(r"\bawait\s+(\w+)\(")
    stop_re = re.compile(r"\s*(case\s|default\s*:)|\s{0,8}\}|\s{0,8}(private|public|protected|internal)\s")
    out, lines = [], unit["lines"]
    for i, l in enumerate(lines):
        for m in key_re.finditer(l):
            window = [l[m.end():]] + lines[i + 1:i + 12]
            cmds, awaits = [], []
            for j, text in enumerate(window):
                if j > 0 and stop_re.match(text):
                    break
                nxt = pk_re.search(text) if j == 0 else None
                if nxt:
                    text = text[:nxt.start()]
                cmds += [(c.group(1), i + 1 + j, None) for c in cmd_re.finditer(text)]
                for a in await_re.finditer(text):
                    tail = AWAIT_ARGS_RE.match(text[a.end():])
                    passed = forwarded_name(tail.group(1)) if tail else None
                    awaits += [(passed or a.group(1), i + 1 + j, a.group(1) if passed else None)]
            pick = cmds or awaits
            if pick:
                name, line, helper = pick[-1]
                out.append((m.group(1), name, line, helper))
    return out


def page_closure(units, xaml_files):
    """応答を受けた画面から GoToAsync の遷移をたどり、到達できる画面を全部集める(推移閉包)。

    目的: 応答の値が遷移の先の先の画面に表示される場合も、Binding を辿れるようにする。
    WHY: 1段だけだと、一覧から明細へ渡った値の表示先(明細の Binding)が落ちる。自画面は含めない(循環しても止まる)。
    戻り値: [(XAML のパス, そのページのコード units)]。到達できなければ []。
    呼出元: build_rows()。呼出先: destination_pages()・load_cs_units()・page_sources()。
    """
    seen = {os.path.abspath(p) for p in xaml_files}
    out, frontier = [], [(units, xaml_files)]
    while frontier:
        cur_units, cur_xaml = frontier.pop(0)
        for xp in destination_pages(cur_units, cur_xaml):
            if xp in seen:
                continue
            seen.add(xp)
            dest_units = load_cs_units([s for s in page_sources(xp) if s.lower().endswith(".cs")])
            out.append((xp, dest_units))
            frontier.append((dest_units, [xp]))
    return out


def flow_problems(f, with_flow=True):
    """連携の呼出し f(uploads_in の戻りの1件)について、読めなかった所を unresolved の形(file・line・reason)の一覧で返す。

    WHY: どのメソッドのどの呼出しの何が読めないかを理由に書く。呼出しは「参照: メソッド名 の連携呼出し(第1引数 …)」の括弧書きで示し、
    本文には読める理由だけを書く(コード上の名前は参照の括弧内に限る)。with_flow=False は電文コードを数えない(初期表示の流れ)。呼出元: build_rows()。
    """
    place = f"参照: {f['method']} の連携呼出し(第1引数 {f['expr']})"
    out = []
    if with_flow and f["flow"] is None:
        out.append({"file": f["file"], "line": f["line"],
                    "reason": f"ソースで判断できなかった所: 要求ファイルの電文コードが読めない({place})。{f['flow_why']}"})
    for note in f["field_notes"]:
        out.append({"file": f["file"], "line": f["line"],
                    "reason": f"ソースで判断できなかった所: 要求ファイルの項目が読めない({place})。{note}"})
    return out


def method_at(units, file, line):
    """ファイル名 file の line 行を含むメソッドの名前。無ければ空。呼出元: build_rows()。"""
    for u in units:
        if u["file"] == file:
            encl = [x for x in u["methods"] if x["line"] <= line <= body_end(u, x)]
            return max(encl, key=lambda x: x["line"])["name"] if encl else ""
    return ""


def reached_spans(units, handler):
    """ハンドラから MAX_DEPTH 段の呼び先までの、メソッドの (ファイル, 開始行, 終了行) の一覧。

    WHY: flows_of は FTP 呼出が見つかった段で止まるので、Services 経由の呼出しを拾うには止めずに辿る。
    コマンド名の参照(_viewModel.AppearingCommand.Execute)も呼び先にする(初期表示の経路はこの形)。
    接続: attach_service_calls() が呼ぶ。
    """
    frontier = next((h for h in (find_methods(units, c) for c in method_candidates(handler)) if h), [])[:1]
    spans, seen = [], set()
    for _ in range(MAX_DEPTH + 1):
        nxt = []
        for unit, m in frontier:
            if (unit["file"], m["line"]) in seen:
                continue
            seen.add((unit["file"], m["line"]))
            end = body_end(unit, m)
            spans.append((unit["file"], m["line"], end))
            text = "\n".join(unit["lines"][m["line"] - 1:end])
            for name in dict.fromkeys(re.findall(r"\b(\w+)\s*\(", text)):
                if name != m["name"]:
                    nxt += find_methods(units, name)
            for command in dict.fromkeys(FORWARD_COMMAND_RE.findall(text)):
                nxt += next((h for h in (find_methods(units, c) for c in method_candidates(command)) if h), [])
        frontier = nxt
    return spans


def attach_service_calls(rows, xaml_files, units):
    """Services 経由の送受信と共通部品のメッセージを、呼び出すイベントに結ぶ。

    戻り値: (service_transfers, prompt_calls, unresolved)。各呼出しに trigger_events を付け、送受信がある行には
    service_transfers を足す。接続: run_one() が build_rows() の後に呼ぶ。呼出先: _maui_service_calls。
    """
    services = Path(xaml_files[0]).parent.parent / "Services" if xaml_files else None
    if not services or not services.is_dir():
        return [], [], []
    # WHY: _maui_service_calls はこのモジュールを読み込むので、ここで読み込む(循環を避ける)
    from _maui_service_calls import prompt_calls, transfer_calls
    # WHY: Services の変更で回答の入力ハッシュが変わらないようにする(service_files と同じ扱い)
    token = _inputs.set(None)
    try:
        transfers, prompts = transfer_calls(units, services), prompt_calls(units, services)
    finally:
        _inputs.reset(token)
    unresolved = []
    for call in transfers + prompts:
        call["trigger_events"] = []
    for r in rows:
        spans = reached_spans(units, r["handler"]) if r["handler"] else []
        for call in transfers + prompts:
            if any(f == call["file"] and a <= call["line"] <= b for f, a, b in spans):
                call["trigger_events"].append(r["code"])
        hits = [c for c in transfers if r["code"] in c["trigger_events"]]
        if hits:
            r["service_transfers"] = hits
    # WHY: 終了確認のメッセージは「.」キーや端末の戻るボタン(イベントの行にしない操作)から出るので、
    # 結べなくても正常。unresolved に出すのは送受信だけにし、メッセージは prompt_calls に残る。
    for call in transfers:
        if not call["trigger_events"]:
            unresolved.append({"file": call["file"], "line": call["line"],
                               "reason": (f"ソースで判断できなかった所: {call['service']} の呼出し(参照: {call['method']})が、"
                                          f"画面のどの操作の呼出先からも{MAX_DEPTH}段までに辿れない")})
    return transfers, prompts, unresolved


def build_rows(screen, xaml_files, units):
    """EV00(初期表示)と項目ごとのイベントを作る。結べないものは unresolved に出し、events には入れない。

    戻り値: (rows, unresolved)。rows の各要素は code・trigger・action・ui_label・file・line・handler・flows。
    動作の語は ACTION_BY_ATTR、表示名は display。
    """
    # WHY: 初期表示の出典を OnAppearing の定義行で残す。出典が空のままだと assemble で src が [] になるため。
    # 接続: run_one() から呼ばれ、assemble() が rows の file・line を読んで events と event_processes の src を作る。
    hits = find_methods(units, INIT_HANDLER)
    init_found = bool(hits)
    rows = [{"code": "EV00", "trigger": f"{screen}の初期表示時", "action": "初期表示", "ui_label": "",
             "file": hits[0][0]["file"] if hits else "", "line": hits[0][1]["line"] if hits else 0,
             "handler": INIT_HANDLER if init_found else None,
             "flows": flows_of(units, INIT_HANDLER) or []}]
    unresolved = []
    # WHY: 初期表示の流れの注記も unresolved に出し、黙って落とさない(XAML・F キーの行も同じ形で出す)
    for f in rows[0]["flows"]:
        unresolved += flow_problems(f, with_flow=False)
    for path in xaml_files:
        base = os.path.basename(path)
        for it in xaml_items(path):
            if not it["name"]:
                unresolved.append({"file": base, "line": it["line"], "reason": "ソースで判断できなかった所: x:Name の無い要素のイベント属性"})
                continue
            action = action_of(it)
            if action is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: 動作の語に当たらない属性 {it['attr']}"})
                continue
            if it["handler"] is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: Command の名前が読めない({it['attr']})"})
                continue
            flows = flows_of(units, it["handler"])
            if flows is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: ハンドラ {it['handler']} の定義が .cs に無い"})
                continue
            for f in flows:
                unresolved += flow_problems(f)
            rows.append({"code": f"EV{len(rows):02d}",
                         "trigger": f"{screen}の[項目番号]{it['name']}を{action}する。",
                         "action": action, "ui_label": it["display"], "file": base,
                         "line": it["line"], "handler": it["handler"], "flows": flows})
    # F キー押下の操作（コードビハインドの PdaKey.Fn の case）を、XAML の操作と同じく行にする
    for u in units:
        if not u["file"].endswith(".xaml.cs"):
            continue
        for key, handler, line, helper in key_handlers(u):
            flows = flows_of(units, handler)
            # WHY: 補助に渡された名前(コマンド・ラムダ・メソッドグループ)の定義が .cs に無いときは、従来どおり補助そのものを呼出し先にする
            if flows is None and helper:
                handler = helper
                flows = flows_of(units, handler)
            if flows is None:
                unresolved.append({"file": u["file"], "line": line,
                                   "reason": f"ソースで判断できなかった所: ハンドラ {handler} の定義が .cs に無い({key})"})
                continue
            for f in flows:
                unresolved += flow_problems(f)
            rows.append({"code": f"EV{len(rows):02d}", "trigger": f"{screen}の[キー]{key}を押下する。",
                         "action": "F キー押下", "ui_label": key, "file": u["file"],
                         "line": line, "handler": handler, "flows": flows})
    # WHY: 操作からたどれなかった FTP 呼出を黙って落とさず unresolved に出す
    attached = {(f["file"], f["line"]) for r in rows for f in (r["flows"] or [])}
    for u in units:
        for call in u["uploads"]:
            if (u["file"], call["line"]) not in attached:
                where = method_at(units, u["file"], call["line"]) or "不明"
                unresolved.append({"file": u["file"], "line": call["line"],
                                   "reason": (f"ソースで判断できなかった所: ファイル連携の呼出し(参照: {where} の第1引数 {call['firstArg']})が、"
                                              f"画面のどの操作(タップ・Enter・F キー・初期表示)の呼出先からも{MAX_DEPTH}段までに辿れない")})
    # WHY: 応答側の画面対応は、流れごとの応答の欄(response_layout)を画面の全 Binding と VM の代入式に突き合わせて出す。
    # 流れの dict は assemble() が request_fields と同じ流儀で拾うので、ここで response_fields を足す。response_layout は内部用で出力に出さない。
    sources = [(None, [b for p in xaml_files for b in xaml_bindings(p)], vm_assignments(units))]
    # WHY: 応答を受けた画面から遷移した先の画面に表示する場合もある。遷移で到達する画面(推移閉包)の XAML と VM も突き合わせる。
    # 遷移先の XAML が解析できないときはここで止めず読み飛ばす(その画面は自分の実行で入力不正として報告される)。
    closure = page_closure(units, xaml_files)
    for xp, dest_units in closure:
        try:
            dest_binds = xaml_bindings(xp)
        except ET.ParseError:
            continue
        sources.append((os.path.basename(xp), dest_binds, vm_assignments(dest_units)))
    # WHY: 要求側の画面項目は、要求の各項目の式(source)が呼出元の画面の XAML の Binding のパスと文字列で完全一致するものだけを結ぶ(部分一致・推測はしない)。
    # 式の先頭の this. を除いた形も候補にする。複数一致したときは文書順の最初の1件。無ければ None。
    # request_fields のリストは assemble() がそのまま拾うので、項目の dict にキー binding を足す。
    own_bindings = sources[0][1]
    # WHY: ダイアログの引数の対応は全 unit の VM から集める(画面ごとの Binding には現れないため)。
    # WHY: 遷移先の VM のダイアログ引数も拾う(ダイアログは遷移先の VM に出ることがあるため)。
    dialogs = dialog_calls(list(units) + [u for _, du in closure for u in du])
    for r in rows:
        for f in (r["flows"] or []):
            f["response_fields"] = response_fields_of(f.pop("response_layout", None), sources, dialogs)
            for item in f["request_fields"]:
                # source が (未設定) のときは項目名(JanCodes[0] など)で照合する。空白を除いて完全一致(部分一致はしない)
                expr = item["field"] if item["source"] == "(未設定)" else item["source"]
                key = re.sub(r"\s", "", expr)
                hit = next((b for b in own_bindings if re.sub(r"\s", "", b["path"]) in (key, re.sub(r"^this\.", "", key))), None)
                item["binding"] = {k: hit[k] for k in ("path", "element", "name", "line")} if hit else None
    unresolved = list({(u["file"], u["line"], u["reason"]): u for u in unresolved}.values())
    return rows, unresolved


def assemble(screen_rows):
    """rows から下書きの events・db_operations・event_processes を組む。

    db_operations は流れ名の初出順。trigger_events はその流れを呼ぶ event_code の配列。
    classification は _MAUI.md §1 の動作場所の語。流れが有ればサーバー(ファイル連携)、無ければ端末アプリ。
    """
    events, processes, ops = [], [], {}
    for r in screen_rows:
        # WHY: 出典は同じ行の source(file・line)から作る。line が無い行は出典を空のまま残す(推測で埋めない)
        # 呼出元: assemble() の events と event_processes の両方で使う。
        src = [{"file": r["file"], "line_start": r["line"], "line_end": r["line"]}] if r.get("line") else []
        transfers = r.get("service_transfers")
        events.append({"event_code": r["code"], "trigger": r["trigger"], "action": r["action"], "content": "",
                       "classification": "サーバー(ファイル連携)" if r["flows"] or transfers else "端末アプリ", "ui_label": r["ui_label"],
                       "source": {"file": r["file"], "line": r["line"], "handler": r["handler"]}, "src": src,
                       **({"service_transfers": transfers} if transfers else {})})
        for c in r["flows"]:
            if c["flow"] is None:
                continue
            # WHY: 流れごとの項目対応は同じ電文コードの最初の呼出しの値を使う(setdefault で最初だけ入る)
            op = ops.setdefault(c["flow"], {"trigger_events": [], "call_sites": [],
                                             "flow_label": c["flow_label"], "request_fields": c["request_fields"],
                                             "response_fields": c.get("response_fields", [])})
            if r["code"] not in op["trigger_events"]:
                op["trigger_events"].append(r["code"])
            site = {"file": c["file"], "line": c["line"]}
            if site not in op["call_sites"]:
                op["call_sites"].append(site)
        processes.append({"event_code": r["code"], "src": src,
                          "details": [f"・{f} の要求ファイルをリクエストする"
                                      for f in dict.fromkeys(c["flow"] for c in r["flows"] if c["flow"] is not None)]})
    db_operations = [{"api_endpoint": {"action": k, "trigger_events": v["trigger_events"],
                                       "call_sites": v["call_sites"], "flow_label": v["flow_label"],
                                       "request_fields": v["request_fields"],
                                       "response_fields": v["response_fields"]}} for k, v in ops.items()]
    exchanges = {r["code"]: [{k: v for k, v in f.items() if k != "field_notes"}
                            for f in r["flows"]] for r in screen_rows}
    return {"events": events, "db_operations": db_operations, "event_processes": processes,
            "exchange_calls": exchanges}


def vm_sources(xaml_path, project_root):
    """XAML ルートの x:DataType（例 vm:InquiryShelfViewModel）のクラスを、ViewModels/ の全 .cs から探す。
    そのクラスを宣言したファイルと、継承の基底クラスを宣言したファイルを返す（重複は除く）。無ければ []。

    WHY: 1つの .cs に複数のクラスが並ぶ（InquiryResultViewModel.cs に基底と派生2つ）。ファイル名の規則では見つからない。
    呼出元: page_sources()。呼出先: なし。
    """
    name = ET.fromstring(read_input(xaml_path)).attrib.get(X_DATA_TYPE, "").split(":")[-1].strip()
    vm_dir = os.path.join(project_root, "ViewModels")
    if not name or not os.path.isdir(vm_dir):
        return []
    files = [os.path.join(vm_dir, f) for f in sorted(os.listdir(vm_dir)) if f.endswith(".cs")]
    decl = re.compile(r"\bclass\s+(\w+)\s*(?::\s*(\w+))?")
    found, todo, seen = [], [name], set()
    while todo and len(seen) < 10:
        cls = todo.pop(0)
        if cls in seen:
            continue
        seen.add(cls)
        for path in files:
            for line in read_lines(path):
                m = decl.search(line)
                if m and m.group(1) == cls:
                    if path not in found:
                        found.append(path)
                    if m.group(2):
                        todo.append(m.group(2))
    return found


def page_sources(xaml_path):
    """1画面の入力を作る。XAML、同名の code-behind（XAML のパス + .cs）、x:DataType の ViewModel。存在するものだけ返す。

    WHY: 画面ごとに設定ファイルを書かずに済ませる。XAML の親フォルダ（Views の親）を MAUI プロジェクトの根とみなす。
    呼出元: main()・run_dir()。呼出先: vm_sources()。
    """
    xaml_path = os.path.abspath(xaml_path)
    project_root = os.path.dirname(os.path.dirname(xaml_path))
    srcs = [xaml_path]
    code_behind = xaml_path + ".cs"
    if os.path.isfile(code_behind):
        srcs.append(code_behind)
    srcs.extend(p for p in vm_sources(xaml_path, project_root) if p not in srcs)
    return srcs


def service_files(srcs):
    """画面が使う Services のファイル(絶対パス、名前順)を返す。1.1 のファイル一覧に出すためのもので、解析の入力ではない。

    WHY: 画面の C#(code-behind とその ViewModel)が名前で使う型のうち、Services/ に同名のファイルがあるものを集める。
    使う型がインターフェースなら、それを実装するクラスのファイルも足す(実際に動くのは実装側のため)。
    ViewModel の基底クラス(全画面で共通)の中身は、画面ごとの利用ではないので数えない。
    入力ハッシュに入れないため read_input は使わない(Services の変更で回答の入力ハッシュが変わらないようにする)。
    呼出元: run_one()。
    """
    xaml = next((s for s in srcs if s.lower().endswith(".xaml")), None)
    services = Path(xaml).parent.parent / "Services" if xaml else None
    if not services or not services.is_dir():
        return []
    by_name = {p.stem: p for p in services.glob("*.cs")}
    strip = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:[^"\\\n]|\\.)*"')
    used, seen_vm = {}, False
    own = {Path(xaml).stem}
    for s in srcs:
        if not s.lower().endswith(".cs"):
            continue
        if f"{os.sep}ViewModels{os.sep}" in s:
            if seen_vm:
                continue
            seen_vm = True
            own.add(Path(s).stem)
        text = strip.sub(" ", Path(s).read_text(encoding="utf-8-sig"))
        for name in dict.fromkeys(re.findall(r"\b[A-Za-z_]\w*\b", text)):
            if name in by_name:
                used[name] = by_name[name]
    texts = {name: strip.sub(" ", path.read_text(encoding="utf-8-sig")) for name, path in by_name.items()}
    # この画面を開く側(Services のモーダル表示など)も、画面と一組の部品として足す
    for name, text in texts.items():
        if any(re.search(rf"\b{re.escape(o)}\b", text) for o in own):
            used[name] = by_name[name]
    for iface in [n for n in used if re.fullmatch(r"I[A-Z]\w*", n)]:
        decl = re.compile(rf"\bclass\s+\w+[^{{;]*:[^{{]*\b{iface}\b")
        for name in by_name:
            if name not in used and decl.search(texts[name]):
                used[name] = by_name[name]
    # 実装クラスが実装するインターフェースのファイルも足す
    for name in list(used):
        for iface in re.findall(r"\bclass\s+\w+[^{;]*:\s*([^{]*)", texts[name]):
            for base in re.findall(r"\bI[A-Z]\w*\b", iface):
                if base in by_name:
                    used[base] = by_name[base]
    return sorted(str(p.resolve()) for p in used.values())


def run_one(screen, srcs, out_path, *, discover=False, config=None):
    """1画面を解析し、下書きを out_path に書く。戻りは (events の件数, unresolved の件数)。

    呼出元: main()・run_dir()。呼出先: build_rows()・load_cs_units()・assemble()。
    """
    inputs = {}
    token = _inputs.set(inputs)
    try:
        if config:
            read_input(config)
        if discover:
            srcs = list(dict.fromkeys(srcs + [p for s in srcs if s.lower().endswith(".xaml")
                                             for p in page_sources(s)]))
        xaml_files = [s for s in srcs if s.lower().endswith(".xaml")]
        units = load_cs_units([s for s in srcs if s.lower().endswith(".cs")])
        rows, unresolved = build_rows(screen, xaml_files, units)
        transfers, prompts, service_unresolved = attach_service_calls(rows, xaml_files, units)
        unresolved += service_unresolved
        out = assemble(rows)
        out["unresolved"] = unresolved
        out["service_transfers"] = transfers
        out["prompt_calls"] = prompts
        out["upload_files"] = upload_files(units)
        out["source_files"] = srcs
        out["related_files"] = service_files(srcs)
        out["input_hashes"] = {str(path): sha256(data).hexdigest() for path, data in sorted(inputs.items())}
    finally:
        _inputs.reset(token)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return len(out.get("events", [])), len(unresolved)


def run_dir(views_dir, out_dir):
    """Views 配下の *Page.xaml を1画面ずつ下書きにし、<画面名>_maui_draft.json を out_dir に書く。

    戻り: 0 = 全画面で unresolved が0件、1 = unresolved が1件以上、2 = 解析できない XAML がある。
    1画面の失敗で止めず、残りも作る。
    呼出元: main()。呼出先: page_sources()・run_one()。
    """
    os.makedirs(out_dir, exist_ok=True)
    code = 0
    for name in sorted(os.listdir(views_dir)):
        if not name.endswith("Page.xaml"):
            continue
        screen = name[: -len(".xaml")]
        try:
            n_events, n_unresolved = run_one(
                screen, [os.path.realpath(os.path.join(views_dir, name))],
                os.path.join(out_dir, screen + "_maui_draft.json"), discover=True)
        except (OSError, UnicodeError, ET.ParseError) as e:
            print(f"[入力不正] {name}: XAML の解析に失敗: {e}")
            code = 2
            continue
        print(f"{name}: events={n_events} unresolved={n_unresolved}")
        if n_unresolved and code == 0:
            code = 1
    return code


def main(argv=None):
    """CLI の入口。--config（1画面、従来どおり）・--page（1画面。関連ファイルを自動で見つける）・--dir（Views の *Page.xaml を全部）。終了コード 0/1/2 を返す。"""
    p = argparse.ArgumentParser(description="MAUI(XAML と C#)の画面から Phase 1 の下書き JSON を作る")
    p.add_argument("--config", help="screen_config.json のパス（1画面）")
    p.add_argument("--page", help="画面の XAML のパス。code-behind と ViewModel を自動で見つける")
    p.add_argument("--dir", help="Views フォルダ。配下の *Page.xaml を全部、下書きにする")
    p.add_argument("--out", help="--config・--page の出力 JSON のパス")
    p.add_argument("--out-dir", help="--dir の出力フォルダ")
    p.add_argument("--screen-name", help="--page の画面名。既定は XAML のファイル名（拡張子を除く）")
    p.add_argument("--source", action="append", default=[], help="追加の C# ソース。複数指定可")
    p.add_argument("--explicit-only", action="store_true", help="--config の指定ファイルだけで抽出を再現する")
    args = p.parse_args(argv)
    if sum(1 for m in (args.config, args.page, args.dir) if m) != 1:
        print("[入力不正] --config・--page・--dir のどれか1つを指定する", file=sys.stderr)
        return 2
    if (args.explicit_only and not args.config) or (args.dir and args.source):
        p.error("--explicit-only は --config 専用。--source は単画面専用")
    if any(not source.lower().endswith(".cs") for source in args.source):
        p.error("--source は C# のパスを指定する")
    if args.dir:
        if not args.out_dir:
            print("[入力不正] --dir には --out-dir が要る", file=sys.stderr)
            return 2
        return run_dir(args.dir, args.out_dir)
    if not args.out:
        print("[入力不正] --config・--page には --out が要る", file=sys.stderr)
        return 2
    try:
        if args.page:
            srcs = [args.page]
            screen = args.screen_name or os.path.splitext(os.path.basename(args.page))[0]
        else:
            with open(args.config, encoding="utf-8") as f:
                cfg = json.load(f)
            screen = cfg.get("screen_name", "")
            srcs = [str(Path(args.config).resolve().parent / os.path.expanduser(os.path.expandvars(s)))
                    for s in cfg.get("source_files", []) if s]
        srcs = list(dict.fromkeys(os.path.realpath(os.path.expanduser(os.path.expandvars(s)))
                                  for s in srcs + args.source))
    except (OSError, json.JSONDecodeError, ET.ParseError) as e:
        print(f"[入力不正] {e}", file=sys.stderr)
        return 2
    missing = [s for s in srcs if not os.path.isfile(s)]
    if not screen or not any(s.lower().endswith(".xaml") for s in srcs) or missing:
        print(f"[入力不正] screen_name が無いか、source_files が空か無いファイルがある: {missing}", file=sys.stderr)
        return 2
    try:
        _, n_unresolved = run_one(screen, srcs, args.out, discover=not args.explicit_only, config=args.config)
    except (OSError, UnicodeError, ET.ParseError) as e:
        print(f"[入力不正] XAML の解析に失敗: {e}", file=sys.stderr)
        return 2
    return 1 if n_unresolved else 0


if __name__ == "__main__":
    sys.exit(main())
