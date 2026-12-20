#!/usr/bin/env python3
"""MAUI の *.xaml を走査し、x:Name・イベント属性・{Binding} を JSON で標準出力する。

目的: 画面 XAML の部品・イベント接続・データバインディングを機械的に一覧にする。
意味: 設計書作成の入力を、目視でなく実ソースから決めるため。
接続: 呼出元は手動の実行(引数に MAUI ソースのフォルダの絶対パス)。
      標準ライブラリ(xml.etree)のみを使う。
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

# x:Name は XAML 2009 名前空間の Name 属性
X_NAME = "{http://schemas.microsoft.com/winfx/2009/xaml}Name"
# {Binding ...} の値(マークアップ拡張)を拾う
BINDING_RE = re.compile(r"^\s*\{\s*(?:x:)?Binding\b.*\}\s*$", re.DOTALL)


def local_name(tag):
    # 名前空間付きタグ({uri}Local)から Local を取り出す
    return tag.rsplit("}", 1)[-1]


def is_event_attr(name):
    # イベント属性: On で始まる、または Clicked・Completed で終わる属性
    return name.startswith("On") or name.endswith("Clicked") or name.endswith("Completed")


def scan_file(path):
    """1つの XAML を読み、names・events・bindings を返す。

    Why: 解析失敗のファイルも JSON に残し、全体の走査を止めないため。
    """
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        return {"error": str(e), "names": [], "events": [], "bindings": []}

    names, events, bindings = [], [], []
    for el in root.iter():
        elem = local_name(el.tag)
        x_name = el.attrib.get(X_NAME)
        if x_name:
            names.append({"element": elem, "name": x_name})
        for attr, value in el.attrib.items():
            attr_local = local_name(attr)
            if is_event_attr(attr_local):
                events.append({"element": elem, "attr": attr_local, "value": value})
            if BINDING_RE.match(value):
                bindings.append({"element": elem, "attr": attr_local, "value": value.strip()})
    return {"names": names, "events": events, "bindings": bindings}


def main():
    if len(sys.argv) != 2:
        sys.stderr.write("usage: maui_xaml_scan.py <MAUI ソースのフォルダの絶対パス>\n")
        return 2
    base = os.path.abspath(sys.argv[1])
    result = {}
    # 配下の *.xaml を全部読む。キーは base からの相対パス
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for fn in sorted(filenames):
            if not fn.lower().endswith(".xaml"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, base).replace(os.sep, "/")
            result[rel] = scan_file(full)
    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
