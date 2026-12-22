"""異常時の動き(通信失敗・時間切れ・該当なし・保存失敗)の行と、catch の手順の文を作る。

接続: _maui_flow_facts.Flow が catch を見つけるたびに describe を呼び、compose_maui_design.py が rows を 8章に渡す。
"""
import re
from pathlib import Path

from extract_maui_draft import find_methods
from _maui_design_facts import code_without_comments, ref
from _maui_flow_facts import ALERT, constant_text, method_lines, one_line
from _maui_mutation_facts import mutations

# 入力や画面の状態を変える文。これが無ければ、失敗の後も入力は残り、同じ操作をやり直せる
CLEARS = re.compile(r'=\s*(?:string\.Empty|"")\s*;|\bReset\w*\s*\(|\.Clear\s*\(\)|GoToAsync\s*\(')


class Errors:
    def __init__(self, project_root, review):
        self.root = Path(project_root)
        self.review = review
        self.flow = None
        self.table = []
        self.consumed = []

    def _read(self, name):
        file = self.root / "Services" / name
        return code_without_comments(file.read_text(encoding="utf-8-sig")) if file.is_file() else ""

    def _messages(self):
        return {name: one_line(value.replace("\\n", "")) for name, value in
                re.findall(r'const\s+string\s+(\w+)\s*=\s*"([^"]*)"', self._read("PdaFtpMessages.cs"))}

    def _after(self, path, line, block):
        """失敗の後に入力が残るか・やり直せるか。"""
        changed = mutations(self.root, self.flow.units, path, line)
        if changed:
            # WHY: 送信前にデータを書き換える流れは、画面がそのままでも再送信の中身が変わり得る
            evidence = {"code": " ".join(text for _, text in changed)[:600],
                        "src": [s for number, _ in changed for s in ref(path, number)]}
            if evidence not in self.consumed:
                self.consumed.append(evidence)
            key = f"EX.consumed.{changed[-1][0]}"
            return (self.review.decide(key + ".input", "失敗の後に入力した値がどうなるか(送信前に書き換える処理がある)", evidence),
                    self.review.decide(key + ".retry", "失敗の後に同じ操作をしたとき何が行われるか", evidence))
        body = "\n".join(block)
        for name in re.findall(r"(?<![\w.])([A-Z]\w*)\s*\(", body):
            hits = find_methods(self.flow.units, name)
            if len(hits) == 1:
                body += "\n" + "\n".join(method_lines(*hits[0]))
        if not CLEARS.search(body):
            return "残る", "できる"
        if re.search(r'GoToAsync\s*\(\s*"\.\."', body):
            return "残らない(前の画面へ戻る)", "前の画面からやり直せる"
        evidence = {"code": " ".join(t.strip() for t in body.splitlines() if t.strip())[:600]}
        return (self.review.decide("EX.input." + str(len(body)), "失敗の後に入力した値がどうなるか", {**evidence, "src": ref(path, line)}),
                self.review.decide("EX.retry." + str(len(body)), "失敗の後に同じ操作をやり直せるか", {**evidence, "src": ref(path, line)}))

    def _add(self, situation, messages, after, src):
        text = " / ".join(f"「{m}」" for m in messages) or "表示しない"
        for row in self.table:
            if (row["situation"], row["message"], row["input_kept"], row["retry"]) == (situation, text, *after):
                row["src"] += [s for s in src if s not in row["src"]]
                return
        self.table.append({"situation": situation, "message": text, "input_kept": after[0], "retry": after[1], "src": list(src)})

    def describe(self, path, line, block, downloads):
        """catch の塊1つ分。戻りは手順の文。"""
        src = ref(path, line)
        after = self._after(path, line, block)
        head = block[0]
        messages = [m for text in block for hit in ALERT.finditer(text)
                    if (m := constant_text(hit[1], path, self.root))]
        if "PdaFtp" in head:
            known = self._messages()
            login = [known.get("LoginFailed"), known.get("UploadFailed")]
            self._add("サーバーに接続・ログインできない", [m for m in login if m], after, src)
            self._add("要求や結果の送信に失敗", [known["UploadFailed"]] if "UploadFailed" in known else [], after, src)
            self._add("送信の時間切れ", [known["UploadTimedOut"]] if "UploadTimedOut" in known else [], after, src)
            if downloads:
                self._add("受信の時間切れ", [known["DownloadTimedOut"]] if "DownloadTimedOut" in known else [], after, src)
                received = re.search(r'DownloadAsync\b[\s\S]*?\$"([^"{]+?)[::]?\s*\{', self._read("FluentFtpTransport.cs"))
                if received:
                    self._add("受信の途中で失敗", [received[1] + "(ファイルの場所が続く)"], after, src)
            return "通信に失敗した場合は、失敗の内容に応じた文面を表示する(異常時の動きを参照)"
        if "OperationCanceled" in head:
            self._add("通信中に「.」キーで中止", messages, after, src)
            return "通信を中止した場合は、" + (f"「{one_line(messages[0])}」を表示する" if messages else "文面を出さずに操作前の状態へ戻す")
        situation = "端末内のファイルの保存に失敗" if re.search(r"IOException|UnauthorizedAccess", head) else "その他の失敗"
        self._add(situation, [one_line(m) for m in messages], after, src)
        return f"{situation}した場合は、" + (f"「{one_line(messages[0])}」を表示する" if messages else "文面を出さずに終える")

    def notes(self, items):
        """送信前の書き換えがある流れの、失敗時の注意の手順。"""
        lines = {s["line_start"] for item in items if item["type"] == "catch" for s in item["src"]}
        if not lines or not any(item["type"] == "upload" for item in items):
            return []
        files = {s["file"] for item in items if item["type"] == "catch" for s in item["src"]}
        return [{"kind": "process", "src": evidence["src"], "description": "【失敗時】" + self.review.decide(
            f"EX.consumed.{evidence['src'][-1]['line_start']}.note", "失敗後に送り直すときの注意", evidence)}
            for evidence in self.consumed if evidence["src"][-1]["file"] in files]

    def no_data(self, path, items):
        """手順のうち「該当なし」の表示を表に足す。"""
        for index, item in enumerate(items):
            if item["type"] != "alert" or not re.search(r"存在しません|該当|ありません", item["text"]):
                continue
            tail = items[index + 1:index + 3]
            back = any(t["type"] == "goto" and "戻る" in t["text"] for t in tail)
            if back:
                after = ("残らない(前の画面へ戻る)", "前の画面からやり直せる")
            else:
                evidence = {"src": item["src"], "after": [t.get("fact", {}).get("statement", t.get("text", "")) for t in tail]}
                key = f"EX.nodata.{item['src'][0]['line_start']}"
                after = (self.review.decide(key + ".input", "該当なしの後に入力した値がどうなるか", evidence),
                         self.review.decide(key + ".retry", "該当なしの後に同じ操作をやり直せるか", evidence))
            self._add("該当するデータが無い", [item["text"].removeprefix("「").removesuffix("」を表示する")], after, item["src"])
