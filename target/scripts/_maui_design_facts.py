"""Source facts used by the MAUI design document composer."""
import json
import re
from hashlib import sha256
from pathlib import Path
from xml.parsers import expat

from extract_maui_draft import body_end, command_name, find_methods, load_cs_units, match_bracket, method_candidates
from maui_xaml_scan import is_event_attr


XAML_NS = "http://schemas.microsoft.com/winfx/2009/xaml"
ENTRY_TYPES = {"Entry", "AppEntry", "Editor", "SearchBar", "Picker", "AppDropDown", "DatePicker", "Switch", "CheckBox"}
# 選んだ値を持つ選択欄。項目の結び付き先は候補の一覧ではなく選んだ値にする
SELECT_TYPES = {"Picker", "AppDropDown"}
LEAF_TYPES = {"Button", "Label", "Image", "ImageButton", "ActivityIndicator", "ProgressBar",
              "AppHeader", "AppActionBar", "CollectionView", "ListView", "WebView", "BoxView"}
TEXT_KEYS = ("Text", "Title", "Placeholder", "Content", "Description", "Name")
HIDDEN_CONTEXTS = {"Resources", "ResourceDictionary", "Style", "Setter", "Triggers", "Behaviors"}
CSHARP_STRING = r'"(?:[^"\\]|\\.)*"'


def code_without_comments(text):
    comments = re.compile(rf'{CSHARP_STRING}|@"(?:[^"]|"")*"|//[^\n]*|/\*[\s\S]*?\*/')
    return comments.sub(lambda match: re.sub(r"[^\n]", " ", match[0])
                        if match[0].startswith(("//", "/*")) else match[0], text)


def ref(file, line, end=None):
    return [{"file": str(file), "line_start": line, "line_end": end or line}] if line else []


def literal(value):
    return value.strip() if value and not value.lstrip().startswith("{") else ""


def binding_path(value):
    if not value or not value.startswith("{Binding"):
        return None
    result = re.search(r"Path=([^,}\s]+)", value) or re.match(r"\{Binding\s+([A-Za-z_][\w.\[\]]*)\s*(?:,|\})", value)
    return result.group(1) if result else None


