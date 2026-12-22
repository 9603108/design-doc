"""操作のハンドラから画面内の呼び先をたどり、処理の手順の材料を順に返す。

接続: compose_maui_design.py の process_rows が呼ぶ。機械で文にできるもの(確認・通知・遷移・入力検査)は文にし、
それ以外は解釈の要る fact として返す(呼出元が確認項目にする)。
"""
import json
import re
from pathlib import Path

from extract_maui_draft import find_methods, load_cs_units, method_candidates
from _maui_design_facts import CSHARP_STRING, code_without_comments, ref
from _maui_logic_facts import _code_only, _end

MAX_DEPTH = 3
# WHY: 待ち画面の開閉・処理中の旗・購読・キー帯の調整は、利用者から見える手順ではないので出さない
NOISE = re.compile(r"FtpProcessing\.(?:Begin|End)\b|^(?:this\.)?IsBusy\s*=|CancellationToken|\bvar cancellation\b|^base\."
                   r"|^[\w.]+\s*[+-]=\s*[\w.]+\s*;$|_scanner\.|Keypad|Keyboard|IsApplyingScan")
CONFIRM = re.compile(rf"(?:var\s+(\w+)\s*=\s*)?await\s+[\w.]+\.ShowConfirmAsync\s*\(\s*(?:{CSHARP_STRING}|[\w.]+)\s*,\s*({CSHARP_STRING}|[\w.]+)")
ALERT = re.compile(rf"\b(?:ShowAlertAsync|ShowErrorAsync|ShowWarningAsync|DisplayAlert)\s*\(\s*(?:{CSHARP_STRING}|[\w.]+)\s*,\s*({CSHARP_STRING}|[\w.]+)\s*[,)]")
UPLOAD = re.compile(r"\bUpload(?:Only|ThenDownload)Async\s*\(")
GOTO = re.compile(r'GoToAsync\s*\(\s*(?:"(\.\.)"|AppRoutes\.(\w+))')
FORWARD = re.compile(r"\b(\w+)Command\s*\.\s*Execute(?:Async)?\s*\(")
CALL = re.compile(r"(?<![\w.])(?:this\.)?([A-Z]\w*)\s*\(")


def constant_text(raw, source_file, project):
    """文字列そのもの、または `X.Messages.Y` の定数の値。読めなければ None。"""
    if raw.startswith('"'):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    owner, *_, field = raw.split(".") if "." in raw else ("", raw)
    if owner in ("", "Messages"):
        owner = Path(source_file).stem
    files = [f for f in Path(project).rglob(owner + ".cs")
             if not {"obj", "bin", "Tests", ".git"}.intersection(f.relative_to(project).parts)]
    if len(files) != 1:
        return None
    hit = re.search(rf"\bconst\s+string\s+{re.escape(field)}\s*=\s*({CSHARP_STRING})\s*;",
                    files[0].read_text(encoding="utf-8-sig"))
    return json.loads(hit[1]) if hit else None


def one_line(text):
    return text.replace("\n", "")


def method_lines(unit, method):
    return code_without_comments("\n".join(unit["lines"][method["line"] - 1:_end(unit, method)])).splitlines()


def block_end(lines, index):
    """lines[index] の文に続く { } の塊が閉じる行の添字。塊が無ければ文末の行。"""
    depth, opened = 0, False
    for at in range(index, len(lines)):
        for char in _code_only(lines[at]):
            if char == "{":
                depth, opened = depth + 1, True
            elif char == "}":
                depth -= 1
        if opened and depth <= 0:
            return at
        if not opened and lines[at].rstrip().endswith(";"):
            return at
    return len(lines) - 1


