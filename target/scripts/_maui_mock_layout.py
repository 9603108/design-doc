"""MAUI の XAML から、設計書 3.1 の画面配置図の素(配置の木)を作る。

WHY: 3.1 は「エリア名の入れ子」ではなく、ラベルと入力欄を XAML の行・列どおりに並べた配置図にする。
     画面項目(IT)の一覧には AppDropDown(選択欄)や FtpProcessingOverlay(重なる表示)が入らないため、
     項目の一覧とは別に XAML の木をたどる。項目の論理名(確認項目の回答)だけは項目の一覧から行番号で引く。
接続: compose_maui_design.py の main が mock_layout() と mock_ascii() を呼ぶ。
      mock_layout() の戻りは screen_config の diagrams.screen_structure.spec(type=screen_mock)にそのまま入り、
      build_generic_diagram_svg.py の build_screen_mock_svg() が SVG にする。
      mock_ascii() は PNG が作れなかったときだけ docx に出す代替(全角は2桁で桁をそろえる)。
配置の木の要素(k): v=縦の並び / h=横の並び(w=列の幅の指定, c=[{s:列数, e:要素|null}]) / card=枠で囲む /
      repeat=同じ並びの繰り返し / label / input / select / date / check / button / keys / header / image / bar / busy / sep
"""
from pathlib import Path
from unicodedata import east_asian_width
from xml.parsers import expat

from _maui_design_facts import HIDDEN_CONTEXTS, literal

NO_NAME = "論理名未定"
OVERLAY_TITLE = "通信中だけ画面に重なる表示"
OVERLAY_OTHER_TITLE = "処理中だけ画面に重なる表示"


def display_width(text):
    # 丸数字(①など)は East Asian Width が曖昧(A)だが、日本語の等幅フォントでは全角の幅で出るため 2 桁にする
    return sum(2 if east_asian_width(c) in "WF" or "\u2460" <= c <= "\u24ff" else 1 for c in text)


def _parse(path):
    parser = expat.ParserCreate(namespace_separator=" ")
    stack, root = [], []

    def start(tag, attrs):
        node = {"kind": tag.rsplit(" ", 1)[-1], "attrs": attrs, "line": parser.CurrentLineNumber,
                "children": [], "custom": tag.startswith(("clr-namespace:", "using:"))}
        if stack:
            stack[-1]["children"].append(node)
        else:
            root.append(node)
        stack.append(node)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _tag: stack.pop()
    with Path(path).open("rb") as source:
        parser.ParseFile(source)
    return root[0]


def _int(value, default=0):
    return int(value) if value and value.isdigit() else default


def _defs(text):
    """ColumnDefinitions の文字列を、幅の指定の並び(px / star / auto)にする。"""
    out = []
    for token in (text or "").split(","):
        token = token.strip()
        if token.endswith("*"):
            out.append(["star", float(token[:-1] or 1)])
        elif token.lower() == "auto":
            out.append(["auto", 1])
        elif token.replace(".", "", 1).isdigit():
            out.append(["px", float(token)])
    return out


def _own_key(attrs):
    local = (attrs.get("Grid.Row", ""), attrs.get("Grid.Column", ""))
    return local if any(local) else None


def _leaf(kind, key, **fields):
    return {"k": kind, "key": list(key) if key else ["", ""], **fields}


def _collapse(children):
    children = [c for c in children if c]
    if not children:
        return None
    return children[0] if len(children) == 1 else {"k": "v", "c": children}


def _spans_text(node):
    """FormattedText の Span の固定の文言をつなぐ。"""
    parts = []
    for child in node["children"]:
        if child["kind"] == "Span" and literal(child["attrs"].get("Text")):
            parts.append(literal(child["attrs"]["Text"]))
        parts.append(_spans_text(child))
    return "".join(parts)


def _descendants(node):
    for child in node["children"]:
        yield child
        yield from _descendants(child)


