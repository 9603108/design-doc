"""画面の呼び名、画面を離れる操作、画面遷移と引き継ぎ項目を C# から機械で拾う。

接続: compose_maui_design.py と _maui_common_parts.py が呼ぶ。条件や日本語名の解釈は確認項目にする(呼出元の Review を使う)。
"""
import re
from pathlib import Path

from extract_maui_draft import load_cs_units
from _maui_design_facts import code_without_comments, ref, xaml_layout
from _maui_flow_facts import method_lines

IGNORED_DIRS = {"obj", "bin", "Tests", ".git"}
NAVIGATE = re.compile(r'(?:GoToAsync|NavigateAsync)\s*\(\s*(?:"(\.\.)"|AppRoutes\.(\w+))')


def _code(path):
    return code_without_comments(Path(path).read_text(encoding="utf-8-sig"))


def plain_name(text):
    """画面名から装飾記号(★など)を除く。丸かっこ・中黒は残す。

    WHY: 画面名は設計書の見出しとファイル名に使うため、表示上の飾りは持ち込まない。表示タイトルそのものを引用する欄には使わない。
    接続: screen_name と compose_maui_design.py の画面名の決定が呼ぶ。
    """
    return re.sub(r"[★☆●○◎■□◆◇▲△▼▽※♪]", "", text).strip()


def screen_name(page, project):
    """画面の日本語の呼び名。案件設定 maui_screen_names、XAML の Title、ViewModel の固定 Title の順。読めなければ空。"""
    named = project.get("maui_screen_names", {}).get(Path(page).stem)
    if named:
        return named
    from compose_maui_design import business_name, view_model_title
    title = xaml_layout(str(page))[0] if Path(page).is_file() else ""
    if title and business_name(title):
        return plain_name(title)
    return plain_name(view_model_title(str(page))) if Path(page).is_file() else ""


def routes(root):
    """ルート定義の {ルート名: ページのクラス名}。"""
    shell = root / "AppShell.xaml.cs"
    if not shell.is_file():
        return {}
    return dict(re.findall(r"RegisterRoute\s*\(\s*AppRoutes\.(\w+)\s*,\s*typeof\s*\(\s*(?:[\w.]+\.)?(\w+)\s*\)", _code(shell)))


def _page_of(file):
    name = Path(file).name.removesuffix(".cs").removesuffix(".xaml")
    return name.removesuffix("ViewModel") + "Page" if name.endswith("ViewModel") else name


def transitions(page, source_files, project, review):
    """前の画面・次の画面・条件の行。条件は確認項目。"""
    root = Path(page).parent.parent
    table, stem = routes(root), Path(page).stem

    def named(page_class):
        name = screen_name(root / "Views" / (page_class + ".xaml"), project)
        return name or review.decide(f"NAV.screen.{page_class}", "遷移先・遷移元の画面の呼び名",
                                     {"src": ref(root / "Views" / (page_class + ".xaml"), 1)})

    previous, following = [], []
    own_routes = {route for route, page_class in table.items() if page_class == stem}
    own = [Path(s) for s in source_files if s.endswith(".cs") and Path(s).name != "BaseViewModel.cs"]
    others = [f for folder in ("Views", "ViewModels") for f in sorted((root / folder).glob("*.cs")) if _page_of(f) != stem]
    for files, incoming in ((others, True), (own, False)):
        for file in files:
            lines = _code(file).splitlines()
            for number, text in enumerate(lines, 1):
                for hit in NAVIGATE.finditer(text):
                    back, route = hit.groups()
                    if incoming and route not in own_routes:
                        continue
                    evidence = {"src": ref(file, number), "code": [t.strip() for t in lines[max(0, number - 12):number]]}
                    condition = review.decide(f"NAV.{file.stem}.{number}.condition", "この画面遷移が起きる条件", evidence)
                    if incoming:
                        previous.append({"direction": "前画面", "screen": named(_page_of(file)),
                                         "condition": condition, "src": evidence["src"]})
                    elif route and route in table:
                        following.append({"direction": "次画面", "screen": named(table[route]),
                                          "condition": condition, "src": evidence["src"]})
                    elif back:
                        following.append({"direction": "戻り先", "screen": "前画面",
                                          "condition": condition, "src": evidence["src"]})
    names = "・".join(dict.fromkeys(row["screen"] for row in previous))
    for row in following:
        if row["direction"] == "戻り先" and names:
            row["screen"] = names
    return previous + following


