#!/usr/bin/env python3
"""Check that the generated MAUI item and initial-state tables retain the XAML facts."""
import argparse
import json
from pathlib import Path

from _maui_design_facts import xaml_layout


def validate(document, page):
    _, facts = xaml_layout(page)
    layout = document["screen_layout"]["items"]
    initial = document["initialization"]["items"]
    if len(layout) != len(facts) or len(initial) != len(layout):
        return ["S1: XAML・画面項目・初期表示の件数が一致しない"]
    issues = []
    for index, (item, state, source) in enumerate(zip(layout, initial, facts), 1):
        key = f"S1: IT{index}"
        if item["no"] != f"IT{index}" or item["src"] != source["src"]:
            issues.append(f"{key}: 画面項目の出典または番号が一致しない")
        if item["item_name"] != state["item_name"] or item["no"] != state["no"]:
            issues.append(f"{key}: 初期表示表と画面項目の対応が一致しない")
        if source["label"] and item["item_name"] != source["label"]:
            issues.append(f"{key}: XAML の表示名が変わっている")
        if source["text"] and state["initial_value"] != source["text"]:
            issues.append(f"{key}: XAML の固定文が初期表示表にない")
        for field in ("active", "visible"):
            if state[field] != item[f"initial_{field}"]:
                issues.append(f"{key}: 初期状態が画面項目と一致しない ({field})")
            if source[field] != "未確定" and state[field] != source[field]:
                issues.append(f"{key}: 確定済みの初期状態が変わっている ({field})")
    return issues


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("intermediate", type=Path)
    parser.add_argument("page", type=Path)
    args = parser.parse_args()
    document = json.loads(args.intermediate.read_text(encoding="utf-8"))
    issues = validate(document, args.page)
    for issue in issues:
        print(f"[ERROR] {issue}")
    print(f"S1: {len(document['screen_layout']['items'])} 項目、ERROR {len(issues)} 件")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
