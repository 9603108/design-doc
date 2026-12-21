#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
_vp_selftest.py — verify_partials.py の組込み試験のうち、分担表と断片の合成を確かめる selftest_units

【目的】
分担表(units.json)どおりの断片は問題 0 件、担当外・重複・識別子の食い違い・参照切れ・H2 の列の省略は
種別が出ることを assert で確かめる。試験の中身は verify_partials の検査関数と _units の合成そのもの。

【接続】
  呼出元: verify_partials.selftest()(関数の中で遅延 import する。モジュール冒頭で import すると循環する)
  呼出先: verify_partials の check_*(検査)・_units(分担表と合成)・verify_intermediate・verify_vs_source
"""
import copy
import json
from pathlib import Path

from verify_partials import (check_composed_gaps, check_cl_src, check_error_rows, check_h2_columns,
                             check_h2_features, check_h2_logical_names, check_request_defaults, check_src_warn)


def selftest_units():
    """分担表どおりの断片は問題 0 件、担当外・重複・識別子の食い違い・参照切れは種別が出ることを確かめる"""
    import _units
    spec = _units.load_spec()
    assert _units.check_spec(spec) == [], f"分担表に重なり: {_units.check_spec(spec)}"
    good = {
        "H1": {"events": [{"event_code": "EV00", "trigger": "受注入力画面の初期表示時", "content": "一覧を表示する", "classification": "サーバー"},
                          {"event_code": "EV01", "trigger": "受注入力画面の確定ボタンをクリックする。", "content": "保存する", "classification": "サーバー"}]},
        "H2": {"db_operations": [{"id": "db_op_save", "api_endpoint": {"action": "save", "trigger_events": ["EV01"]},
                                  "operation_type": "INSERT"}]},
        "H3": {"api_spec": [{"action": "save", "method": "POST", "path": "/api/order",
                             "response_items": [{"key": "result", "no": 1, "data_type": "string", "display_name": "結果"}]}]},
        "H4": {"messages_backend": [{"message_id": "MSE00001", "code": "MSE00001", "severity": "error", "message": "保存に失敗しました"}]},
        "S1": {"screen_layout": {"items": [{"item_name": "確定", "area_ref": "A1", "item_type": "Button", "event_code": "EV01"}]}},
        "S2": {"api_spec": [{"action": "save", "description": "受注を保存する", "related_db_operations": ["db_op_save"],
                             "response_items": [{"key": "result", "description": "保存の結果"}],  # source・expression は担当が書かない(G20: 下書きから合成が入れる)
                             "response_to_screen_mapping": [{"api_field_path": "result", "screen_item_name": "確定"}],
                             "error_patterns": [{"condition": "保存できない", "status_code": 500, "message_id": "MSE00001"}]}],
               "db_operations": [{"id": "db_op_save", "dataset_name": "受注を登録する"}]},
        "S3": {"event_processes": [{"event_code": "EV01", "details": ["入力を確かめる", "・save をリクエストする"]}]},
    }
    assert _units.check_all(spec, good) == [], f"良い断片で問題が出た: {_units.check_all(spec, good)}"
    # G20: response_items の source はどの単位の担当でもない。S2 が書けば [範囲外] で S2 へ戻す
    own_src = copy.deepcopy(good)
    own_src["S2"]["api_spec"][0]["response_items"][0]["source"] = {"type": "const"}
    assert any(p.startswith("[範囲外]") and "source" in p and p.endswith("差し戻し先 S2") for p in _units.check_all(spec, own_src)), _units.check_all(spec, own_src)
    # 合成後の穴: 画面への写しが空・400 の検査が validations に無いと、断片の段階で S2・H4 へ戻す(最後の検査 verify_intermediate を待たない)
    assert check_composed_gaps(_units.compose(spec, good), good) == [], check_composed_gaps(_units.compose(spec, good), good)
    gap = copy.deepcopy(good)
    gap["S2"]["api_spec"][0]["response_to_screen_mapping"] = []
    gap["S2"]["api_spec"][0]["error_patterns"].append({"condition": "形式が違う", "status_code": 400, "message_id": "MSE00001"})
    out = check_composed_gaps(_units.compose(spec, gap), gap)
    assert [p.split(" ")[0] for p in out] == ["[画面への写し]", "[検査の漏れ]"] and out[0].endswith("差し戻し先 S2") and out[1].endswith("差し戻し先 H4"), out
    assert not check_composed_gaps(_units.compose(spec, {"S2": gap["S2"]}), {"S2": gap["S2"]})[1:], "H4 が未着でも [検査の漏れ] を出した"
    gap["S2"]["api_spec"][0]["response_to_screen_mapping_none_reason"] = "画面に出さない"
    gap["H4"]["validations_frontend"] = [{"field": "確定", "rule": "形式", "applied_when": "API が受けたとき", "kind": "API検査", "message_id": "MSE00001"}]
    assert check_composed_gaps(_units.compose(spec, gap), gap) == [], check_composed_gaps(_units.compose(spec, gap), gap)
    assert _units.check_all(spec, gap) == [], "none_reason・kind=API検査 が分担表・検査で通らない: " + str(_units.check_all(spec, gap))
    comp = _units.compose(spec, good)
    assert comp["api_spec"][0]["description"] == "受注を保存する" and comp["api_spec"][0]["method"] == "POST", "合成で欄が落ちた"
    assert comp["api_spec"][0]["response_items"][0] == {"key": "result", "no": 1, "data_type": "string", "display_name": "結果", "description": "保存の結果"}, "行の合成が違う"
    parts, unknown = _units.split_partials(comp)
    assert "event_processes" in parts["screen_events"] and not unknown, "partial への振り分けが違う"
    assert comp["screen_layout"]["items"][0]["no"] == 1, "合成で items の no を振っていない"
    # 合成後に必須のキーの欠けは、そのキーを持つ単位へ戻す。担当の断片が未着なら照合しない
    lack = copy.deepcopy(good)
    del lack["S1"]["screen_layout"]["items"][0]["item_type"]
    del lack["S2"]["api_spec"][0]["description"]
    out = _units.check_all(spec, lack)
    assert any(p.startswith("[必須]") and p.endswith("差し戻し先 S1") for p in out), f"S1 の欠けを拾わない: {out}"
    assert any(p.startswith("[必須]") and p.endswith("差し戻し先 S2") for p in out), f"S2 の欠けを拾わない: {out}"
    assert not [p for p in _units.check_all(spec, {"H3": good["H3"]}) if p.startswith("[必須]")], "担当が未着でも [必須] を出した"

    # H1 の trigger の項目名が S1 の item_name と食い違えば H1 へ戻す
    typo = copy.deepcopy(good)
    typo["H1"]["events"][1]["trigger"] = "受注入力画面の確認ボタンをクリックする。"
    out = _units.check_all(spec, typo)
    assert any(p.startswith("[項目名]") and p.endswith("差し戻し先 H1") for p in out), f"trigger の項目名の食い違いを拾わない: {out}"
    assert not [p for p in _units.check_all(spec, {"H1": good["H1"]}) if p.startswith("[項目名]")], "S1 が未着でも [項目名] を出した"

    bad = copy.deepcopy(good)
    bad["H3"]["api_spec"][0]["description"] = "勝手に書いた"                    # 範囲外 + 重複
    bad["S2"]["api_spec"][0]["response_items"][0]["key"] = "results"            # 識別子の食い違い
    bad["S2"]["api_spec"][0]["error_patterns"][0]["message_id"] = "MSE09999"   # 参照切れ
    out = _units.check_all(spec, bad)
    kinds = {p[:p.index("]") + 1] for p in out}
    assert {"[範囲外]", "[重複]", "[参照]"} <= kinds, f"検出不足: {out}"
    assert any("差し戻し先 H3" in p for p in out) and any("差し戻し先 S2" in p for p in out), f"差し戻し先が出ない: {out}"
    assert all("S2" in p for p in _units.check_all(spec, bad, only="S2")), "--unit の絞り込みが効かない"
    # H2 が下書きの columns を省けば、欠けた列名つきで H2 へ戻す。全列を書けば出さない
    draft = {"apis": {"save": {"db_operations": [{"id": "db_op_save", "columns": [
        {"alias": "shop_id", "expression": "p.mise_no", "table": "pos", "column": "mise_no"},
        {"alias": "days", "expression": "count(*)", "table": "pos", "column": ""}]}]}}}
    h2 = copy.deepcopy(good["H2"])
    h2["db_operations"][0]["dataset"] = [{"physical_column": "shop_id"}]
    h2["logical_names"] = [{"physical_column": "shop_id"}]
    out = check_h2_columns(h2, draft)
    assert len(out) == 2 and all("H2 に無い: days" in p and p.endswith("差し戻し先 H2") for p in out), out
    h2["db_operations"][0]["dataset"].append({"physical_column": "days"})
    h2["logical_names"].append({"physical_column": "days"})
    assert check_h2_columns(h2, draft) == [], check_h2_columns(h2, draft)
    # 手順書どおり元の列名(mise_no)で書いても通る。同じ元列の別名が複数あるとき、1行にまとめれば足りない別名を挙げる
    draft2 = {"apis": {"save": {"db_operations": [{"id": "db_op_save", "columns": [
        {"alias": "shop_id", "expression": "p.mise_no", "table": "pos", "column": "mise_no"},
        {"alias": "first_date", "expression": "min(p.kai_date)", "table": "pos", "column": "kai_date"},
        {"alias": "last_date", "expression": "max(p.kai_date)", "table": "pos", "column": "kai_date"}]}]}}}
    h2b = copy.deepcopy(good["H2"])
    h2b["db_operations"][0]["dataset"] = [{"physical_column": "mise_no"}, {"physical_column": "kai_date"}]
    h2b["logical_names"] = [{"physical_column": "mise_no"}, {"physical_column": "kai_date"}]
    out = check_h2_columns(h2b, draft2)
    assert len(out) == 1 and "H2 に無い: last_date " in out[0], f"まとめた別名を拾わない: {out}"
    h2b["db_operations"][0]["dataset"].append({"physical_column": "kai_date"})
    assert check_h2_columns(h2b, draft2) == [], check_h2_columns(h2b, draft2)
    # alias_only の列(物理列が無い別名)は、下書きの physical_column に別名が入っていても H2 の alias_name で照合する。
    # H2 は手順書どおり physical_column を空にする。alias_name に無ければ dataset と logical_names の両方で欠けとして出す
    draft_alias = {"apis": {"save": {"db_operations": [{"id": "db_op_save", "columns": [
        {"alias": "shop_name", "kind": "alias_only", "physical_column": "shop_name", "real_column": "", "alias_name": "shop_name", "table": "shops", "column": ""}]}]}}}
    h2a = {"db_operations": [{"id": "db_op_save", "api_endpoint": {"action": "save"},
                              "dataset": [{"physical_column": "", "alias_name": "shop_name"}]}],
           "logical_names": [{"physical_column": "", "alias_name": "shop_name"}]}
    assert check_h2_columns(h2a, draft_alias) == [], check_h2_columns(h2a, draft_alias)
    h2a["db_operations"][0]["dataset"] = []
    h2a["logical_names"] = []
    out = check_h2_columns(h2a, draft_alias)
    assert len(out) == 2 and all("H2 に無い: shop_name" in p for p in out), out
    # R14: 別名の行の書き方は physical_column 空・alias_name つき。書き方の揺れは合成と同じ機械の直しで受ける。
    # (1) logical_names が alias_name を落とした(run13)→ dataset の同じ(物理表, 論理列)から補って通す
    row_a = {"physical_table": "shops", "logical_column": "店舗名称(推定)"}
    h2a["db_operations"][0]["dataset"] = [dict(row_a, physical_column="", alias_name="shop_name")]
    h2a["logical_names"] = [dict(row_a, physical_column="")]
    assert check_h2_columns(h2a, draft_alias) == [], check_h2_columns(h2a, draft_alias)
    assert "alias_name" not in h2a["logical_names"][0], "検査が断片を書き換えた"
    # (2) 別名を physical_column に書いた(古い書き方)→ 別名として数えて通す(verify_vs_source の [別名] に残らない形へ合成が直す)
    h2a["db_operations"][0]["dataset"] = [dict(row_a, physical_column="shop_name")]
    h2a["logical_names"] = [dict(row_a, physical_column="shop_name")]
    assert check_h2_columns(h2a, draft_alias) == [], check_h2_columns(h2a, draft_alias)
    # (3) logical_names の行が alias_name を落とし、dataset にも対応する行が無ければ、欠けとして出す(推測で補わない)
    h2a["db_operations"][0]["dataset"] = [dict(row_a, physical_column="", alias_name="shop_name")]
    h2a["logical_names"] = [{"physical_table": "shops", "logical_column": "別の名前", "physical_column": ""}]
    out = check_h2_columns(h2a, draft_alias)
    assert len(out) == 1 and out[0].startswith("[列の省略] logical_names") and "H2 に無い: shop_name" in out[0], out
    # G29: 実行時に展開される列(expanded:true・column 'f_*')は、H2 が「f_*」の1行でも展開後の2行(f_a・f_b)でも問題0件。接頭辞の行が無ければ省略として出す
    draft_x = {"apis": {"get": {"db_operations": [{"id": "db_op_get", "columns": [
        {"alias": "id", "column": "id", "table": "t"}, {"alias": "f_*", "column": "f_*", "table": "t", "expanded": True}]}]}}}
    for cols_x in (({"physical_column": "id"}, {"physical_column": "f_*"}), ({"physical_column": "id"}, {"physical_column": "f_a"}, {"physical_column": "f_b"})):
        h2x = {"db_operations": [{"id": "db_op_get", "api_endpoint": {"action": "get"}, "dataset": [dict(r) for r in cols_x]}],
               "logical_names": [dict(r) for r in cols_x]}
        assert check_h2_columns(h2x, draft_x) == [], check_h2_columns(h2x, draft_x)
    h2x["db_operations"][0]["dataset"] = [{"physical_column": "id"}]
    assert len(check_h2_columns(h2x, draft_x)) == 1 and "H2 に無い: f_*" in check_h2_columns(h2x, draft_x)[0], check_h2_columns(h2x, draft_x)
    # 下書きの集計・ウィンドウの別名が H2 の aggregate に無ければ ERROR(C4)
    draft3 = {"apis": {"save": {"features": {"aggregates": [{"alias": "total"}], "windows": [{"alias": "nz"}]}}}}
    h2f = {"db_operations": [{"id": "db_op_save", "api_endpoint": {"action": "save"}, "aggregate": [{"alias": "total"}]}]}
    out = check_h2_features(h2f, draft3)
    assert len(out) == 1 and "H2 に無い別名: nz" in out[0] and out[0].endswith("差し戻し先 H2"), out
    h2f["db_operations"][0]["aggregate"].append({"alias": "nz"})
    assert check_h2_features(h2f, draft3) == [], check_h2_features(h2f, draft3)
    # dataset の論理列が logical_names に無ければ WARN、合成で補う
    h2w = {"db_operations": [{"dataset": [{"logical_column": "店番号", "physical_column": "mise_no"}]}], "logical_names": []}
    assert len(check_h2_logical_names(h2w)) == 1, "logical_names の欠けを WARN にしない"
    comp2 = _units.compose(spec, {"H2": h2w})
    assert comp2["logical_names"][0]["physical_column"] == "mise_no" and not _units.missing_logical_names(comp2), "合成で補わない"
    # F2: 下書きの common_errors のうち status が数値のもの(500)だけを各 api_spec の error_patterns へ足す。式の status(400)は足さない。既にある status は足さない
    import tempfile, _config_loader
    with tempfile.TemporaryDirectory() as td:
        Path(td, "x_backend_draft.json").write_text(json.dumps({"common_errors": [
            {"exception": "ValidationError", "errors": [{"code": "getattr(e) or 'v'", "status_code": "getattr(e, 'status', 400) or 400"}]},
            {"exception": "psycopg2.Error", "errors": [{"code_default": "internal_error", "status_code": 500}], "src": [{"file": "h.py", "line_start": 5, "line_end": 6}]},
            {"exception": "Exception", "errors": [{"code_default": "internal_error", "status_code": 500}]}]}), encoding="utf-8")
        old, _config_loader.INTERMEDIATE_DIR = _config_loader.INTERMEDIATE_DIR, Path(td)
        try:
            ce = _units._draft_common_errors()
            comp3 = _units.compose(spec, {"S2": {"api_spec": [{"action": "a", "error_patterns": [{"status_code": 400, "condition": "x"}]},
                                                               {"action": "b", "error_patterns": [{"status_code": 500, "condition": "y"}]}]}}, {})
        finally:
            _config_loader.INTERMEDIATE_DIR = old
    sr = [{"file": "h.py", "line_start": 5, "line_end": 6}]
    # WHY: code は condition に書かず error_code の欄に入れる(B0)。期待値の condition の「。code=」は B0 で消した形
    assert ce == [{"status_code": 500, "condition": "想定外の例外が起きたとき(psycopg2.Error・Exception)", "src": sr, "error_code": "internal_error"}], ce
    pa, pb = (a["error_patterns"] for a in comp3["api_spec"])
    assert [e["status_code"] for e in pa] == [400, 500] and pa[1]["src"] == sr and pb[0]["src"] == sr and len(pb) == 1, (pa, pb)
    assert pa[1]["error_code"] == "internal_error" and "code=" not in pa[1]["condition"], pa[1]
    # 作り手の断片がまだ無い(並行の途中)ときは、識別子の照合をしない
    partial_run = {"S2": good["S2"]}
    assert not [p for p in _units.check_fragments(spec, partial_run) if p.startswith("[参照]")], "作り手が未着でも [参照] を出した"
    # 型文の {key} は、下書きの呼出ごとの展開済みの文面(from・to・shop_id)へ、1呼出1件で置き換える(画面項目名への言い換えはしない)。
    # 展開が取れない型文は穴のまま。参照(error_patterns・validations_frontend・request_params.validation)の ID も付け替える
    out = {"api_spec": [{"request_params": [{"name": "from", "description": "集計開始日", "validation": "日付(MSE00003)"},
                                            {"name": "to", "description": "集計終了日", "validation": "日付(MSE00003)"}],
                         "error_patterns": [{"condition": "集計開始日が不正", "message_id": "MSE00003"},
                                            {"condition": "集計終了日が不正", "message_id": "MSE00003"}]}],
           "validations_frontend": [{"field": "集計終了日", "message_id": "MSE00003"}],
           "messages_backend": [{"message_id": "MSE00003", "message": "{key} は日付で指定してください", "severity": "error"},
                                {"message_id": "MSE00009", "message": "{x} は取れない", "severity": "error"}]}
    _units._expand_messages(out, {"{key} は日付で指定してください": [("MSE00003", "from は日付で指定してください", "from"),
                                                                 ("MSE00004", "to は日付で指定してください", "to")]})
    assert [(m["message_id"], m["message"]) for m in out["messages_backend"]] == [
        ("MSE00003", "from は日付で指定してください"), ("MSE00004", "to は日付で指定してください"), ("MSE00009", "{x} は取れない")], out
    assert [e["message_id"] for e in out["api_spec"][0]["error_patterns"]] == ["MSE00003", "MSE00004"], out
    assert [v["message_id"] for v in out["validations_frontend"]] == ["MSE00004"] and [q["validation"] for q in out["api_spec"][0]["request_params"]] == ["日付(MSE00003)", "日付(MSE00004)"], out
    # 英大文字だけの略語(POS)は、ソースの識別子に同じ形で無ければ物理名としない。同じ形で在れば物理名
    import verify_intermediate as vi
    def phys(src_idents):
        return [m for lv, m in vi.check_description_granularity(
            {"backend_processes": [{"process_id": "BE1", "overview": "POS会計を一覧にする"}]}, {"source_identifiers": src_idents}) if "物理名" in m]
    assert not phys([]) and phys(["POS"]), "略語の物理名判定が違う"
    # 画面項目の例示値は、実行時に決まる値の {名前} の穴を正式に認める(未展開の穴の ERROR にしない)。他の欄の {名前} と 〈 は従来どおり ERROR
    holes = {"screen_layout": {"items": [{"item_name": "総売上", "example": "{金額} 円"}, {"item_name": "件数", "example": "{件数} 点 {金額} 円"}]},
             "events": [{"content": "{金額} を出す"}], "notes": ["〈例〉"]}
    got = [m for lv, m in vi.check_intermediate_strict(holes) if "未展開の穴" in m]
    assert len(got) == 2 and all("screen_layout" not in m for m in got), got
    assert [m for lv, m in vi.check_intermediate_strict({"screen_layout": {"items": [{"example": "〈金額〉 円"}]}}) if "未展開の穴" in m], "example の 〈 は ERROR のまま"
    # W1: src の WARN は合成の後の形で、単位ごとに1行。合成が src を付ける行(events・items)は WARN にしない
    sp = {"units": {"H1": {"owns": ["events"]}, "H4": {"owns": ["calculations"]}, "S3": {"owns": ["event_processes"]}}, "creators": {}}
    src1 = [{"file": "x", "line_start": 1, "line_end": 2}]
    assert check_src_warn({"events": [{"event_code": "EV01", "src": src1}]}, sp) == [], "src が揃った行で WARN を出した"
    assert check_src_warn({"events": [{"event_code": "EV00"}]}, sp) == [], "EV00 を WARN にした"
    out = check_src_warn({"events": [{"event_code": "EV01", "src": src1}],
                          "calculations": [{"name": "額", "src": []}, {"name": "過不足"}]}, sp)
    assert len(out) == 1 and out[0].startswith("[WARN] [出典] H4: calculations 2 件") and out[0].endswith("差し戻し先 H4"), out
    assert check_src_warn({"calculations": [{"name": "額"}]}, sp, {("calculations", "額")}) == [], "skip の行を WARN にした"
    # W1 b): S1 の common_logic の src 無しは ERROR、src ありは通る
    cl = check_cl_src({"S1": {"common_logic": [{"name": "判定"}, {"name": "定数", "src": src1}]}})
    assert len(cl) == 1 and "common_logic[判定]" in cl[0] and cl[0].endswith("差し戻し先 S1"), cl
    # W1 c): message_id 無し・同じ status の行あり = ERROR、message_id 無し・status が一意 = 通す、status 無し = ERROR
    def s2(*rows):
        return {"S2": {"api_spec": [{"action": "a", "error_patterns": list(rows)}]}}
    ok_row = {"condition": "形式が違う", "status_code": 400, "message_id": "MSE00001"}
    out = check_error_rows(s2(ok_row, {"condition": "形式が違う", "status_code": 400}))
    assert len(out) == 1 and "error_patterns[1]" in out[0] and out[0].endswith("差し戻し先 S2"), out
    assert check_error_rows(s2(ok_row, {"condition": "別の status", "status_code": 404})) == [], "status が一意の行を ERROR にした"
    assert len(check_error_rows(s2(ok_row, {"condition": "status 無し"}))) == 1, "status 無しを ERROR にしない"
    assert check_error_rows(s2(ok_row)) == [], "message_id のある行を ERROR にした"
    # i4.k1: 番号の無い 401・404・409 の行は status_code と condition があれば通る(display は有無どちらでも)
    assert check_error_rows(s2(ok_row, {"condition": "未ログイン", "status_code": 401, "display": "ログインしてください"},
                               {"condition": "対象が無い", "status_code": 404}, {"condition": "同時更新", "status_code": 409})) == [], "番号の無い行を ERROR にした"
    assert check_error_rows(s2(ok_row, {"condition": "別の条件", "status_code": 400})) == [], "condition が違う 400 を ERROR にした"
    assert len(check_error_rows(s2({"condition": "", "status_code": 401}))) == 1, "condition 空を ERROR にしない"
    assert len(check_error_rows(s2({"status_code": 401}))) == 1, "condition 無しを ERROR にしない"
    # G32(i6.k1): H3 の default に「なし」「なし(全店)」を書くと ERROR。空文字・'0'・default 無しは通る
    def h3(*defaults):
        return {"H3": {"api_spec": [{"action": "a", "request_params": [{"name": f"p{i}", "default": d} if d is not None else {"name": f"p{i}"}
                                                                       for i, d in enumerate(defaults)]}]}}
    out = check_request_defaults(h3("なし", "なし(全店)"))
    assert len(out) == 2 and out[0].startswith("[既定値] api_spec[a].request_params[p0].default") and out[0].endswith("差し戻し先 H3"), out
    assert check_request_defaults(h3("", "0", "register", None)) == [], "空文字・実際の値・default 無しを ERROR にした"