def carried_items(page, source_files, review):
    """画面をまたいで持ち回る状態(*SessionState)のうち、この画面が使う項目。"""
    root = Path(page).parent.parent
    used = {}
    for source in source_files:
        if not source.endswith(".cs"):
            continue
        text = _code(source)
        for owner, variable in re.findall(r"\b(\w+SessionState)\s+(_\w+)\s*;", text):
            for hit in re.finditer(rf"\b{variable}\.(\w+)\b(?!\s*\()(\s*=(?!=)|\.(?:Add|AddRange|Clear)\s*\()?", text):
                state = used.setdefault((owner, hit[1]), set())
                state.add("write" if hit[2] else "read")
    rows = []
    for (owner, name), state in used.items():
        file = root / "Services" / (owner + ".cs")
        if not file.is_file():
            continue
        lines = file.read_text(encoding="utf-8-sig").splitlines()
        number = next((n for n, t in enumerate(lines, 1) if re.search(rf"\bpublic\b.*\b{name}\b\s*(?:\{{|=|;)", t)), None)
        if not number:
            continue
        label = review.decide(f"NAV.item.{owner}.{name}", "画面間で引き継ぐ項目の日本語名",
                              {"src": ref(file, number), "declaration": [t.strip() for t in lines[max(0, number - 6):number]]})
        use = "受領・更新" if len(state) == 2 else "当画面設定・引き渡し" if "write" in state else "受領・利用"
        rows.append({"name": label, "use": use, "src": ref(file, number)})
    return rows


def exit_operation(page, source_files, flow):
    """「.」キーと端末の戻るボタンで画面を離れる操作。確認の文面が読めなければ None。"""
    code_behind = next((s for s in source_files if s.endswith(".xaml.cs")), None)
    if not code_behind:
        return None
    unit = load_cs_units([code_behind])[0]
    lines = _code(code_behind).splitlines()
    called = re.compile(r"\b(\w+?(?:Command)?)(?:\s*\.\s*Execute\s*\(|\s*\()")
    starts = {}
    for number, text in enumerate(lines, 1):
        key = "「.」キー" if re.search(r"\bcase\s+PdaKey\.Point\b", text) else \
            "端末の戻るボタン" if re.search(r"\bbool\s+OnBackButtonPressed\b", text) else ""
        if not key:
            continue
        if key == "端末の戻るボタン":
            method = next((m for m in unit["methods"] if m["line"] == number), None)
            block = method_lines(unit, method) if method else []
        else:
            block = []
            for line in lines[number:]:
                if re.search(r"\b(?:break|return)\b", line):
                    break
                block.append(line)
        names = [n for line in block for n in called.findall(line)
                 if n not in ("RequestCancel", "OnBackButtonPressed", "if")]
        if names:
            starts.setdefault(key, (names[-1], number))
    keys, kind, goes_back, sources = [], "", False, []
    for key, (name, number) in starts.items():
        queue, seen = [flow.resolve(name)], set()
        found = ""
        for hit in queue:
            if not hit or (hit[0]["path"], hit[1]["line"]) in seen or len(seen) > 8:
                continue
            seen.add((hit[0]["path"], hit[1]["line"]))
            body = "\n".join(method_lines(*hit))
            kinds = re.findall(r"ExitPromptKind\.(\w+)", body)
            if kinds:
                found = kinds[0]
            goes_back |= bool(re.search(r'GoToAsync\s*\(\s*"\.\."', body))
            queue += [flow.resolve(n) for n in re.findall(r"(?<![\w.])(?:_viewModel\.)?([A-Z]\w*)\s*\(", body.split("{", 1)[-1])]
        if found:
            kind = found
            keys.append(key)
            sources += ref(code_behind, number)
    prompt = Path(page).parent.parent / "Services" / "ExitPrompt.cs"
    if not keys or not prompt.is_file():
        return None
    message = re.search(rf'\bconst\s+string\s+{kind}Message\s*=\s*"([^"]*)"', _code(prompt))
    if not message:
        return None
    cancel = any("RequestCancel" in line for line in lines)
    return {"keys": keys, "message": message[1], "goes_back": goes_back, "cancel": cancel, "src": sources}
