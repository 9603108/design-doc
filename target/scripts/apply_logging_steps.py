#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
apply_logging_steps.py — 観測点ログ処理を独立 [L1]-[L8] + サブ [L4a]-[L4f] として定義し、
                          各 F00X / B00X の steps からは呼出のみ記述する（v40 で構造改訂）

【目的】
project_config.json の logging.observation_points を読み、観測点ログ処理を独立した「共通ログ処理」として
中間 JSON に `common_logging_processes[]` を新設。各 F00X / B00X の steps からは
「[LN] 観測点 N 記録 を呼ぶ」の1行（kind='logging_call', call_id='L1' 等）で参照する。

【意味合い】
v39 で各 F00X / B00X の steps に観測点ログ step を直書きしたため、
各処理から [FXX0] をコールする形になっておらず、同じ記述が複数箇所に重複していた点への対応。
ロギング処理は業務処理とは別の独立した責務であり、本来は共通モジュール処理として一度定義し、
各業務処理からは呼出するべき構造（[F00X] [B00X] と並ぶ [L1]-[L8] の独立 ID 体系）。

【接続情報】
- 入力: target/intermediate/{機能名}.json + target/intermediate/{機能名}_project_config.json
- 出力: 同 JSON を上書き
  - 新規セクション: `common_logging_processes[]` (観測点ログ処理 14個 = [L1]-[L8] + [L4a]-[L4f])
  - 各 F00X.steps / B00X.processing に kind='logging_call' step を挿入（call_id 参照）
- 後段: generate_docx.js が §6.3「観測点ログ処理」として表示、各 F00X/B00X の steps では呼出のみ
- 仕様根拠: project_config.json logging / SKILL.md「Phase 5.7 観測点ログ処理」（v40 で改訂）

