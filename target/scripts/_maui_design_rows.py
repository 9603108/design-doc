"""手順・トリガー・共通ロジックの行を組み立てる。

接続: compose_maui_design.py の main が呼ぶ(logic_rows・fill_checks・add_exit_rows・add_overview)。
"""
import re
from pathlib import Path

from _maui_design_facts import code_without_comments

EFFECTS = ("節として出す", "注記にする", "出さない")


def logic_rows(services, review, source_files, issuer, fronts):
    """5.4 計算式・5.5 共通ロジックの行。候補は機械で拾い、名称・式・内容は確認項目にする(未回答は「未確定」)。

    共通処理は、今の画面で効果を持つかも確認項目にする。効果の無いものは節にせず、理由を excluded に残す。
    """
    calculations, common, excluded = [], [], []
    ids = {front["name"]: front["process_id"] for front in fronts}
    for service in services:
        if service["kind"] == "check":
            continue
        calculation = service["kind"] == "calculation"
        rows = calculations if calculation else common
        key = f"{'CAL' if calculation else 'CL'}.{service['owner']}.{service['name']}"
        evidence = {"src": service["src"]}
        name = review.decide(key + ".name", "計算の名称" if calculation else "共通処理の名称", evidence)
        content = review.decide(key + ".content", "計算の式(業務の言葉)" if calculation else "共通処理の内容(業務の言葉)",
                                evidence, limit=300)
        if calculation:
            rows.append({"no": f"CA{len(rows) + 1}", "name": name, "formula": content, "src": service["src"]})
            continue
        call = re.compile(rf"\b{service['owner']}\.{service['name']}\s*\(")
        callers = dict.fromkeys(
            ids[caller] for source in source_files if source.endswith(".cs")
            for line, text in enumerate(code_without_comments(
                Path(source).read_text(encoding="utf-8-sig")).splitlines(), 1) if call.search(text)
            for caller in issuer(source, line).split("・") if caller in ids)
        # WHY: 操作のハンドラから辿れない呼出し(コンストラクタなど)は、画面を開くときの処理として最初の処理に結ぶ
        used_by = list(callers) or [front["process_id"] for front in fronts[:1]]
        effect = review.decide(key + ".effect", "この共通処理は今の画面で効果を持つか(節として出す・注記にする・出さない)",
                               evidence, choices=EFFECTS, fallback=EFFECTS[0])
        if effect != EFFECTS[0]:
            reason = review.decide(key + ".reason", "節にしない理由", {**evidence, "decision": effect}, limit=120)
            excluded.append({"name": name, "decision": effect, "reason": reason, "src": service["src"]})
            if effect == EFFECTS[1]:
                for front in fronts:
                    if front["process_id"] in used_by:
                        front.setdefault("notes", []).append({"kind": "補足", "text": f"併せて実行: 「{name}」"})
            continue
        # WHY: description は一覧の概要で 30 字以内の決まり。名称と同文にせず、処理の目的を尋ねる
        summary = review.decide(key + ".summary", "この共通処理の目的(30字以内。名称と同じ文にしない)", evidence, limit=30)
        rows.append({"no": f"CL{len(rows) + 1}", "name": name, "description": summary, "expression": content,
                     "used_by_processes_ids": used_by,
                     "runs_on": "端末アプリ", "processing_steps": [{"no": 1, "kind": "process", "description": content}],
                     "src": service["src"]})
    return calculations, common, excluded


def fill_checks(fronts, details, validations):
    """入力検査の手順の文を、5.3 の行(対象の項目と条件)から作り、操作ごとの手順の一覧を確定する。"""
    rows = {(row["src"][0]["file"], row["src"][0]["line_start"]): row for row in validations if row["kind"] == "入力検査"}
    for front, detail in zip(fronts, details):
        for step in front["steps"]:
            check = step.pop("_check", None)
            if not check:
                continue
            prefix, message = check
            row = rows.get((step["src"][0]["file"], step["src"][0]["line_start"]), {})
            shown = "「" + message.replace("\n", "") + "」表示・中止"
            if "未確定" in (row.get("field", "未確定"), row.get("rule", "未確定")):
                step["description"] = f"{prefix}入力検査(誤り時: {shown})"
            else:
                step["description"] = f"{prefix}{row['field']}: {row['rule']} → {shown}"
        detail["details"] = [step["description"] for step in front["steps"]]