def xaml_layout(page):
    """Extract actual element/attribute locations, ignoring resources and style definitions."""
    parser = expat.ParserCreate(namespace_separator=" ")
    nodes, stack, all_nodes = [], [], []

    def start(tag, attrs):
        kind = tag.rsplit(" ", 1)[-1]
        parent = stack[-1] if stack else None
        excluded = kind.rsplit(".", 1)[-1] in HIDDEN_CONTEXTS or (parent and parent["excluded"])
        node = {"kind": kind, "attrs": attrs, "line": parser.CurrentLineNumber,
                "parent": parent, "excluded": excluded, "children": [],
                "custom": tag.startswith(("clr-namespace:", "using:"))}
        if parent:
            parent["children"].append(node)
        stack.append(node)
        all_nodes.append(node)
        if not excluded:
            nodes.append(node)

    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _tag: stack.pop()
    with Path(page).open("rb") as source:
        parser.ParseFile(source)

    def contains(root, target):
        while target:
            if target is root:
                return True
            target = target["parent"]
        return False

    def state(node, key, true_word, false_word):
        uncertain = False
        while node:
            attrs = node["attrs"]
            value = attrs.get(key, "").lower()
            dynamic = node["custom"] or bool(attrs.get("Style"))
            # A merged external dictionary may supply an implicit style for this node.
            for resource in all_nodes:
                if resource["kind"] != "ResourceDictionary" or not resource["attrs"].get("Source"):
                    continue
                owner = resource["parent"]
                while owner and owner["excluded"]:
                    owner = owner["parent"]
                if owner and contains(owner, node):
                    dynamic = True
            for setter in all_nodes:
                if setter["kind"] != "Setter" or setter["attrs"].get("Property", "").rsplit(".", 1)[-1] != key:
                    continue
                target = setter["attrs"].get("TargetName")
                owner = setter["parent"]
                while owner and owner["excluded"]:
                    owner = owner["parent"]
                style = setter["parent"]
                while style and style["kind"] != "Style":
                    style = style["parent"]
                if target:
                    dynamic |= target == attrs.get(f"{XAML_NS} Name")
                elif style and owner and contains(owner, node):
                    if not style["attrs"].get(f"{XAML_NS} Key"):
                        target_type = style["attrs"].get("TargetType", "").split(":")[-1]
                        dynamic |= target_type == node["kind"] or not target_type or node["custom"]
                elif owner is node:
                    dynamic = True
            for style in all_nodes:
                if style["kind"] != "Style" or not style["attrs"].get("BasedOn") or style["attrs"].get(f"{XAML_NS} Key"):
                    continue
                owner = style["parent"]
                while owner and owner["excluded"]:
                    owner = owner["parent"]
                target_type = style["attrs"].get("TargetType", "").split(":")[-1]
                if owner and contains(owner, node) and (target_type == node["kind"] or not target_type or node["custom"]):
                    dynamic = True
            dynamic |= any(child["kind"].endswith(".Triggers") for child in node["children"])
            if value == "false" and not dynamic:
                return false_word
            uncertain |= dynamic or bool(value and value != "true" and value != "false")
            node = node["parent"]
        return "未確定" if uncertain else true_word

    def display(node):
        attrs = node["attrs"]
        return next((literal(attrs.get(key)) for key in TEXT_KEYS if literal(attrs.get(key))), "")

    title = literal(nodes[0]["attrs"].get("Title"))
    if not title:
        title = next((display(n) for n in nodes if n["kind"] == "AppHeader" and display(n)), "")
    items = []
    for node in nodes:
        attrs, kind = node["attrs"], node["kind"]
        if kind not in ENTRY_TYPES | LEAF_TYPES and not any(k in attrs for k in ("Command", "ReturnCommand", "Clicked")):
            continue
        if kind == "Label" and not any(k in attrs for k in ("Text", "FormattedText")):
            continue
        text = display(node)
        label = text
        label_src = []
        if (kind == "Label" and not label and binding_path(attrs.get("Text"))
                and attrs.get("Style") == "{StaticResource ValueLabelStyle}" and node["parent"]
                and node["parent"]["kind"] == "Grid"):
            siblings = [s for s in node["parent"]["children"] if not s["excluded"]]
            if len(siblings) == 2 and siblings[1] is node:
                caption = siblings[0]
                cattrs = caption["attrs"]
                if (caption["kind"] == "Label" and literal(cattrs.get("Text"))
                        and cattrs.get("Style") == "{StaticResource FieldLabelStyle}"
                        and cattrs.get("Grid.Row", "0") == attrs.get("Grid.Row", "0")
                        and cattrs.get("Grid.Column") == "0" and attrs.get("Grid.Column") == "1"
                        and all(s["attrs"].get(span, "1") == "1" for s in siblings
                                for span in ("Grid.RowSpan", "Grid.ColumnSpan"))):
                    label = literal(cattrs["Text"])
                    label_src = ref(page, caption["line"])
        heading_node = None
        if kind in ENTRY_TYPES and not label and node["parent"]:
            siblings = node["parent"]["children"]
            headings = [s for s in siblings if s["kind"] == "Label" and display(s)
                        and s["attrs"].get("Grid.Row", "0") == attrs.get("Grid.Row", "0")]
            if len(headings) == 1:
                label = display(headings[0])
                heading_node = headings[0]
            elif "StackLayout" in node["parent"]["kind"]:
                # 縦に積む並びでは、入力欄の直前の見出しがその欄の名前
                at = next(i for i, s in enumerate(siblings) if s is node)
                before = siblings[at - 1] if at else None
                if before and before["kind"] == "Label" and literal(before["attrs"].get("Text")):
                    label = literal(before["attrs"]["Text"])
                    heading_node = before
        # WHY: x:Name の無いスワイプ・行タップの項目は、操作の向きを項目名にする(名前が無いと論理名未定になるため)
        if not label and kind == "SwipeGestureRecognizer" and attrs.get("Direction") in ("Up", "Down"):
            label = {"Up": "上スワイプ", "Down": "下スワイプ"}[attrs["Direction"]]
        if not label and kind == "TapGestureRecognizer":
            label = "行タップ"
        # 項目に結べる操作の名前(Command・イベントのハンドラ)。events との突き合わせに使う
        handlers = []
        for key, value in attrs.items():
            short = key.rsplit(" ", 1)[-1].rsplit(".", 1)[-1]
            if short in ("Command", "ReturnCommand", "ActivateCommand"):
                handlers.append(command_name(value))
            elif is_event_attr(short):
                handlers.append(value)
        next_field = next((re.search(r"Reference\s+(?:Name=)?(\w+)", value) for key, value in attrs.items()
                           if key.rsplit(" ", 1)[-1].endswith("NextField")), None)
        string_format = re.search(r"StringFormat=(?:'([^']*)'|([^,}]+))", " ".join(attrs.values()))
        ancestor = node
        placement = []
        while ancestor:
            local = [ancestor["attrs"].get(k, "") for k in ("Grid.Row", "Grid.Column")]
            if any(local):
                placement.insert(0, local)
            ancestor = ancestor["parent"]
        items.append({
            "kind": kind, "name": attrs.get(f"{XAML_NS} Name"), "label": label,
            "text": next((literal(attrs.get(k)) for k in ("Text", "Title", "Content") if literal(attrs.get(k))), ""),
            "binding": next((attrs[k] for k in (("SelectedItem",) if kind in SELECT_TYPES else ())
                             + ("Text", "ItemsSource", "SelectedItem", "Value", "IsChecked")
                             if binding_path(attrs.get(k))), ""),
            "placement": placement, "command": attrs.get("Command") or attrs.get("ReturnCommand"),
            "readonly": attrs.get("IsReadOnly", "").lower() == "true",
            "readonly_dynamic": attrs.get("IsReadOnly", "").startswith("{"),
            "max_length": attrs.get("MaxLength", ""),
            "keyboard": attrs.get("Keyboard", ""), "placeholder": literal(attrs.get("Placeholder")),
            "format": literal(attrs.get("Format")) or (string_format and (string_format[1] or string_format[2]).strip()) or "",
            "direction": attrs.get("Direction", ""), "handlers": [h for h in handlers if h],
            "items_source": binding_path(attrs.get("ItemsSource")) or "",
            "next_field": next_field[1] if next_field else "", "heading_for": None, "tap_disabled": False,
            "bar_keys": [],
            "_node": node, "_heading_node": heading_node,
            "active": state(node, "IsEnabled", "活性", "非活性"),
            "visible": state(node, "IsVisible", "表示", "非表示"),
            "src": ref(page, node["line"]) + label_src,
        })
        if kind == "AppActionBar":
            bar = items[-1]
            for key, value in attrs.items():
                if not re.fullmatch(r"F\d+Text", key) or not literal(value):
                    continue
                bar["bar_keys"].append((key[:-4], literal(value)))
                items.append({**bar,
                    "kind": "Button", "name": key[:-4], "label": literal(value), "text": literal(value),
                    "bar_keys": [], "handlers": [], "_node": None, "_heading_node": None,
                    "tap_disabled": attrs.get(f"{key[:-4]}IsTapEnabled", "").lower() == "false"})
    # 入力欄と見出しの対応(見出しの側に、どの入力欄の見出しかを持たせる)。物としての XML ノードはここで捨てる
    by_node = {id(f["_node"]): i for i, f in enumerate(items) if f["_node"] is not None}
    for index, fact in enumerate(items):
        heading = by_node.get(id(fact["_heading_node"])) if fact["_heading_node"] is not None else None
        if heading is not None:
            items[heading]["heading_for"] = index
    for fact in items:
        del fact["_node"], fact["_heading_node"]
    return title, items


