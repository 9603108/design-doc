#!/usr/bin/env python3
"""MAUI 画面(XAML と C#)から Phase 1 の下書き JSON を作る。

目的: extract_react_draft.py と同じ形(events・db_operations・event_processes・unresolved)を MAUI 画面で出す。
意味: 項目のイベントとハンドラの対応、ハンドラから呼ぶ UploadThenDownloadAsync の流れ名を、
      ソースから機械的に決めるため。推測で埋めず、結べないものは unresolved に出す。
入力: --config <screen_config.json>(screen_name と source_files を読む)。出力: --out <JSON>。
終了コード: 0=未解決なし / 1=unresolved が1件以上(下書きは書く) / 2=入力不正。
接続: 呼出元は手動の実行。呼出先は同じフォルダの maui_xaml_scan.py(X_NAME・local_name・is_event_attr)と
      maui_cs_scan.py(scan_file)。標準ライブラリのみを使う。

対応規則(_MAUI.md の §1 と §2 に従う。この下書きは events の部分だけを書く)
1. 操作の単位: XAML の x:Name 付き要素のイベント属性1つを、events の1行にする。初期表示(EV00)は除く。
2. 動作の語: Clicked・Tapped は『タップ』(ACTION_BY_ATTR)。ほかのイベント属性は events に入れず unresolved に出す。スキャン・F キー押下は XAML のイベントからは出ないので、このスクリプトは作らない。
   Command の束ね: Button・TapGestureRecognizer の Command はタップ。ほかの Command(ReturnCommand など)は動作の語が決まらないので unresolved に出す。
3. 項目名と表示名: trigger の項目名は x:Name の値。ui_label は同じ要素の Text・Content・Title の値(無ければ空)。
4. 動作場所: ハンドラ本体(1段先まで)にある UploadThenDownloadAsync の呼出しが有れば『サーバー(ファイル連携)』、無ければ『端末アプリ』。端末ファイル・定義のみは、このスクリプトでは判定しない。
5. 初期表示(EV00): OnAppearing に結ぶ。画面の操作ではないので、動作は『初期表示』のまま。
6. 結べないもの: x:Name の無い要素・ハンドラが .cs に無い・タップに当たらない属性は、unresolved に『ソースで判断できなかった所』と理由を書く。events には入れない。
7. FTP 交換: 流れ名は db_operations に残すだけ。要求(st_)と応答(ed_)の対、結果送信(Up_)、db_operations の分け方は、このスクリプトは作らず、prompts/_MAUI.md の §2 に従って書く。
"""
import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from maui_cs_scan import scan_file as cs_scan  # noqa: E402
from maui_xaml_scan import X_NAME, is_event_attr, local_name  # noqa: E402

# XAML のイベント属性から動作の語を選ぶ表。_MAUI.md §1 の3語のうち、XAML から出るのはタップだけ。ここに無い属性は unresolved に出す
ACTION_BY_ATTR = {"Clicked": "タップ", "Tapped": "タップ"}
# 初期表示(EV00)はこのハンドラ名に結ぶ
INIT_HANDLER = "OnAppearing"
COMMAND_ATTRS = {"Command", "ReturnCommand", "ActivateCommand"}
TAP_ELEMENTS = {"Button", "TapGestureRecognizer"}


def read_lines(path):
    with open(path, encoding="utf-8") as f:
        return f.read().splitlines()


def command_name(value):
    """{Binding X} または {Binding Source=..., Path=X} の X を返す。読めなければ None。

    WHY: Path= を先に見る。Source={...} の中の語を名前と誤らないため。
    """
    m = re.search(r"Path=([A-Za-z_]\w*)", value) or re.search(r"Binding\s+([A-Za-z_]\w*)\b(?!\s*=)", value)
    return m.group(1) if m else None


def method_candidates(name):
    """Command の名前から探すメソッド名の候補。完全一致だけで照合する。末尾の Command を外した名も候補にする。

    WHY: 生成型のコマンドは Async を外した名で作られるため。
    """
    c = [name]
    if name.endswith("Command"):
        base = name[: -len("Command")]
        c += [base, base + "Async"]
    return c


def action_of(it):
    """操作属性 it の動作の語を返す。決められなければ None。呼出元: build_rows()。"""
    if it["attr"] in ACTION_BY_ATTR:
        return ACTION_BY_ATTR[it["attr"]]
    if it["attr"] == "Command" and it["element"] in TAP_ELEMENTS:
        return "タップ"
    return None