def add_exit_rows(operation, screen_name, layout, events, details, fronts, groups):
    """「.」キーと端末の戻るボタンで画面を離れる操作を、4 のトリガーと 5.1 の処理に足す。"""
    front_id = f"FR{len(fronts) + 1}"
    area = next((i["area_ref"] for i in layout["items"] if i.get("element") == "AppActionBar"), layout["areas"][0]["area_no"])
    area_name = next(a["area_name"] for a in layout["areas"] if a["area_no"] == area)
    overview = "確認後、前画面復帰"
    group = next((g for g in groups if g["kind"] == "screen_operation"), None)
    if not group:
        group = {"kind": "screen_operation", "category": "画面操作", "triggers": []}
        groups.append(group)
    called = []
    for number, key in enumerate(operation["keys"], 1):
        code, index = f"EX{number}", len(events) + 1
        action = "「.」キー押下" if key == "「.」キー" else "端末戻るボタン押下"
        trigger = f"{screen_name}: {action}"
        events.append({"event_code": code, "trigger": trigger, "action": action, "content": overview,
                       "classification": "クライアント", "location": [screen_name, area_name], "src": operation["src"]})
        group["triggers"].append({"trigger_no": f"TR{index}", "no": f"TR{index}", "event_ref": f"EV{index}",
                                  "area_ref": area, "location": [screen_name, area_name], "action": action,
                                  "trigger": trigger, "description": trigger, "front_refs": [front_id]})
        called.append({"group_kind": "screen_operation", "group_category": "画面操作", "trigger_no": f"TR{index}"})
    texts = [("process", f"「{operation['message']}」確認(はい・いいえ。初期選択: いいえ)"),
             ("branch", "「はい」: 前画面復帰" if operation["goes_back"] else "「はい」: 画面終了"),
             ("branch", "「いいえ」: 画面残留・入力保持")]
    if operation["cancel"]:
        texts.insert(0, ("branch", "通信待ち画面表示中: 確認なし通信中止"))
    steps = [{"step_no": f"ST{n}", "kind": kind, "description": text, "src": operation["src"]}
             for n, (kind, text) in enumerate(texts, 1)]
    # 2.1 の図に画面を離れる先を描く印(compose_maui_design.diagram_specs が取り出して消す)
    next(s for s in steps if s["description"].startswith("「はい」"))["_leave"] = (
        "「はい」:\n前画面復帰" if operation["goes_back"] else "「はい」:\n画面終了")
    fronts.append({"process_id": front_id, "name": "画面離脱操作", "overview": overview, "area": area_name,
                   "called_by_triggers": called, "steps": steps, "src": operation["src"]})
    for number in range(1, len(operation["keys"]) + 1):
        details.append({"event_code": f"EX{number}", "details": [text for _, text in texts], "src": operation["src"]})


def add_overview(review, page, screen_name, events, fronts):
    """冒頭の「画面の概要」4項目。どれも解釈が要るので確認項目にする。"""
    # WHY: 他の確認項目の回答(操作名・概要)を根拠に入れると、回答するたびに確認項目の id が変わる
    evidence = {"src": [{"file": str(page), "line_start": 1, "line_end": 1}], "operations": len(fronts)}
    return {key: review.decide(f"OV.{key}", f"画面の概要の{label}", evidence, limit=120)
            for key, label in (("purpose", "目的"), ("users", "使う人"), ("scene", "使う場面"), ("premise", "前提"))}