def _conv(node, key, ctx):
    """XAML の1要素を、配置の木の要素にする(描かない要素は None)。"""
    kind, attrs = node["kind"], node["attrs"]
    if "." in kind or kind in HIDDEN_CONTEXTS:
        return None
    key = key or _own_key(attrs)
    name, data_type = ctx["names"].get(node["line"], ("", ""))
    name = "" if name == NO_NAME else name
    if node["custom"] and kind.endswith("Overlay"):
        ctx["overlays"].append(node)
        return None
    if kind == "AppHeader":
        return _leaf("header", key, text=name or literal(attrs.get("Title")) or "題名")
    if kind == "AppActionBar":
        slots = []
        for number in range(1, 5):
            raw = attrs.get(f"F{number}Text")
            caption = "" if raw is None else (literal(raw) or "(実行時の値)")
            slots.append([f"F{number}", caption])
        return _leaf("keys", key, slots=slots)
    if kind in ("AppEntry", "Entry", "Editor", "SearchBar"):
        # WHY: 欄の中の薄い文字は、XAML の Placeholder か初期表示の文字(固定の Text)があるときだけ出す。
        #      項目名(hint)は、ラベルの無い欄の見分けにだけ _fill_hints が使う(ラベルと同じ名前が二重に出ないように)。
        text = "日付" if data_type == "date" else (literal(attrs.get("Placeholder")) or literal(attrs.get("Text")))
        return _leaf("input", key, text=text, hint=name, ro=attrs.get("IsReadOnly", "").lower() == "true")
    if kind in ("Picker", "AppDropDown"):
        return _leaf("select", key, text=literal(attrs.get("Title")), hint=name)
    if kind == "DatePicker":
        return _leaf("date", key, text="日付")
    if kind in ("Switch", "CheckBox"):
        return _leaf("check", key, text=name or "選択")
    if kind in ("Button", "ImageButton"):
        return _leaf("button", key, text=literal(attrs.get("Text")) or literal(attrs.get("Content")) or name or "ボタン")
    if kind == "Image":
        return _leaf("image", key, text=name or "画像")
    if kind == "ActivityIndicator":
        return _leaf("busy", key)
    if kind == "ProgressBar":
        return _leaf("bar", key)
    if kind == "BoxView":
        return _leaf("sep", key)
    if kind == "Label":
        if literal(attrs.get("Text")):
            return _leaf("label", key, text=literal(attrs["Text"]), bound=False)
        if "FormattedText" in attrs or any(c["kind"].endswith(".FormattedText") for c in node["children"]):
            return _leaf("label", key, text=_spans_text(node) or name or "表示項目", bound=False)
        if "Text" in attrs:
            return _leaf("label", key, text=name or "表示項目", bound=True)
        return None
    if kind in ("CollectionView", "ListView"):
        templates = [c for c in node["children"] if c["kind"].endswith(".ItemTemplate")]
        inner = _collapse([_conv(g, key, ctx) for t in templates for g in t["children"]])
        return {"k": "repeat", "c": inner} if inner else _leaf("label", key, text=name or "一覧", bound=True)
    if kind == "Grid":
        return _grid(node, key, ctx)
    children = [_conv(c, key, ctx) for c in node["children"]]
    if kind == "HorizontalStackLayout":
        cells = [{"s": 1, "e": c} for c in children if c]
        return {"k": "h", "w": [["auto", 1]] * len(cells), "c": cells} if cells else None
    if kind in ("Border", "Frame"):
        kinds = {d["kind"] for d in _descendants(node)}
        if "AbsoluteLayout" in kinds and not kinds & {"Label", "AppEntry", "Entry", "Button"}:
            return _leaf("bar", key)
        inner = _collapse(children)
        return {"k": "card", "c": inner} if inner else None
    return _collapse(children)


def _grid(node, key, ctx):
    columns = _defs(node["attrs"].get("ColumnDefinitions"))
    placed = []
    for child in node["children"]:
        # 他の行をまたいで被せる Grid(バージョン確認中の待ち表示など)は、画面に重なる表示として別に描く
        if child["kind"] == "Grid" and _int(child["attrs"].get("Grid.RowSpan")) >= 2:
            ctx["overlays"].append(child)
            continue
        element = _conv(child, key, ctx)
        if element:
            attrs = child["attrs"]
            placed.append((_int(attrs.get("Grid.Row")), _int(attrs.get("Grid.Column")),
                           max(_int(attrs.get("Grid.ColumnSpan"), 1), 1), element))
    if not placed:
        return None
    count = max(len(columns), max(c + s for _, c, s, _ in placed))
    weights = columns + [["star", 1]] * (count - len(columns))
    rows = []
    for row in sorted({r for r, _, _, _ in placed}):
        by_col = {}
        for r, c, s, element in placed:
            if r == row:
                by_col.setdefault(c, []).append((s, element))
        cells, col = [], 0
        for c in sorted(by_col):
            if c > col:
                cells.append({"s": c - col, "e": None})
            span = max(s for s, _ in by_col[c])
            cells.append({"s": span, "e": _collapse([e for _, e in by_col[c]])})
            col = c + span
        if col < count:
            cells.append({"s": count - col, "e": None})
        if len(cells) == 1 and cells[0]["e"] and cells[0]["s"] >= count:
            rows.append(cells[0]["e"])
        else:
            rows.append({"k": "h", "w": weights, "c": cells})
    return _collapse(rows)