def load_cs_units(paths):
    """C# の各ファイルを maui_cs_scan で読み、メソッドと UploadThenDownloadAsync 呼出を返す。

    呼出元: main()。呼出先: maui_cs_scan.scan_file()。
    """
    units = []
    for p in paths:
        info = cs_scan(p, os.path.basename(p))
        units.append({"file": os.path.basename(p), "lines": read_lines(p),
                      "methods": info["methods"], "uploads": info["uploadThenDownload"]})
    return units


def xaml_items(path):
    """XAML の操作属性(イベント属性と Command の束ね)を、文書順の一覧にする。

    WHY: TapGestureRecognizer は x:Name を持たず名前は親の要素にあるため祖先をたどる。Button は祖先をたどらず、自分の x:Name か Text のみ。
    行番号は ET が持たないので、属性の値を含む最初の行にする。表示文言 display は同じ要素の Text・Content・Title の値。
    """
    text = read_lines(path)
    root = ET.parse(path).getroot()
    parent = {c: p for p in root.iter() for c in p}
    items = []
    for el in root.iter():
        for attr, value in el.attrib.items():
            a = local_name(attr)
            if not (is_event_attr(a) or a in COMMAND_ATTRS):
                continue
            name = el.attrib.get(X_NAME)
            if name is None and local_name(el.tag) == "Button":
                label = el.attrib.get("Text", "")
                name = None if label.startswith("{") else (label or None)
            node = el if name is None and local_name(el.tag) == "TapGestureRecognizer" else None
            while node is not None and name is None:
                name = node.attrib.get(X_NAME)
                node = parent.get(node)
            line = next((i for i, l in enumerate(text, 1) if f'"{value}"' in l), 0)
            items.append({"name": name, "element": local_name(el.tag), "attr": a,
                          "handler": command_name(value) if a in COMMAND_ATTRS else value, "line": line,
                          "display": el.attrib.get("Text") or el.attrib.get("Content") or el.attrib.get("Title") or ""})
    return items


def find_methods(units, name):
    """名前が一致するメソッドを (unit, method) の一覧で返す。呼出元: flows_of()。"""
    return [(u, m) for u in units for m in u["methods"] if m["name"] == name]


def body_end(unit, m):
    """メソッド m の本体の最後の行。次のメソッド宣言の手前までを近似とする。"""
    later = [x["line"] for x in unit["methods"] if x["line"] > m["line"]]
    return min(later) - 1 if later else len(unit["lines"])


def uploads_in(unit, m):
    """メソッド m の本体にある UploadThenDownloadAsync 呼出を、流れ名(flow)と出典つきで返す。"""
    end = body_end(unit, m)
    # WHY: firstArg は引数の生の文字列。文字列リテラルの時だけ流れ名にする。式は流れ名にせず、式を残して unresolved に出す。
    out = []
    for u in unit["uploads"]:
        if m["line"] <= u["line"] <= end:
            lit = re.fullmatch(r'"([^"\\]*)"', u["firstArg"])
            out.append({"file": unit["file"], "line": u["line"],
                        "flow": lit.group(1) if lit else None, "expr": u["firstArg"]})
    return out


def flows_of(units, handler):
    """ハンドラの本体の UploadThenDownloadAsync 呼出を返す。本体に無ければ、ハンドラが呼ぶ1段先のメソッドを見る。

    呼出元: build_rows()。ハンドラの定義が無いときは None(呼出元が unresolved に出す)。
    """
    hits = []
    for cand in method_candidates(handler):
        hits = find_methods(units, cand)
        if hits:
            break
    if not hits:
        return None
    unit, m = hits[0]
    found = uploads_in(unit, m)
    if found:
        return found
    names = {x["name"] for u in units for x in u["methods"]}
    text = "\n".join(unit["lines"][m["line"] - 1:body_end(unit, m)])
    callees = [n for n in dict.fromkeys(re.findall(r"\b(\w+)\s*\(", text))
               if n in names and n != handler]
    for callee in callees:
        for cu, cm in find_methods(units, callee):
            found += uploads_in(cu, cm)
    return found


