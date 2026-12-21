#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_react_facts_fetch.py — 初期表示の取得が並行か順か、どの API を呼ぶかの事実。

【目的】
useEffect ごとの API 呼出を読み、fetch_plan(並行 / 順 / 1件)と initial_fetches を機械で出す。
WHY: 「並行に取る」「待ってから次を取る」は TSX の書き方から決まる事実で、モデルに書かせると取り違えるため。

【接続】
呼出元: _react_facts.py が再輸出する(extract_react_draft.main が _react_facts.fetch_plan / initial_fetches を呼ぶ)。
add_fetch_order_step は docstring の記述では migrate_v17_to_v18.build_front_processes が呼ぶ(呼出の実測は未確認)。
依存先: _react_facts_core.py(括弧・カンマの道具)、_srctext.py(ソースの読込)。
"""
import re
from pathlib import Path
from _srctext import read_src_text  # 案件のソースを UTF-8 → cp932 の順で読む(_srctext.py)。WHY: 旧ソースの非 UTF-8 でも落とさない
from _react_facts_core import _CALL, _end, _uniq

_EFFECT = re.compile(r"\buseEffect\s*\(")
_EFFECT_ARGS = re.compile(r"([\s\S]*?)\s*,\s*\[([^\]]*)\]\s*,?\s*$")
_IDENT_ONLY = re.compile(r"[A-Za-z_$][\w$]*")


def _line_span(p, text, body):
    """本体の文字列の出現位置を {file, line_start, line_end} にする。見つからなければ None。"""
    s = text.find(body)
    if s < 0 or not body:
        return None
    return {"file": str(p), "line_start": text.count("\n", 0, s) + 1,
            "line_end": text.count("\n", 0, s + len(body) - 1) + 1}


def _effect_groups(p, text, api_names):
    """TSX の useEffect ごとに、本体(引数が関数名ならその定義)が呼ぶ API 関数名を [{calls, body, src}] で返す。

    意味合い: 別々の useEffect は React が待たずに起動する(並行)。1つの本体の中の並びは mode の判定に使う。
    api_names に無い呼出は数えない(推測で足さない)。
    """
    out = []
    for m in _EFFECT.finditer(text):
        po = m.end() - 1
        am = _EFFECT_ARGS.match(text[po + 1:_end(text, po)])
        if not am:
            continue
        arg = am.group(1).strip()
        body = arg
        if _IDENT_ONLY.fullmatch(arg):
            dm = re.search(r"\b(?:const|function)\s+" + re.escape(arg) + r"\b[^{]*\{", text)
            if not dm:
                continue
            bo = dm.end() - 1
            body = text[bo:_end(text, bo) + 1]
        calls = _uniq([n for n in _CALL.findall(body) if n in api_names])
        if calls:
            out.append({"calls": calls, "body": body, "deps": am.group(2).strip(), "src": _line_span(p, text, body)})
    return out


def fetch_plan(sources, api_names):
    """初期表示(EV00)の取得が並行か順かを返す。取得が無ければ None。

    呼出元: extract_react_draft.main()(events[0].fetch_plan に入れる)。
    mode: parallel(別々の useEffect / Promise.all / 待たずに続けて呼ぶ)、serial(await や .then で待ってから次を呼ぶ)、single(1件)。
    groups: 呼出の並び(parallel は同じ群が同時、serial は1件ずつ)。
    """
    groups = []
    for p in sources:
        if Path(p).suffix in (".tsx", ".jsx"):
            groups += _effect_groups(p, read_src_text(p), set(api_names))
    if not groups:
        return None
    srcs = [g["src"] for g in groups if g["src"]]
    if len(groups) >= 2:
        return {"mode": "parallel", "groups": [g["calls"] for g in groups],
                "basis": "別々の useEffect で起動し、先の完了を待たない", "src": srcs}
    g = groups[0]
    calls, body = g["calls"], g["body"]
    if len(calls) < 2:
        return {"mode": "single", "groups": [calls], "basis": "取得は1件", "src": srcs}
    if "Promise.all" in body:
        return {"mode": "parallel", "groups": [calls], "basis": "Promise.all で並行に待つ", "src": srcs}
    if re.search(r"\bawait\b|\.then\s*\(", body):
        return {"mode": "serial", "groups": [[c] for c in calls],
                "basis": "同じ本体で応答を待ってから次を呼ぶ", "src": srcs}
    return {"mode": "parallel", "groups": [calls], "basis": "同じ本体で待たずに続けて呼ぶ", "src": srcs}


def add_fetch_order_step(steps, plan):
    """初期処理の steps に、取得の順(fetch_plan.mode)の書き方が無ければ、スクリプトが1行足す。足したら True。

    WHY: 初期表示の取得が並行か順かは TSX から機械で決まる事実(fetch_plan)なので、モデルに書かせず
    スクリプトが入れる(verify_vs_source の [取得順] が見る語と同じ: parallel=「並行」、serial=「待って」)。
    呼出元: migrate_v17_to_v18.build_front_processes(initial_processes[].steps を再採番する前に呼ぶ)。
    足す位置は最初の backend_call の直前。backend_call が2件未満・mode が single/None・既に語がある steps は触らない。
    文は、各 backend_call の description の末尾「…を取得する」を落とした名前から作る(API 名・「リクエスト」は入れない)。
    """
    mode = (plan or {}).get("mode")
    if mode not in ("parallel", "serial"):
        return False
    idx = [i for i, s in enumerate(steps) if s.get("kind") == "backend_call" or s.get("backend_call")]
    if len(idx) < 2:
        return False
    text = " ".join(str(s.get("description")) for s in steps)
    if (mode == "parallel" and re.search(r"並行|同時", text)) or (mode == "serial" and "待って" in text):
        return False
    names = [re.sub(r"(を取得|を呼び出)(する|します)?$", "", str(steps[i].get("description") or "").strip()) for i in idx]
    if not all(names):
        return False
    if mode == "parallel":
        desc = "、".join(names[:-1]) + "と" + names[-1] + "の取得は並行して進める(先の応答を待たない)"
    else:
        desc = names[0] + "の応答を待って" + "、その応答を待って".join(n + "を取得する" for n in names[1:])
    # WHY: 取得の順は画面の状態を変えない(データ読込)。state_update にすると状態更新の手順に見える(docx の種別は「データ読込」)。
    steps.insert(idx[0], {"kind": "data_load", "description": desc})
    return True


def initial_fetches(sources, api_names):
    """初期表示で起動する useEffect ごとの API 呼出を {"initial_fetches": [...]} で返す。

    呼出元: extract_react_draft.main()。意味合い: 「初期表示で何の API を呼ぶか」を一覧にして、EV00 の発火(mount)と
    backend_call の漏れを verify 側が突き合わせる土台にする。effect は出現順の番号、deps は useEffect の依存配列の原文。
    api_names に無い呼出は出さない(fetch_plan と同じ。推測で足さない)。
    """
    out = []
    for p in sources:
        if Path(p).suffix in (".tsx", ".jsx"):
            for gi, g in enumerate(_effect_groups(p, read_src_text(p), set(api_names)), 1):
                out += [{"call": c, "effect": gi, "deps": g["deps"], "src": g["src"]} for c in g["calls"]]
    return {"initial_fetches": out}