def _children(element):
    """配置の木の子(空の列は None)。葉は子を持たない。"""
    kind = element["k"]
    if kind == "v":
        return element["c"]
    if kind == "h":
        return [cell["e"] for cell in element["c"]]
    return [element["c"]] if kind in ("card", "repeat") else []


def _walk(element):
    """配置の木の葉を文書順に返す。"""
    if not element:
        return
    if "key" in element:
        yield element
    for child in _children(element):
        yield from _walk(child)


def _fill_hints(tree):
    """入力欄・選択欄の薄い文字を決める。Placeholder や初期表示の文字があればそれを使い、無ければ空の枠にする。

    WHY: 項目名を薄い文字にすると、左のラベルと同じ名前が二重に出る。欄の前に固定のラベルがあるとき(ラベルの右に欄が並ぶ行、
    欄が続く行、見出しのラベルの下の欄の行)は、欄はラベルで見分けがつくので空にする。ラベルと欄の間にボタン・表示値のラベルなど
    を挟むと続きではなくなる。ラベルの無い単独の欄だけ、項目名(名前が無ければ欄の種類の語)を出して見分けに使う。
    呼出元: mock_layout()。hint は配置の木に残さない。
    """
    captioned = False
    for leaf in _walk(tree):
        kind = leaf["k"]
        if kind in ("input", "select"):
            hint = leaf.pop("hint", "")
            if not leaf["text"] and not captioned:
                leaf["text"] = hint or ("選択" if kind == "select" else "入力欄")
        elif kind != "date":
            captioned = kind == "label" and not leaf["bound"]


def _prune(element, key):
    """指定のエリアの葉だけを残す。横並びは、抜けた列を空にして幅を保つ。"""
    if not element:
        return None
    kind = element["k"]
    if "key" in element:
        return element if tuple(element["key"]) == key else None
    if kind == "v":
        return _collapse([_prune(c, key) for c in element["c"]])
    if kind == "h":
        cells = [{"s": c["s"], "e": _prune(c["e"], key)} for c in element["c"]]
        return {**element, "c": cells} if any(c["e"] for c in cells) else None
    inner = _prune(element["c"], key)
    return {**element, "c": inner} if inner else None


def _strip(element):
    """スペックに残す形にする(エリアの照合用の key を落とす)。"""
    if isinstance(element, dict):
        return {k: _strip(v) for k, v in element.items() if k != "key"}
    if isinstance(element, list):
        return [_strip(v) for v in element]
    return element


def mock_layout(page, layout, area_of_key):
    """画面の配置図の素を返す。{areas: [{id, name, tree}], overlays: [{title, tree}]}。

    area_of_key: {(Grid.Row, Grid.Column): area_no} 画面項目のエリアの分け方(compose_maui_design.layout_data と同じ)。
    """
    names = {}
    for item in layout["items"]:
        if item.get("src"):
            names.setdefault(item["src"][0]["line_start"], (item["item_name"], item["data_type"]))
    ctx = {"names": names, "overlays": []}
    tree = _conv(_parse(page), None, ctx)
    leaves = list(_walk(tree))
    # 項目の一覧に無い部品(選択欄など)は、直前の項目のエリアに入れる。先頭に来る分は、次の項目のエリア
    known = set(area_of_key)
    last = None
    for leaf in leaves:
        if tuple(leaf["key"]) in known:
            last = tuple(leaf["key"])
        elif last:
            leaf["key"] = list(last)
    last = None
    for leaf in reversed(leaves):
        if tuple(leaf["key"]) in known:
            last = tuple(leaf["key"])
        elif last:
            leaf["key"] = list(last)
    _fill_hints(tree)
    key_of_area = {area_no: key for key, area_no in area_of_key.items()}
    areas = []
    for area in layout["areas"]:
        key = key_of_area.get(area["area_no"])
        subtree = _prune(tree, key) if key else None
        areas.append({"id": area["area_no"], "name": area["area_name"],
                      "tree": _strip(subtree) if subtree else {"k": "label", "text": "(画面に表示する部品なし)", "bound": True}})
    overlays = []
    for node in ctx["overlays"]:
        sub = {"names": {}, "overlays": []}
        if node["custom"]:
            title = OVERLAY_TITLE if node["kind"].startswith("Ftp") else OVERLAY_OTHER_TITLE
            control = Path(page).parent / "Controls" / f"{node['kind']}.xaml"
            inner = _conv(_parse(control), None, sub) if control.exists() else None
        else:
            title = OVERLAY_OTHER_TITLE
            inner = _collapse([_conv(c, None, sub) for c in node["children"]])
        _fill_hints(inner)
        overlays.append({"title": title, "tree": _strip(inner) if inner else {"k": "label", "text": "(待ち表示)", "bound": True}})
    return {"areas": areas, "overlays": overlays}


