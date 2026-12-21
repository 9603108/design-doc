#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_react_facts_effects.py — 取得に失敗したとき、どの state が変わり何が残るかの事実(案 C2)。

【目的】
.then / .catch / .finally と try / catch / finally から、失敗時に書く state と書かない state を機械で出す。
WHY: 「失敗時は一覧を更新しない」を、推測でなく TSX の書き込みから作るため。

【接続】
呼出元: _react_facts.py が再輸出する(extract_react_draft.main が _react_facts.extract / object_fields を呼ぶ)。
依存先: _react_facts_core.py(括弧・カンマの道具)、_srctext.py(ソースの読込)。
"""
import re
from pathlib import Path
from _srctext import read_src_text  # 案件のソースを UTF-8 → cp932 の順で読む(_srctext.py)。WHY: 旧ソースの非 UTF-8 でも落とさない
from _react_facts_core import _CALL, _end, _uniq, _split_top, _top_colon

# useState の状態名と setter 名の対。setter → state の写像を作る(呼出元: _setter_map)
_STATE = re.compile(r"\bconst\s*\[\s*([A-Za-z_$][\w$]*)\s*,\s*([A-Za-z_$][\w$]*)\s*\]\s*=\s*useState\b")
_CHAIN = re.compile(r"\.(then|catch|finally)\s*\(")
_CATCH_BLOCK = re.compile(r"\s*catch\s*(?:\([^)]*\))?\s*\{")
_FINALLY_BLOCK = re.compile(r"\s*finally\s*\{")
# 引数の先頭の (x) => / x => の x(on_success_from の「d.」を外すため)
_LAMBDA_PARAM = re.compile(r"\s*\(?\s*([A-Za-z_$][\w$]*)\s*\)?\s*=>\s*")
# const d = await ...(try 形で、受け取った応答の変数名)
_AWAIT_VAR = re.compile(r"\bconst\s+([A-Za-z_$][\w$]*)\s*=\s*await\b")
_MEMBER = re.compile(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*")
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def _member_of(expr, par):
    """set の引数 expr が「par.<メンバー連鎖>」なら <メンバー連鎖> を返す。par 無し・par だけ・式の場合は None。

    意味合い: 応答の何を state に入れたか(shops ← rows)の事実。単純なメンバーでなければ推測で埋めない。
    """
    if not par or not expr.startswith(par + "."):
        return None
    rest = expr[len(par) + 1:]
    return rest if _MEMBER.fullmatch(rest) else None


def _setter_map(sources):
    """画面の TSX/JSX から setter 名 → state 名の写像を作る。呼出元: extract()。"""
    m = {}
    for p in sources:
        if Path(p).suffix in (".tsx", ".jsx"):
            for s in _STATE.finditer(read_src_text(p)):
                m[s.group(2)] = s.group(1)
    return m


def _set_calls(seg, setters):
    """seg の中の setX(式) を [(state, 式の文字列), ...] の出現順で返す。"""
    out = []
    for m in _CALL.finditer(seg):
        if m.group(1) in setters:
            e = _end(seg, m.end() - 1)
            out.append((setters[m.group(1)], seg[m.end():e].strip()))
    return out


def object_fields(sources):
    """setX({ k, k2: v }) の引数の欄ごとに、入った識別子の写像 {"state.欄": "識別子"} を返す。呼出元: extract_react_draft._state_names()。

    意味合い: `applied.from` のような state の中の欄が、どの state(画面項目)の値で入ったかの事実。
    WHY: 表示の確定(setApplied({ from, to }))で入った値を辿れば、ファイル名の式の欄を画面項目名に言い換えられる。
         同じ欄へ別の識別子が入るときは写さない(決まらないものを推測で埋めない)。...の展開は欄の事実ではないので飛ばす。
    """
    setters = _setter_map(sources)
    seen = {}
    for p in sources:
        if Path(p).suffix not in (".tsx", ".jsx"):
            continue
        for st, arg in _set_calls(read_src_text(p), setters):
            if not (arg.startswith("{") and arg.endswith("}")):
                continue
            for part in _split_top(arg[1:-1]):
                i = _top_colon(part)
                key, val = (part[:i], part[i + 1:]) if i >= 0 else (part, part)
                key, val = key.strip(), val.strip()
                if _IDENT.fullmatch(key) and _IDENT.fullmatch(val):
                    seen.setdefault(f"{st}.{key}", set()).add(val)
    return {k: next(iter(v)) for k, v in seen.items() if len(v) == 1}


def _promise_chain(b, setters):
    """本体 b の最初の .then/.catch/.finally の並びを読む。.catch が無ければ None。

    意味合い: 失敗時に書く state(on_failure)と、成功時に書く state(on_success)の差が「前の値が残る」事実になる。
    """
    m = _CHAIN.search(b)
    if not m:
        return None
    head = b[:m.start()]
    names = [n for n in _CALL.findall(head) if n not in setters]
    stop = b.find(";", m.start())
    stop = len(b) if stop < 0 else stop
    seg = b[m.start():stop]
    parts = {"then": [], "catch": [], "finally": []}
    for pm in _CHAIN.finditer(seg):
        e = _end(seg, pm.end() - 1)
        parts[pm.group(1)].append(seg[pm.end():e])
    if not parts["catch"]:
        return None
    succ = _uniq([st for a in parts["then"] for st, _ in _set_calls(a, setters)])
    succ_from = {}
    for a in parts["then"]:
        lp = _LAMBDA_PARAM.match(a)
        par = lp.group(1) if lp else ""
        for st, v in _set_calls(a, setters):
            succ_from.setdefault(st, _member_of(v, par))
    fails = [sc for a in parts["catch"] for sc in _set_calls(a, setters)]
    fail = _uniq([st for st, _ in fails])
    return {
        "call": names[-1] if names else "",
        "before_call": [f"{st}={v}" for st, v in _set_calls(head, setters)],
        "on_success": succ,
        "on_failure": fail,
        "in_finally": [f"{st}={v}" for a in parts["finally"] for st, v in _set_calls(a, setters)],
        "untouched_on_failure": [s for s in succ if s not in fail],
        "failure_text": fails[0][1] if fails else "",
        "failure_state": fails[0][0] if fails else "",
        "on_success_from": succ_from,
        "start": m.start(),
        "end": stop,
    }


def _try_chain(b, setters):
    """本体 b の try / catch / finally を読む。try が無い、または catch が無ければ None。"""
    tm = re.search(r"\btry\s*\{", b)
    if not tm:
        return None
    tb = tm.end() - 1
    te = _end(b, tb)
    cm = _CATCH_BLOCK.match(b, te + 1)
    if not cm:
        return None
    cb = cm.end() - 1
    ce = _end(b, cb)
    fm = _FINALLY_BLOCK.match(b, ce + 1)
    fin_body = b[fm.end():_end(b, fm.end() - 1)] if fm else ""
    end = _end(b, fm.end() - 1) + 1 if fm else ce + 1
    awaits = re.findall(r"await\s+([A-Za-z_$][\w$]*)\s*\(", b[tb:te])
    fails = _set_calls(b[cb:ce], setters)
    fail = _uniq([st for st, _ in fails])
    succ = _uniq([st for st, _ in _set_calls(b[tb:te], setters)])
    av = _AWAIT_VAR.search(b[tb:te])
    par = av.group(1) if av else ""
    succ_from = {}
    for st, v in _set_calls(b[tb:te], setters):
        succ_from.setdefault(st, _member_of(v, par))
    return {
        "call": awaits[-1] if awaits else "",
        "before_call": [f"{st}={v}" for st, v in _set_calls(b[:tm.start()], setters)],
        "on_success": succ,
        "on_failure": fail,
        "in_finally": [f"{st}={v}" for st, v in _set_calls(fin_body, setters)],
        "untouched_on_failure": [s for s in succ if s not in fail],
        "failure_text": fails[0][1] if fails else "",
        "failure_state": fails[0][0] if fails else "",
        "on_success_from": succ_from,
        "start": tm.start(),
        "end": end,
    }


def _failure_of(b, setters):
    """本体 b から失敗経路を1つ読む。promise の chain を先に見て、無ければ try/catch を見る。"""
    return _promise_chain(b, setters) or _try_chain(b, setters)


def extract(links, sources):
    """links(analyze_sources の戻り)と画面の TSX から {"failure_effects": [...]} を返す。

    呼出元: extract_react_draft.main()。意味合い: API を呼ぶイベントごとに、失敗時の state の動きを出す。
    event_code は extract_react_draft.build_draft と同じ振り方(attr=mount が EV00、以降 EV01…)。
    src は本体の文字列の出現位置から行を出す(本体がファイルに無い・一意に決まらない場合は付けない)。
    """
    setters = _setter_map(sources)
    out = []
    n = 0
    for link in links:
        if link["attr"] == "mount":
            code = "EV00"
        else:
            n += 1
            code = f"EV{n:02d}"
        if not link.get("file") or not link.get("texts"):
            continue
        # 目的: API 呼出の有無で絞らない。失敗経路(.catch・try/catch)は本体に在る時点で取得の経路なので、そのまま読む
        ftext = read_src_text(link["file"])
        seen = set()
        for b in link["texts"]:
            f = _failure_of(b, setters)
            if not f:
                continue
            pos = ftext.find(b)
            src = []
            if pos >= 0:
                s, e = pos + f["start"], pos + f["end"]
                src = [{"file": link["file"], "line_start": ftext.count("\n", 0, s) + 1,
                        "line_end": ftext.count("\n", 0, max(s, e - 1)) + 1}]
            key = (code, f["call"], tuple(f["on_failure"]), tuple(f["before_call"]), tuple(f["in_finally"]))
            if key in seen:
                continue
            seen.add(key)
            entry = {"event": code}
            for k in ("call", "before_call", "on_success", "on_failure", "in_finally",
                      "untouched_on_failure", "failure_text", "failure_state", "on_success_from"):
                entry[k] = f[k]
            entry["src"] = src
            out.append(entry)
    return {"failure_effects": out}