class Flow:
    def __init__(self, source_files, page, sites, screen_of_route, describe_catch):
        self.units = load_cs_units([s for s in source_files if s.endswith(".cs")])
        self.project = Path(page).parent.parent
        self.sites = sites
        self.screen_of_route = screen_of_route
        self.describe_catch = describe_catch

    def resolve(self, name):
        for candidate in method_candidates(name):
            hits = find_methods(self.units, candidate)
            if hits:
                return hits[0] if len(hits) == 1 else next((h for h in hits if "ViewModel" in h[0]["file"]), None)
        return None

    def checks(self, unit, method):
        first, last = method["line"], _end(unit, method)
        return [s for s in self.sites if s["file"] == unit["path"] and first <= s["line"] <= last and s.get("message")]

    def walk(self, hit, depth=0, seen=None):
        unit, method = hit
        seen = set() if seen is None else seen
        seen.add((unit["path"], method["line"]))
        lines = method_lines(unit, method)
        start = next((i for i, text in enumerate(lines) if "{" in text or "=>" in text), 0)
        if "=>" in lines[start] and "{" not in lines[start]:
            lines = lines[:start] + [lines[start].split("=>", 1)[1]] + lines[start + 1:]
        else:
            start += 1
        items, skip_until, confirmed = [], -1, None
        for index in range(start, len(lines)):
            statement = lines[index].strip()
            if index <= skip_until or statement in ("", "{", "}", "try"):
                continue
            if statement.startswith("finally"):
                skip_until = block_end(lines, index)
                continue
            if statement.startswith("catch"):
                skip_until = block_end(lines, index)
                described = self.describe_catch(unit["path"], method["line"] + index, lines[index:skip_until + 1])
                items.append({"type": "catch", "kind": "branch", "text": described,
                              "src": ref(unit["path"], method["line"] + index, method["line"] + skip_until)})
                continue
            if NOISE.search(statement):
                continue
            src = ref(unit["path"], method["line"] + index)
            if confirmed and re.match(rf"if\s*\(\s*!{confirmed}\b", statement):
                skip_until = block_end(lines, index)
                continue
            confirm = CONFIRM.search(statement)
            if confirm and (message := constant_text(confirm[2], unit["path"], self.project)):
                confirmed = confirm[1]
                items.append({"type": "confirm", "kind": "process", "src": src,
                              "text": f"「{one_line(message)}」を確認し、「いいえ」なら何もせず終了する"})
                continue
            if UPLOAD.search(statement):
                items.append({"type": "upload", "src": src})
                continue
            goto = GOTO.search(statement)
            if goto:
                text = "前の画面へ戻る" if goto[1] else f"{self.screen_of_route(goto[2])}へ進む"
                items.append({"type": "goto", "kind": "process", "text": text, "src": src})
                continue
            alert = ALERT.search(statement)
            if alert and (message := constant_text(alert[1], unit["path"], self.project)):
                items.append({"type": "alert", "kind": "process", "text": f"「{one_line(message)}」を表示する", "src": src})
                continue
            forward = FORWARD.search(statement)
            called = forward or CALL.search(statement)
            target = called and self.resolve(called[1] + ("Command" if forward else ""))
            if target and (target[0]["path"], target[1]["line"]) != (unit["path"], method["line"]):
                checks = self.checks(*target)
                # WHY: 表示など別の仕事が主のメソッドにも止める検査がある。呼び方が検査のとき(条件の中か名前)だけ検査の手順に置き換える
                if checks and (statement.startswith("if") or re.search(r"Save|Validat|Check", called[1])):
                    items += [{"type": "check", "kind": "branch", "site": site, "src": ref(site["file"], site["line"])}
                              for site in checks]
                    if re.match(r"if\s*\(", statement):
                        skip_until = block_end(lines, index)
                    continue
                body = "\n".join(method_lines(*target))
                if (forward or "GoToAsync(" in body) and depth < MAX_DEPTH and (target[0]["path"], target[1]["line"]) not in seen:
                    items += self.walk(target, depth + 1, seen)
                    continue
            kind = next((kind for pattern, kind in (
                (r"(?:\}?\s*else\b|if\s*\(|switch\s*\(|case\s+)", "branch"),
                (r"(?:return|throw)\b", "exit"),
                (r"(?:var\s+\w+\s*=\s*)?await\b", "wait"),
                (r"(?:this\.)?\w+(?:\.\w+)*(?:\[[^\]]*\])?\s*=(?!=)", "assignment"),
                (r"(?:var\s+\w+\s*=\s*)?[A-Z]\w*\.\w+\s*\(|_\w+\.\w+\s*\(|[A-Z]\w*\s*\(", "process"),
            ) if re.match(pattern, statement)), None)
            if not kind:
                continue
            last = items[-1] if items else None
            # WHY: 呼び先の中の続けざまの代入は、1件ずつ尋ねず1つの手順にまとめる
            if depth and kind == "assignment" and last and last.get("merge") == (unit["path"], method["line"]):
                last["fact"]["statement"] += " " + statement
                last["src"] += src
                continue
            item = {"type": "fact", "kind": kind, "src": src,
                    "fact": {"kind": kind, "statement": statement, "src": src}}
            if depth and kind == "assignment":
                item["merge"] = (unit["path"], method["line"])
                item["fact"]["src"] = item["src"] = list(src)
            items.append(item)
        return items


def phases(items):
    """送信・照会のある流れの手順に、検査・確認・準備・送信・成功時・失敗時の区分を付ける。"""
    if not any(i["type"] == "upload" for i in items):
        return
    confirm = next((n for n, i in enumerate(items) if i["type"] == "confirm"), None)
    upload = next(n for n, i in enumerate(items) if i["type"] == "upload")
    middle = "準備"
    if confirm is not None and any("Allocat" in i.get("fact", {}).get("statement", "") for i in items[confirm:upload]):
        middle = "振り分け"
    for n, item in enumerate(items):
        if item["type"] == "catch":
            item["phase"] = "失敗時"
        elif n == upload:
            item["phase"] = "送信"
        elif n > upload:
            item["phase"] = "成功時"
        elif confirm is not None and n == confirm:
            item["phase"] = "確認"
        elif confirm is not None and n > confirm:
            item["phase"] = middle
        else:
            item["phase"] = "検査"