# ---- ASCII の代替(PNG が作れなかったときだけ docx に出す) ----

def _pad(text, width):
    return text + " " * max(width - display_width(text), 0)


def _lines(element):
    kind = element["k"]
    text = element.get("text", "")
    if kind == "label":
        return text.split("\n")
    if kind in ("input", "date"):
        return ["[ " + _pad(text, 10) + " ]"]
    if kind == "select":
        return ["[ " + _pad(text, 10) + " v ]"]
    if kind == "button":
        return [f"[{text}]"]
    if kind == "check":
        return [f"[ ] {text}"]
    if kind == "header":
        return [text]
    if kind == "image":
        return [f"[画像 {text}]"]
    if kind == "bar":
        return ["[====      ]"]
    if kind == "busy":
        return ["(待ち表示)"]
    if kind == "sep":
        return []
    if kind == "keys":
        return [" ".join(f"[{key} {caption}]" if caption else f"[{key} ]" for key, caption in element["slots"])]
    if kind == "card":
        return _lines(element["c"])
    if kind == "repeat":
        return _lines(element["c"]) + ["(2段目以降 同じ並び)"]
    if kind == "h":
        return _row_lines(element, _row_widths([element]))
    out, index, children = [], 0, _flat(element["c"])
    while index < len(children):
        if children[index]["k"] != "h":
            out += _lines(children[index])
            index += 1
            continue
        end = index
        while end < len(children) and children[end]["k"] == "h":
            end += 1
        group = children[index:end]
        widths = _row_widths(group)
        for row in group:
            out += _row_lines(row, widths)
        index = end
    return out


def _cell_lines(cell):
    return _lines(cell["e"]) if cell["e"] else [""]


def _flat(children):
    """枠(card)を開いた並び。ASCII では枠を描かないので、枠をまたいで列をそろえる。"""
    out = []
    for child in children:
        if child["k"] == "card":
            inner = child["c"]
            out += _flat(inner["c"] if inner["k"] == "v" else [inner])
        else:
            out.append(child)
    return out


def _row_widths(rows):
    """連なる横並びの行をまとめて、列ごとの幅(全角2桁)をそろえる。"""
    widths = []
    for row in rows:
        for i, cell in enumerate(row["c"]):
            width = max(display_width(line) for line in _cell_lines(cell))
            if i == len(widths):
                widths.append(width)
            else:
                widths[i] = max(widths[i], width)
    return widths


def _row_lines(row, widths):
    cells = [_cell_lines(cell) for cell in row["c"]]
    height = max(len(c) for c in cells)
    out = []
    for n in range(height):
        parts = [_pad(c[n] if n < len(c) else "", widths[i]) for i, c in enumerate(cells)]
        out.append("  ".join(parts).rstrip())
    return out


def mock_ascii(mock, inner=44):
    """エリアを上から下へ積み、エリアごとに横線で区切った配置の図(等幅の文字)。全角は2桁として桁をそろえる。"""
    blocks = [(f"[{a['id']}] {a['name']}", _lines(a["tree"])) for a in mock["areas"]]
    blocks += [(f"[重なり表示] {o['title']}", _lines(o["tree"])) for o in mock["overlays"]]
    inner = max([inner] + [display_width(title) for title, _ in blocks]
                + [display_width("  " + line) for _, lines in blocks for line in lines])
    border = "+" + "-" * (inner + 2) + "+"
    rows = [border]
    for title, lines in blocks:
        for line in [title] + ["  " + line for line in lines]:
            rows.append("| " + _pad(line, inner) + " |")
        rows.append(border)
    return "\n".join(rows)