def implementation_end(unit, method):
    """Find the boundary of an ordinary C# block or expression-bodied method."""
    start = method["line"] - 1
    lines = unit["lines"][start:body_end(unit, method)]
    text = "\n".join(lines)
    tokens = re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|@"(?:[^"]|"")*"|"(?:[^"\\]|\\.)*"'
                        r"|'(?:[^'\\]|\\.)*'|=>|[{};]")
    depth = 0
    expression = False
    for token in tokens.finditer(text):
        value = token[0]
        if value == "=>":
            expression |= depth == 0
        elif value == "{":
            depth += 1
        elif value == "}":
            depth -= 1
            if depth <= 0 and not expression:
                return start + text.count("\n", 0, token.start()) + 1
        elif value == ";" and depth == 0 and expression:
            return start + text.count("\n", 0, token.start()) + 1
    return method["line"]


def processing_facts(draft):
    """Resolve direct handlers and preserve lexical order of recognized statements."""
    units = load_cs_units(p for p in draft["source_files"] if p.lower().endswith(".cs"))
    by_name = {unit["file"]: unit["path"] for unit in units}
    for name in draft["input_hashes"]:
        by_name.setdefault(Path(name).name, name)
    implementations = {}
    for event in draft["events"]:
        handler = event["source"]["handler"]
        if not handler:
            continue
        hits = []
        for candidate in method_candidates(handler):
            hits = find_methods(units, candidate)
            if hits:
                break
        if len(hits) > 1:
            own = [hit for hit in hits if hit[0]["file"] == event["source"]["file"]]
            if len(own) == 1:
                hits = own
        if len(hits) != 1:
            continue
        unit, method = hits[0]
        start, end = method["line"], implementation_end(unit, method)
        facts = []
        code = code_without_comments("\n".join(unit["lines"][start:end]))
        for line, raw in enumerate(code.splitlines(), start + 1):
            statement = raw.strip()
            kind = next((kind for pattern, kind in (
                (r"(?:else\b|if\s*\(|switch\s*\(|case\s+)", "branch"),
                (r"(?:return|throw)\b", "exit"),
                (r"(?:var\s+\w+\s*=\s*)?await\b", "wait"),
                (r"(?:this\.)?\w+(?:\.\w+)*\s*=(?!=)", "assignment"),
            ) if re.match(pattern, statement)), None)
            if kind:
                facts.append({"kind": kind, "statement": statement, "src": ref(unit["path"], line)})
        implementations[event["event_code"]] = {"src": ref(unit["path"], start, end), "facts": facts}
    return implementations, by_name


# WHY: 実行時の値は C# の変数名ではなく、読み手向けの全角括弧の表記で6章に出す
HOLE_NAMES = {"code": "コード", "fileName": "ファイル名", "reason": "理由", "remotePath": "パス",
              "missingMaster": "名称", "name": "名称"}


def runtime_holes(message):
    """文面に残る {変数名} を（…）に置き換える。alert_messages が呼ぶ。"""
    return re.sub(r"\{([A-Za-z_][\w.]*)\}", lambda hole: f"（{HOLE_NAMES.get(hole[1], '値')}）", message)


def alert_messages(source_files, page, hashes, sites=(), unread=None):
    """Read the second argument of known dialog calls (literal, interpolated literal or constant).

    リテラル・定数で読めない式は _maui_message_texts.message_texts で解き、出うる文面ごとに行を作る。

    sites は _maui_logic_facts.check_sites の結果。検査の箇所の文面も一覧に入れ、各 site に message を書き戻す。
    unread(list)を渡すと、文面が読めない呼出し(変数・関数の戻りなど)を {file, line, text: None} で足す。
    接続: compose_maui_design.py の main が呼ぶ。
    """
    # WHY: 循環 import を避けるため関数内で読む(_maui_service_calls は extract_maui_draft を読む)
    from _maui_service_calls import _args, _mask, _service_units, _span, _texts, _types
    from _maui_message_texts import message_texts

    class Consulted(dict):
        """引いた型の宣言を覚える型の表。WHY: 文面を読んだサービスのファイルも hashes に入れるため。"""
        used = set()

        def get(self, key, default=None):
            found = super().get(key, default)
            self.used.update(d["unit"]["path"] for d in found or [])
            return found

    csharp_string = CSHARP_STRING
    # WHY: 引数は改行・入れ子の括弧・補間を含むので、正規表現で切らず括弧の対応で切り出す
    alert = re.compile(r"\b(ShowAlertAsync|ShowErrorAsync|ShowWarningAsync|ShowConfirmAsync|DisplayAlert)\s*\(")
    project = Path(page).parent.parent
    project_files = {}
    messages = {}
    calls = []
    for source_file in source_files:
        if not source_file.lower().endswith(".cs"):
            continue
        text = code_without_comments(Path(source_file).read_text(encoding="utf-8-sig"))
        # ダイアログの実装そのものは引数の中継なので、呼出しに数えない
        if source_file.endswith("DialogService.cs"):
            continue
        code = _mask(text, True)
        for match in alert.finditer(code):
            args = _args(text, code, match.end() - 1)
            # 宣言(string title, string message)と、文面の無い形は呼出しではない
            if len(args) < 2 or args[1].startswith("string "):
                continue
            line = text.count("\n", 0, match.start()) + 1
            end = line + text[match.start():match_bracket(code, match.end() - 1)].count("\n")
            raw = re.sub(r"^message\s*:\s*", "", args[1])
            calls.append((match[1], raw, source_file, line, None, end))
    calls += [("", site["raw"], site["file"], site["line"], site, site["line"]) for site in sites]
    missed = []
    types, caller_units = None, {}

    def resolved(raw, source_file, line):
        """呼出しを含むメソッドを本文にして、式 raw から出うる文面の一覧を読む。"""
        nonlocal types
        if types is None:
            types = Consulted(_types(_service_units(project / "Services")))
        if source_file not in caller_units:
            caller_units[source_file] = load_cs_units([Path(source_file)])[0]
        unit = caller_units[source_file]
        text = _texts(unit)[0]
        around = [m for m in unit["methods"] if m["line"] <= line <= body_end(unit, m)]
        body = _span(text, unit, max(around, key=lambda m: m["line"])) if around else text
        Consulted.used.clear()
        found = message_texts(raw, body, types, Path(source_file).stem.split(".")[0], text)
        if found:
            for path in Consulted.used:
                hashes[str(Path(path).resolve())] = sha256(Path(path).read_bytes()).hexdigest()
        return found

    for call, raw, source_file, line, site, end in calls:
        expression, found = raw, None
        sources = ref(source_file, line)
        if re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", raw):
            owner, *_, field = raw.split(".") if "." in raw else ("", raw)
            if owner in ("", "Messages"):
                owner = Path(source_file).stem
            if owner not in project_files:
                project_files[owner] = [file for file in project.rglob(owner + ".cs")
                                        if not {"obj", "bin", "Tests", ".git"}.intersection(file.relative_to(project).parts)]
            files = project_files[owner]
            constants = []
            if len(files) == 1:
                constant = files[0]
                data = constant.read_bytes()
                constant_text = data.decode("utf-8-sig")
                constants = list(re.finditer(rf"\bconst\s+string\s+{re.escape(field)}\s*=\s*({csharp_string})\s*;",
                                             constant_text))
            if len(constants) == 1:
                hashes[str(constant.resolve())] = sha256(data).hexdigest()
                raw = constants[0][1]
                sources += ref(constant, constant_text.count("\n", 0, constants[0].start()) + 1)
            else:
                found = resolved(expression, source_file, line)
        if found is None:
            try:
                # 補間文字列は {名前} を残した文面にする
                message = json.loads(raw[1:] if raw.startswith('$"') else raw)
                found = [message] if message else []
                if not message:
                    continue
            except json.JSONDecodeError:
                found = resolved(expression, source_file, line)
        if not found:
            missed.append((source_file, line, end, site))
            continue
        found = list(dict.fromkeys(runtime_holes(message) for message in found))
        for message in found:
            # WHY: 失敗の文面・検査で止める文面は「情報」にしない(呼出しが共通の ShowAlertAsync でも文面と箇所で分ける)
            if call == "ShowErrorAsync" or "失敗" in message:
                severity = "error"
            elif call == "ShowWarningAsync" or site or re.search(
                    r"誤り|ください|下さい|上回|異な|できません|存在しません|警告|注意|確認してください", message):
                severity = "warning"
            else:
                severity = "info"
            row = messages.setdefault(message, {"message": message, "severity": severity, "src": []})
            if ("info", "warning", "error").index(severity) > ("info", "warning", "error").index(row["severity"]):
                row["severity"] = severity
            if call == "ShowConfirmAsync":
                row["confirm"] = True
            row["src"].extend(source for source in sources if source not in row["src"])
        if site is not None:
            # 検査の行は1箇所1文面なので、最初の文面を持たせる
            site["message"] = found[0]
    if unread is not None:
        for source_file, line, end, site in missed:
            # 検査の箇所が同じ呼出しの文面を持つときは、確認項目にしない
            if site is None and not any(s.get("message") and str(s["file"]) == str(source_file)
                                        and line <= s["line"] <= end for s in sites):
                unread.append({"file": source_file, "line": line, "text": None})
    for i, message in enumerate(messages.values(), 1):
        prefix = {"error": "E", "warning": "W", "info": "I"}[message["severity"]]
        message["message_id"] = message["code"] = f"MS{prefix}{i:05d}"
    return list(messages.values())