def build_rows(screen, xaml_files, units):
    """EV00(初期表示)と項目ごとのイベントを作る。結べないものは unresolved に出し、events には入れない。

    戻り値: (rows, unresolved)。rows の各要素は code・trigger・action・ui_label・file・line・handler・flows。
    動作の語は ACTION_BY_ATTR、表示名は display。
    """
    init_found = bool(find_methods(units, INIT_HANDLER))
    rows = [{"code": "EV00", "trigger": f"{screen}の初期表示時", "action": "初期表示", "ui_label": "",
             "file": "", "line": 0, "handler": INIT_HANDLER if init_found else None,
             "flows": flows_of(units, INIT_HANDLER) or []}]
    unresolved = []
    for path in xaml_files:
        base = os.path.basename(path)
        for it in xaml_items(path):
            if not it["name"]:
                unresolved.append({"file": base, "line": it["line"], "reason": "ソースで判断できなかった所: x:Name の無い要素のイベント属性"})
                continue
            action = action_of(it)
            if action is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: 動作の語に当たらない属性 {it['attr']}"})
                continue
            if it["handler"] is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: Command の名前が読めない({it['attr']})"})
                continue
            flows = flows_of(units, it["handler"])
            if flows is None:
                unresolved.append({"file": base, "line": it["line"],
                                   "reason": f"ソースで判断できなかった所: ハンドラ {it['handler']} の定義が .cs に無い"})
                continue
            for f in flows:
                if f["flow"] is None:
                    unresolved.append({"file": f["file"], "line": f["line"],
                                       "reason": f"ソースで判断できなかった所: 流れ名が式({f['expr']})"})
            rows.append({"code": f"EV{len(rows):02d}",
                         "trigger": f"{screen}の[項目番号]{it['name']}を{action}する。",
                         "action": action, "ui_label": it["display"], "file": base,
                         "line": it["line"], "handler": it["handler"], "flows": flows})
    unresolved = list({(u["file"], u["line"], u["reason"]): u for u in unresolved}.values())
    return rows, unresolved


def assemble(screen_rows):
    """rows から下書きの events・db_operations・event_processes を組む。

    db_operations は流れ名の初出順。trigger_events はその流れを呼ぶ event_code の配列。
    classification は _MAUI.md §1 の動作場所の語。流れが有ればサーバー(ファイル連携)、無ければ端末アプリ。
    """
    events, processes, ops = [], [], {}
    for r in screen_rows:
        events.append({"event_code": r["code"], "trigger": r["trigger"], "action": r["action"], "content": "",
                       "classification": "サーバー(ファイル連携)" if r["flows"] else "端末アプリ", "ui_label": r["ui_label"],
                       "source": {"file": r["file"], "line": r["line"], "handler": r["handler"]}, "src": []})
        for c in r["flows"]:
            if c["flow"] is None:
                continue
            op = ops.setdefault(c["flow"], {"trigger_events": [], "call_sites": []})
            if r["code"] not in op["trigger_events"]:
                op["trigger_events"].append(r["code"])
            site = {"file": c["file"], "line": c["line"]}
            if site not in op["call_sites"]:
                op["call_sites"].append(site)
        processes.append({"event_code": r["code"], "src": [],
                          "details": [f"・{f} の要求ファイルをリクエストする"
                                      for f in dict.fromkeys(c["flow"] for c in r["flows"] if c["flow"] is not None)]})
    db_operations = [{"api_endpoint": {"action": k, "trigger_events": v["trigger_events"],
                                       "call_sites": v["call_sites"]}} for k, v in ops.items()]
    return {"events": events, "db_operations": db_operations, "event_processes": processes}


def main(argv=None):
    """CLI の入口。入力を検め、解析して下書きを書き、終了コード 0/1/2 を返す。"""
    p = argparse.ArgumentParser(description="MAUI(XAML と C#)の画面から Phase 1 の下書き JSON を作る")
    p.add_argument("--config", required=True, help="screen_config.json のパス")
    p.add_argument("--out", required=True, help="出力する下書き JSON のパス")
    args = p.parse_args(argv)
    try:
        with open(args.config, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"[入力不正] {args.config}: {e}", file=sys.stderr)
        return 2
    screen = cfg.get("screen_name", "")
    srcs = [os.path.expanduser(os.path.expandvars(s)) for s in cfg.get("source_files", []) if s]
    missing = [s for s in srcs if not os.path.isfile(s)]
    if not screen or not srcs or missing:
        print(f"[入力不正] screen_name が無いか、source_files が空か無いファイルがある: {missing}", file=sys.stderr)
        return 2
    try:
        rows, unresolved = build_rows(
            screen,
            [s for s in srcs if s.lower().endswith(".xaml")],
            load_cs_units([s for s in srcs if s.lower().endswith(".cs")]))
    except ET.ParseError as e:
        print(f"[入力不正] XAML の解析に失敗: {e}", file=sys.stderr)
        return 2
    out = assemble(rows)
    out["unresolved"] = unresolved
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return 1 if unresolved else 0


if __name__ == "__main__":
    sys.exit(main())
