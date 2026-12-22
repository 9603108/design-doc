#!/usr/bin/env python3
"""3画面以上が使う共通部品を数える。CLI は別冊「共通部品一覧」の行を JSON で出す。

接続: compose_maui_design.py が 1.1 から共通部品を除くのに使い、generate_design.js が別冊を作る前に CLI を呼ぶ。
"""
import argparse
import json
from pathlib import Path

from extract_maui_draft import page_sources, service_files
from _maui_nav_facts import screen_name

SHARED_BY = 3
NOTE = "共通の部品は別冊「共通部品一覧.docx」を参照してください。"


def usage(views):
    """{ファイルの絶対パス: それを使う画面の XAML の一覧}。"""
    used = {}
    for page in sorted(Path(views).glob("*Page.xaml")):
        sources = page_sources(str(page))
        for file in dict.fromkeys(str(Path(f).resolve()) for f in [*sources, *service_files(sources)]):
            used.setdefault(file, []).append(page)
    return used


def common_files(views):
    return {file for file, pages in usage(views).items() if len(pages) >= SHARED_BY}


def catalog(views, project):
    root = Path(views).resolve().parent
    descriptions = project.get("file_descriptions", {})
    names, rows = {}, []
    for file, pages in usage(views).items():
        if len(pages) < SHARED_BY:
            continue
        for page in pages:
            names.setdefault(page, screen_name(page, project) or "名称未定の画面")
        path = Path(file)
        rows.append({"file": path.name,
                     "path": path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name,
                     "role": descriptions.get(path.name, "未確定"),
                     "screens": list(dict.fromkeys(names[page] for page in pages)),
                     "screen_count": len(pages)})
    unnamed = sorted({page.stem for page, name in names.items() if name == "名称未定の画面"})
    return {"rows": sorted(rows, key=lambda r: r["path"]), "unnamed_pages": unnamed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("views", type=Path)
    parser.add_argument("--project-config", type=Path)
    args = parser.parse_args()
    project = json.loads(args.project_config.read_text(encoding="utf-8")) if args.project_config else {}
    print(json.dumps(catalog(args.views, project), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
