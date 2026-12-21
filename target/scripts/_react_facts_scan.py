#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_react_facts_scan.py — _react_facts 系が共有する、TSX の走査の道具(式・開きタグ・三項・本体の範囲)。

【目的】
式の終わり・開きタグの終わり・深さ0の三項の `?`・開いたままの括弧の列・仮引数の後ろの本体の範囲を、1か所で読む。
WHY: 同じ読み方が CSV の列・計算式・JSX・挙動の各機能で要るため、機能ごとに写すと食い違うため。

【接続】
呼出元: _react_facts.py が再輸出する。_jsx_chain.py は _tag_end・_open_stack・_top_q・_scope_after_params を _react_facts から import する。
  _USESTATE は _csv_rows・state_initials が使う(_react_facts.py の残りの機能の中で実測)。
依存先: _react_facts_core.py(_end)。
"""
import re
from _react_facts_core import _end

# useState の [状態, setter] の対(呼出元: _csv_rows・state_initials)
_USESTATE = re.compile(r"\bconst\s*\[\s*([A-Za-z_$][\w$]*)\s*,\s*([A-Za-z_$][\w$]*)\s*\]\s*=\s*useState\b")


def _expr_end(text, i):
    """text[i] から始まる式の終わり(深さ0のカンマ、または対の無い閉じ括弧の位置)を返す。文字列の中は数えない。"""
    depth, quote = 0, None
    for j in range(i, len(text)):
        c = text[j]
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                return j
            depth -= 1
        elif c == "," and depth == 0:
            return j
    return len(text)


def _tag_end(text, i):
    """text[i] の `<` から始まる開きタグの終わりの `>` の位置。属性値の {…} と引用符の中の `>`(=> など)は数えない。"""
    j = i
    while j < len(text):
        c = text[j]
        if c == "{":
            j = _end(text, j)
        elif c in "\"'":
            j = text.find(c, j + 1)
            if j < 0:
                break
        elif c == ">":
            return j
        j += 1
    return len(text) - 1


def _open_stack(text, pos):
    """text[:pos] を前から読み、まだ閉じていない ( と { を [(記号, 位置), ...] で返す。文字列・コメントの中は数えない。"""
    st, quote, i = [], None, 0
    while i < pos:
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c == "/" and text[i + 1:i + 2] == "/":
            j = text.find("\n", i)
            i = pos if j < 0 else j
            continue
        elif c == "/" and text[i + 1:i + 2] == "*":
            j = text.find("*/", i + 2)
            i = pos if j < 0 else j + 2
            continue
        elif c in "({":
            st.append((c, i))
        elif c in ")}" and st:
            st.pop()
        i += 1
    return st


def _top_q(s):
    """s の深さ0の三項の `?` の位置(?. と ?? は除く)。無ければ -1。"""
    depth, quote = 0, None
    for i, c in enumerate(s):
        if quote:
            if c == quote:
                quote = None
        elif c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "?" and depth == 0 and s[i + 1:i + 2] not in (".", "?") and s[i - 1:i] != "?":
            return i
    return -1


def _scope_after_params(text, po):
    """text[po] の `(` で始まる仮引数の直後の本体(`=> {…}`・`=> 式`・`{…}`)の範囲 (s, e) を返す。無ければ None。"""
    pe = _end(text, po)
    sm = re.match(r"\s*(?::\s*[\w<>\[\]|, ]+?)?\s*(=>|\{)\s*", text[pe + 1:pe + 200])
    if not sm:
        return None
    if sm.group(1) == "{":
        s = pe + 1 + sm.end(1) - 1
        return s, _end(text, s)
    s = pe + 1 + sm.end()
    e = _expr_end(text, s)
    semi = text.find(";", s)
    return s, (min(e, semi) if semi >= 0 else e)