【設計原則】
- 観測点ログ処理本体は独立した [L1]-[L8] + サブ [L4a]-[L4f] として一度だけ定義（DRY）
- 各 F00X / B00X の steps では「[LN] を呼ぶ」の1行のみ（業務処理と並列）
- 冪等性: 既に kind='logging_call' な step がある場合は重複挿入しない
- project_config.json が空ならスキル汎用性確保のためスキップ
"""
import copy
import json
import sys
from pathlib import Path

# v43: ID 体系を id_scheme.json (スキル付属) 経由化、ハードコード接頭辞 "L" を全廃
# 汎用化: sys.argv[1] / FEATURE_NAME 環境変数対応のため get_feature_name_from_argv 経由化
import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # G17: python3 -I でも同じフォルダの import を通す
from _config_loader import get_feature_name_from_argv, get_logging_spec, format_id

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent.parent
INTERMEDIATE_DIR = SKILL_DIR / "target" / "intermediate"


def _build_common_logging_processes(op_map: dict, op_4_subs: list) -> list:
    """観測点ログ処理本体を [L1]-[L8] + サブ [L4a]-[L4f] として構築する。

    意味合い: 各観測点を独立した「共通処理」として一度だけ定義。各 F00X / B00X の steps からは
              [LN] を呼ぶ（kind='logging_call', call_id='L1' 等）形式で参照する。物理実装名
              （trigger_function / module_path）は本処理の内部にのみ記載され、業務処理側 §6.1/§6.2 には
              一切露出しない。
    """
    processes = []
    # 観測点 [1]-[8] 本体
    for op_no in sorted(op_map.keys()):
        op = op_map[op_no]
        # v43: id_scheme.json 経由（旧ハードコード "L{op_no}" 廃止）
        call_id = format_id("logging", op_no)
        label = op.get("label", "")
        layer = op.get("layer", "")
        triggered_when = op.get("triggered_when", "")
        business_meaning = op.get("business_meaning", "")
        required_fields = op.get("required_fields", []) or []
        captures = op.get("captures", []) or []
        processes.append({
            "process_id": call_id,
            "name": f"観測点[{op_no}] {label}記録",
            "area": "観測点ログ処理",
            "layer": layer,
            "overview": f"観測点[{op_no}] {label}の記録を行う共通処理。" + (f"業務的役割: {business_meaning}" if business_meaning else ""),
            "triggered_when": triggered_when,
            "recorded_fields": required_fields + (op.get("optional_fields", []) or []),
            "captures": captures,
            "_meta": {
                "trigger_function": op.get("trigger_function", ""),
                "module_path": op.get("module_path", ""),
                "v2_1_route": op.get("v2_1_route", "")
            }
        })

    # 観測点 [4] サブ観測 [L4a]-[L4f]
    sub_letters = ['a', 'b', 'c', 'd', 'e', 'f']
    for i, sub in enumerate(op_4_subs or []):
        if i >= len(sub_letters):
            break
        letter = sub_letters[i]
        # v43: id_scheme.json 経由（旧ハードコード "L4{letter}" 廃止、サブラベル付き ID として親と同じ番号 4 を共有）
        call_id = format_id("logging", 4, sub_label=letter)
        parent_call_id = format_id("logging", 4)  # サブの親 ID（LG4 等）
        sub_label = sub.get("label", "")
        processes.append({
            "process_id": call_id,
            "name": f"観測点[4]-サブ「{sub_label}」記録",
            "area": "観測点ログ処理",
            "layer": "backend",
            "overview": f"観測点[4]のサブ観測「{sub_label}」の記録を行う共通処理（[{parent_call_id}] の配下）。",
            "parent_call_id": parent_call_id,
            "recorded_fields": sub.get("required_fields", []) or [],
            "captures": sub.get("captures", []) or [],
            "_meta": {
                "trigger_function": sub.get("trigger_function", ""),
                "module_path": sub.get("module_path", ""),
                "implementation_status": sub.get("implementation_status", "")
            }
        })
    return processes


def _build_logging_call_step(call_id: str, observation_no: int, label: str, sub_label: str = "") -> dict:
    """各 FR# / BE# の steps に挿入する「[LN] 観測点 N 記録呼出」step を構築する。

    意味合い: description は業務担当者語彙のみで「[LN] を呼ぶ」と簡潔に。実装詳細は [LN] 本体（§6.3）にあるため
              ここでは重複させない。
    v50 Phase 2: step 内の参照キー call_id → logging_ref に rename（{category}_ref 命名統一）。
              旧 call_id は廃止、新規生成は logging_ref のみ。
    """
    sub_suffix = f"／サブ観測「{sub_label}」" if sub_label else ""
    description = f"[{call_id}] 観測点[{observation_no}] {label}{sub_suffix}記録 を呼ぶ"
    return {
        "kind": "logging_call",
        "description": description,
        "logging_ref": call_id,  # v50 Phase 2: 旧 call_id → logging_ref（{category}_ref 命名統一）
        "observation_no": observation_no,
        "observation_sub": sub_label if sub_label else None
    }


def _renumber(steps: list) -> list:
    """step_no を 1 から再採番"""
    for i, s in enumerate(steps, 1):
        s["step_no"] = i
    return steps


def _strip_old_logging_steps(steps: list) -> list:
    """v39 で挿入した kind='logging' / kind='logging_call' な step を全削除（冪等性確保）"""
    return [s for s in (steps or []) if s.get("kind") not in ("logging", "logging_call")]


def _front_event_codes(data: dict) -> dict:
    """フロント処理 ID → その処理を起動するイベントの event_code の集合。

    WHY: project_config の観測点の event_codes / position_by_event は event_code で書くが、front_processes は
    event_code を持たないので trigger_groups から引く。呼出元: insert_logging_calls_into_front_processes。
    """
    # 再実行した中間 JSON は trigger の event_code が event_ref に変わっているので events[] から戻す
    by_no = {e.get("no"): e.get("legacy_event_code") or e.get("event_code") for e in data.get("events", []) or []}
    codes = {}
    for group in data.get("trigger_groups", []) or []:
        for t in group.get("triggers", []) or []:
            code = t.get("event_code") or by_no.get(t.get("event_ref"))
            called = list(t.get("front_refs") or t.get("calls") or [])
            called += [d.get("then_call") for d in t.get("dispatch", []) or []]
            for pid in called:
                if code and pid:
                    codes.setdefault(pid, set()).add(code)
    return codes


def _fill_called_by(data: dict, id_map: dict):
    """観測点ログ処理の called_by(docx の「呼出元」)を、呼出を入れ終えた処理の番号で書く。

    id_map: 現在の ID → 後段の apply_id_scheme.py が振る ID。WHY: 文の中の番号は後段で置き換わらないので、
    振り直し後の番号を先に書く。呼出元: main(呼出 step を入れた後)。
    """
    processes = [(p, p.get("steps")) for p in data.get("front_processes", []) or []]
    processes += [(p, p.get("processing")) for p in data.get("backend_processes", []) or []]
    for log in data.get("common_logging_processes", []) or []:
        users = [f"[{id_map.get(p.get('process_id'), p.get('process_id'))}]" for p, steps in processes
                 if any(s.get("logging_ref") == log["process_id"] for s in steps or [])]
        when = log.get("triggered_when")
        if users:
            log["called_by"] = "".join(users)
        elif when:
            log["called_by"] = f"処理の手順からは呼び出さず、{when}に共通の仕組みで記録する"
        else:
            log["called_by"] = "処理の手順からは呼び出さず、共通の仕組みで記録する"


def insert_logging_calls_into_front_processes(data: dict, op_map: dict):
    """front_processes の各 F00X.steps から既存ログ step を除去し、観測点呼出 step を挿入。

    挿入ルール:
    - 先頭に [L1] フロント操作記録 呼出
    - backend_call kind の各 step 前に [L2] フロント→送信記録、後に [L6] フロント←受信記録
    - screen_update kind の最後の step 後に [L7] フロント処理記録
    - 末尾は何も挿入しない（[L8] は audit-logger 側、F00X からは直接呼ばない）
    - 観測点に event_codes があれば、そのイベントの処理にだけ入れる。
    - position_by_event のキーは event_code、処理の ID、処理の name(ID・name が優先)。値は "start"(先頭)・"end"(末尾)・
      {"after": 文の一部, "when": 文頭に付ける条件(任意)} か、その配列(配列は複数回入れる)。after はその文を含む
      最初の手順の直後に入れる(当たらなければ ERROR で止める)
    """
    count = 0
    codes_by_front = _front_event_codes(data)
    for fp in data.get("front_processes", []) or []:
        # 既存 logging step を全削除（冪等性）
        steps = _strip_old_logging_steps(fp.get("steps", []) or [])
        new_steps = []
        codes = codes_by_front.get(fp.get("process_id"), set())
        # この処理に入れる観測点。event_codes の無い観測点は全部の処理に入れる
        ops = {n: op for n, op in op_map.items() if not op.get("event_codes") or codes & set(op["event_codes"])}
        tail = []
        afters = []  # (呼出 step, 直後に置く先の手順)。WHY: 記録の位置は処理の成否で決まるので、手順の文で指定する
        # v43: id_scheme.json 経由で呼出 ID 生成（旧ハードコード "L1"/"L2"/"L6"/"L7" 廃止）
        # [LN] フロント操作記録 呼出（既定は先頭。position_by_event で位置と回数を変える）
        if 1 in ops:
            # WHY: 同じイベントから起動する処理が複数あるので、処理の ID・name の指定を event_code より先に引く
            by_key = ops[1].get("position_by_event") or {}
            keys = [fp.get("process_id"), fp.get("name")] + sorted(codes)
            pos = next((by_key[k] for k in keys if by_key.get(k)), "start")
            for p in pos if isinstance(pos, list) else [pos]:
                call = _build_logging_call_step(format_id("logging", 1), 1, ops[1].get("label", ""))
                if not isinstance(p, dict):
                    (tail if p == "end" else new_steps).append(call)
                    continue
                target = next((s for s in steps if p["after"] in str(s.get("description") or "")), None)
                if target is None:
                    sys.exit(f"[ERROR] position_by_event の after が当たりません: {fp.get('process_id')} 「{p['after']}」")
                if p.get("when"):
                    call["description"] = f"{p['when']} {call['description']}"
                afters.append((call, target))
        last_screen_update_idx = None
        for s in steps:
            kind = s.get("kind", "")
            if kind == "backend_call" and 2 in ops:
                new_steps.append(_build_logging_call_step(format_id("logging", 2), 2, ops[2].get("label", "")))
            new_steps.append(s)
            if kind == "backend_call" and 6 in ops:
                new_steps.append(_build_logging_call_step(format_id("logging", 6), 6, ops[6].get("label", "")))
            if kind == "screen_update":
                last_screen_update_idx = len(new_steps) - 1
        if last_screen_update_idx is not None and 7 in ops:
            new_steps.insert(last_screen_update_idx + 1, _build_logging_call_step(format_id("logging", 7), 7, ops[7].get("label", "")))
        # 後ろから入れる。WHY: 同じ手順の直後に複数あるとき、書いた順を保つ
        for call, target in reversed(afters):
            i = next(i for i, s in enumerate(new_steps) if s is target) + 1
            # WHY: API の呼出の直後には受信の記録が付くので、その後に入れる(間に割り込むと、受信より先に操作を記録する順になる)
            if target.get("kind") == "backend_call" and 6 in ops:
                i += 1
            new_steps.insert(i, call)
        fp["steps"] = _renumber(new_steps + tail)
        count += 1
    return count


def insert_logging_calls_into_backend_processes(data: dict, op_map: dict, op_4_subs: list, sub_label_by_kind: dict = None):
    """backend_processes の各 B00X.processing から既存ログ step を除去し、観測点呼出 step を挿入。

    挿入ルール:
    - 先頭に [L3] バック←受信記録 呼出
    - 最初の業務処理 step 前に [L4] バック処理記録 呼出
    - kind=transaction の前後に [L4a] DB-TX 境界記録 呼出
    - kind=db_operation の後に [L4b] SQL 実行記録 呼出
    - kind=cache_op の後に [L4c] キャッシュ操作記録 呼出
    - kind=audit の後に [L4d] 監査イベント記録 呼出（同時に [L8] も audit-logger 側で発火）
    - kind=external 系の後に [L4e] 外部サービス呼出記録 呼出
    - kind=authorization の後に [L4f] 認可チェック記録 呼出
    - 末尾に [L5] バック→送信記録 呼出
    """
    # v43: サブ観測ラベル → call_id のマップ（id_scheme.json 経由）
    sub_label_to_id = {}
    sub_letters = ['a', 'b', 'c', 'd', 'e', 'f']
    for i, sub in enumerate(op_4_subs or []):
        if i >= len(sub_letters):
            break
        # サブラベル付き ID は親観測点 4 と同じ番号を共有（例: LG4-a）
        sub_call_id = format_id("logging", 4, sub_label=sub_letters[i])
        sub_label_to_id[sub.get("label", "")] = (sub_call_id, sub.get("label", ""))

    kind_to_sub = {
        "transaction": "DB-TX 境界",
        "db_operation": "SQL 実行",
        "cache_op": "キャッシュ操作",
        "audit": "監査イベント",
        "send_audit": "監査イベント",
        "external": "外部サービス呼出",
        "s3_op": "外部サービス呼出",
        "ses_op": "外部サービス呼出",
        "sqs_op": "外部サービス呼出",
        "authorization": "認可チェック",
        "auth_check": "認可チェック"
    }
    # project_config の logging.sub_label_by_kind（kind → ラベル）で既定値を上書きする
    kind_to_sub.update(sub_label_by_kind or {})

    count = 0
    for bp in data.get("backend_processes", []) or []:
        proc = _strip_old_logging_steps(bp.get("processing", []) or [])
        new_proc = []
        # v43: id_scheme.json 経由で呼出 ID 生成（旧ハードコード "L3"/"L4"/"L5" 廃止）
        # [LN] バック←受信記録 呼出（先頭）
        if 3 in op_map:
            new_proc.append(_build_logging_call_step(format_id("logging", 3), 3, op_map[3].get("label", "")))
        # [LN] バック処理記録 呼出（最初の業務処理 step の前）
        l4_inserted = False
        business_kinds = ("validation", "db_operation", "calculation", "cache_op", "response_build", "transaction", "audit", "external", "authorization")
        for s in proc:
            kind = s.get("kind", "")
            if (not l4_inserted) and kind in business_kinds:
                if 4 in op_map:
                    new_proc.append(_build_logging_call_step(format_id("logging", 4), 4, op_map[4].get("label", "")))
                l4_inserted = True
            new_proc.append(s)
            # サブ観測呼出
            sub_label = kind_to_sub.get(kind)
            if sub_label and sub_label in sub_label_to_id:
                call_id, label = sub_label_to_id[sub_label]
                new_proc.append(_build_logging_call_step(call_id, 4, op_map.get(4, {}).get("label", ""), sub_label=label))
        # [LN] バック→送信記録 呼出（末尾）
        if 5 in op_map:
            new_proc.append(_build_logging_call_step(format_id("logging", 5), 5, op_map[5].get("label", "")))
        bp["processing"] = _renumber(new_proc)
        count += 1
    return count


def main():
    # 2026-10-05 汎用化: 機能名は第1引数（sys.argv[1]）か FEATURE_NAME 環境変数で決まり、どちらも無ければ止まる
    # 意味合い: 機能名をスクリプトに直書きしないので、どの画面でも同じスクリプトを再利用できる
    # 接続情報: 解決は _config_loader.get_feature_name_from_argv()。結果は下の中間 JSON のパスと get_logging_spec() に渡す
    feature_name = get_feature_name_from_argv()
    intermediate_json = INTERMEDIATE_DIR / f"{feature_name}.json"
    print(f"[INFO] target feature: {feature_name}")
    print(f"[INFO] intermediate JSON: {intermediate_json}")

    if not intermediate_json.exists():
        print(f"[ERROR] 中間JSONが見つかりません: {intermediate_json}", file=sys.stderr)
        sys.exit(1)

    # 汎用化: feature_name を明示的に伝搬
    logging_spec = get_logging_spec(feature_name)
    if not logging_spec:
        print("[INFO] project_config.json にロギング規約なし、スキップ")
        return

    obs_points = logging_spec.get("observation_points", []) or []
    op_map = {int(p["no"]): p for p in obs_points if p.get("no") is not None}
    op_4 = op_map.get(4, {}) or {}
    op_4_subs = op_4.get("sub_observations", []) or []

    print(f"[INFO] 観測点数: {len(op_map)}、観測点 [4] サブ: {len(op_4_subs)}")

    with intermediate_json.open("r", encoding="utf-8") as f:
        data = json.load(f)

    # 1. 観測点ログ処理本体を common_logging_processes として新設
    data["common_logging_processes"] = _build_common_logging_processes(op_map, op_4_subs)
    print(f"[OK] common_logging_processes に観測点ログ処理 {len(data['common_logging_processes'])} 件定義（[L1]-[L8] + サブ [L4a]-[L4f]）")

    # 2. 各 F00X / B00X の steps に呼出 step を挿入
    front_count = insert_logging_calls_into_front_processes(data, op_map)
    back_count = insert_logging_calls_into_backend_processes(data, op_map, op_4_subs, logging_spec.get("sub_label_by_kind"))

    # 3. 呼出元の文。番号は次の段の apply_id_scheme.py と同じ採番を複製に当てて先に求める
    from apply_id_scheme import build_id_mapping
    _fill_called_by(data, build_id_mapping(copy.deepcopy(data))[1])

    with intermediate_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"[OK] front_processes の steps に観測点呼出 step を挿入: {front_count} 件")
    print(f"[OK] backend_processes の processing に観測点呼出 step を挿入: {back_count} 件")
    print(f"[OK] 保存先: {intermediate_json}")


def selftest():
    """event_codes・position_by_event・呼出元の文の当たりと外れ。呼出元: --selftest。"""
    data = {
        "events": [{"no": "EV6", "legacy_event_code": "EV05"}],
        "trigger_groups": [{"triggers": [{"event_code": "EV10", "calls": ["F001"]}, {"event_ref": "EV6", "calls": ["F002"]},
                                        {"event_code": "EV12", "calls": ["F003"]}]}],
        "front_processes": [{"process_id": p, "steps": [{"kind": "state_update"}]} for p in ("F001", "F002", "F003")],
    }
    op = {"no": 1, "event_codes": ["EV10", "EV05"], "position_by_event": {"EV05": "end"}}
    insert_logging_calls_into_front_processes(data, {1: op})
    kinds = [[s["kind"] for s in f["steps"]] for f in data["front_processes"]]
    assert kinds == [["logging_call", "state_update"], ["state_update", "logging_call"], ["state_update"]], kinds
    insert_logging_calls_into_front_processes(data, {1: {"no": 1}})
    # after: 当たる手順の直後に入れ、当たらなければ止まる
    d2 = {"trigger_groups": [{"triggers": [{"event_code": "EV05", "calls": ["F001"]}]}],
          "front_processes": [{"process_id": "F001", "steps": [{"kind": "branch", "description": x} for x in ("失敗した場合", "成功した場合")]}]}
    insert_logging_calls_into_front_processes(d2, {1: {"no": 1, "position_by_event": {"EV05": {"after": "失敗"}}}})
    assert [s["kind"] for s in d2["front_processes"][0]["steps"]] == ["branch", "logging_call", "branch"], d2
    try:
        insert_logging_calls_into_front_processes(d2, {1: {"no": 1, "position_by_event": {"EV05": {"after": "無い文"}}}})
    except SystemExit as e:
        assert "[ERROR]" in str(e), e
    else:
        raise AssertionError("当たらない after で止まらない")
    assert all(f["steps"][0]["kind"] == "logging_call" for f in data["front_processes"]), data
    # 配列・when: name の指定が event_code より優先し、書いた順に複数入る。当たらない after は配列でも止まる
    d3 = {"trigger_groups": d2["trigger_groups"],
          "front_processes": [{"process_id": "F001", "name": "検索", "steps": [{"kind": "branch", "description": x} for x in ("移るだけ", "一覧を開く")]}]}
    multi = ["start", {"after": "移るだけ"}, {"after": "一覧", "when": "成功した場合は"}, "end"]
    insert_logging_calls_into_front_processes(d3, {1: {"no": 1, "position_by_event": {"EV05": "end", "検索": multi}}})
    got3 = [(s["kind"] == "logging_call", s["description"].startswith("成功した場合は [")) for s in d3["front_processes"][0]["steps"]]
    assert got3 == [(True, False), (False, False), (True, False), (False, False), (True, True), (True, False)], d3
    try:
        insert_logging_calls_into_front_processes(d3, {1: {"no": 1, "position_by_event": {"F001": [{"after": "無い文"}]}}})
    except SystemExit as e:
        assert "[ERROR]" in str(e), e
    else:
        raise AssertionError("配列の当たらない after で止まらない")
    # after が API の呼出に当たるときは、受信の記録の後に入る
    d4 = {"trigger_groups": d2["trigger_groups"],
          "front_processes": [{"process_id": "F001", "steps": [{"kind": "backend_call", "description": "検索する"}]}]}
    insert_logging_calls_into_front_processes(d4, {1: {"no": 1, "position_by_event": {"EV05": {"after": "検索"}}}, 6: {"no": 6}})
    assert [s.get("observation_no") for s in d4["front_processes"][0]["steps"]] == [None, 6, 1], d4
    used, unused = format_id("logging", 1), format_id("logging", 8)
    data["common_logging_processes"] = [{"process_id": used}, {"process_id": unused, "triggered_when": "確定後"}]
    _fill_called_by(data, {"F001": "FR1", "F002": "FR2"})
    got = [c["called_by"] for c in data["common_logging_processes"]]
    assert got == ["[FR1][FR2][F003]", "処理の手順からは呼び出さず、確定後に共通の仕組みで記録する"], got
    print("[selftest OK] apply_logging_steps")


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
