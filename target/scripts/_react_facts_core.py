#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_react_facts_core.py — _react_facts 系の機能別モジュールが共有する、TSX 文字列の走査の道具。

【目的】
括弧の対応・深さ0のカンマ・三項の `:` の位置を機械で読む部品を1か所に置く。
WHY: 機能別の各ファイルが同じ道具の写しを持つと、直す所が増えて食い違うため。

【接続】
呼出元: _react_facts_effects.py / _react_facts_fetch.py、および _react_facts.py に残る機能(_csv_col など)。
この中は他の _react_facts_* を import しない(循環させないため)。
"""
import re

# 直前が . でない識別子の呼出(.then( などのメソッド呼出は除く)
_CALL = re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")


def _end(text, i):
    """text[i] の開き括弧に対応する閉じ括弧の位置を返す。文字列リテラル内の括弧は数えない。見つからなければ末尾。"""
    depth, quote, esc = 0, None, False
    for j in range(i, len(text)):
        c = text[j]
        if quote is not None:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == quote:
                quote = None
            continue
        if c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return j
    return len(text) - 1


def _uniq(xs):
    return list(dict.fromkeys(xs))


def _split_top(s):
    """s を深さ0のカンマで割る(文字列の中のカンマは数えない)。空の部分は捨てる。"""
    parts, depth, quote, cur = [], 0, None, []
    for c in s:
        if quote:
            cur.append(c)
            if c == quote:
                quote = None
            continue
        if c in "\"'`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
            continue
        cur.append(c)
    last = "".join(cur).strip()
    if last:
        parts.append(last)
    return parts


def _top_colon(s):
    """s の深さ0・文字列の外にある最初の `:`(三項の else 側の手前)の位置。無ければ -1。"""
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
        elif c == ":" and depth == 0:
            return i
    return -1
