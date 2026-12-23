#!/usr/bin/env python3
"""Compose one MAUI draft using the shared partial merger and an evidence-bound review."""
import argparse
import json
import os
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from _maui_mock_layout import mock_ascii, mock_layout
from _maui_design_facts import (
    ENTRY_TYPES, SELECT_TYPES, alert_messages, binding_path, code_without_comments, processing_facts, ref, xaml_layout,
)
from _maui_logic_facts import called_services, check_sites, issuers
from _maui_common_parts import NOTE as COMMON_NOTE, common_files
from _maui_design_rows import add_exit_rows, add_overview, fill_checks, logic_rows
from _maui_error_facts import Errors
from _maui_flow_facts import Flow, phases
from _maui_nav_facts import carried_items, exit_operation, plain_name, routes, screen_name as page_screen_name, transitions
from _maui_value_facts import SAMPLE_DATE, date_names, valid_example, value_sources, value_spec
from _units import split_partials
from extract_maui_draft import find_methods, method_candidates, vm_sources


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def business_name(value, limit=60):
    return isinstance(value, str) and 0 < len(value.strip()) <= limit and bool(
        re.search(r"[ぁ-んァ-ン一-龯]", value)) and not re.search(r"[\r\n{}<>\[\]]", value)


class Review:
    def __init__(self, fingerprint, dictionary, answers):
        self.fingerprint = fingerprint
        self.dictionary = dictionary
        self.answers = answers
        self.questions = {}

    def decide(self, key, question, evidence, choices=(), fallback="未確定", limit=60, check=None):
        entry = {"question": question, "evidence": evidence, "choices": list(choices)}
        question_id = digest([key, entry])[:20]
        entry.update({"id": question_id, "field": key})
        if question_id in self.questions:
            return self.questions[question_id].get("answer", fallback)
        self.questions[question_id] = entry
        if question_id not in self.answers:
            return fallback
        answer = self.answers[question_id]
        if not (check(answer) if check else answer in choices if choices else business_name(answer, limit)):
            raise ValueError(f"回答の値が不正: {question_id}")
        entry["answer"] = answer.strip()
        return entry["answer"]

    def recall(self, key, evidence):
        """以前の版が「論理名」として尋ねた欄の回答を、残っているときだけ返す(尋ね直さない)。

        WHY: 項目に結べるようになった操作の名称は、今は項目名で足りる。ただし回答済みの欄を黙って捨てると
        「未確認項目以外への回答」で計算が止まるため、回答がある欄だけ確認済みとして登録して使う。
        """
        entry = {"question": "画面や業務で使う論理名", "evidence": evidence, "choices": []}
        if digest([key, entry])[:20] not in self.answers:
            return ""
        return self.decide(key, entry["question"], evidence)

    def name(self, key, term, label, evidence):
        if label:
            return label
        if term and term in self.dictionary:
            return self.dictionary[term]
        return self.decide(key, "画面や業務で使う論理名", evidence, fallback="論理名未定")

    def export(self, directory):
        unknown = self.answers.keys() - self.questions.keys()
        if unknown:
            raise ValueError("未確定項目以外への回答: " + ", ".join(sorted(unknown)))
        pending = [q for q in self.questions.values() if "answer" not in q]
        accepted = {q["id"]: q["answer"] for q in self.questions.values() if "answer" in q}
        write_json(directory / "unresolved.json", {"input_hash": self.fingerprint, "questions": pending})
        write_json(directory / "accepted_answers.json", {"input_hash": self.fingerprint, "answers": accepted})
        return pending


# WHY: 部品の種別だけで論理名が決まる領域(題名の帯・操作キーの帯)は、確認項目にせず機械で決める。
#      根拠の行は領域の src に残す。接続: layout_data の _area_name が引く。
AREA_BY_KIND = {"AppHeader": ("ヘッダエリア", "画面上端題名帯"),
                "AppActionBar": ("操作キーエリア", "画面下端操作キー帯")}
# WHY: 操作キーの帯の項目も、部品の種別だけで論理名が決まるので確認項目にしない(領域名と同じ規則)。根拠の行は項目の src(帯の XAML の行)に残る。
#      題名の帯(AppHeader)は表示する題名が画面ごとに違う(Title の Binding)ので、ここには入れず従来どおり項目名を確かめる。
#      接続: layout_data が項目名を決めるときに引く。
ITEM_NAME_BY_KIND = {"AppActionBar": "操作キー帯"}


def _machine_area_name(members):
    """領域に置く部品の種類から、仮の領域名を機械で決める。一覧があれば明細、入力欄があれば入力項目、操作の部品だけなら操作、それ以外は表示項目。"""
    kinds = {f["kind"] for f in members}
    if kinds & {"CollectionView", "ListView"}:
        return "明細エリア"
    if any(f["kind"] in ENTRY_TYPES and not f["readonly"] for f in members):
        return "入力項目エリア"
    if kinds & {"Button", "ImageButton", "SwipeGestureRecognizer", "TapGestureRecognizer"}:
        return "操作エリア"
    return "表示項目エリア"


def _area_name(number, members, review, used=()):
    """領域の論理名と説明を返す。部品の種別で決まる領域は機械で、それ以外は確認項目(回答が無い間は、部品の種類から付けた仮の領域名)。

    WHY: 仮の領域名が他の領域と重なると、トリガーの表(領域名で振り分ける)が混ざるため、重なったら連番を付ける。
    """
    for kind, (name, description) in AREA_BY_KIND.items():
        part = next((f for f in members if f["kind"] == kind), None)
        # 操作キーの帯は、帯そのものと、帯から展開したキーのボタン(src が帯と同じ)だけで成り立つ領域に限る
        if part and all(f["kind"] == kind or f["src"] == part["src"] for f in members):
            return name, description
    first = members[0]
    fallback = machine = _machine_area_name(members)
    suffix = 2
    while fallback in used:
        fallback, suffix = f"{machine}{suffix}", suffix + 1
    name = review.decide(f"AR{number}.area_name", "画面エリアの論理名",
                         {"src": first["src"], "element": first["name"] or first["kind"]},
                         fallback=fallback)
    return name, name


def _area_key(fact):
    """部品が属するエリアの鍵(一番外側の Grid.Row / Grid.Column)。layout_data のエリア分けと、3.1 の配置図(_maui_mock_layout)が同じ分け方を使う。"""
    return tuple(fact["placement"][0]) if fact["placement"] else ("", "")


# 入力欄の種類から型を決める表。辞書の型は 16_docx出力ハンドオフ §9「データ型」(string / number / boolean / date など)。
# 選択(Picker)は選んだ値が文字列なので string。種別の列にコンボボックスと出る。
DATA_TYPE_BY_KIND = {"Entry": "string", "AppEntry": "string", "Editor": "string", "SearchBar": "string",
                     "Picker": "string", "AppDropDown": "string", "DatePicker": "date", "Switch": "boolean", "CheckBox": "boolean",
                     "Label": "string", "AppHeader": "string", "CollectionView": "array", "ListView": "array"}
# 日付の書式見本(yyyy/MM/dd など)と読める Placeholder
DATE_PICTURE = re.compile(r"[yMd]{1,4}([/.\-][yMd]{1,4}){2}")


def _typing(fact):
    """項目の型・フォーマット・サイズを XAML の事実から決める(根拠が無い欄は「-」)。

    根拠: 部品の種類、Keyboard=Numeric(数値)、MaxLength(サイズ)、DatePicker の Format、Placeholder が日付の書式見本、
    Binding の StringFormat。戻り: (data_type, format, length)。
    """
    kind = fact["kind"]
    data_type = DATA_TYPE_BY_KIND.get(kind, "-")
    fmt = fact["format"] or "-"
    if kind in ENTRY_TYPES and fact["keyboard"] == "Numeric":
        data_type = "number"
    if kind in ENTRY_TYPES and DATE_PICTURE.fullmatch(fact["placeholder"]):
        data_type, fmt = "date", fact["placeholder"]
    if kind == "Label" and fact["format"]:
        data_type = "date" if re.search(r"y{2,4}|HH|mm", fmt) else "number" if re.search(r"[N0#]", fmt) else data_type
    length = fact["max_length"] if fact["max_length"].isdigit() and kind in ENTRY_TYPES else "-"
    return data_type, fmt, length


def _noun(fact):
    return "ボタン" if fact["kind"] in ("Button", "ImageButton") else "入力欄" if fact["kind"] in ENTRY_TYPES and not fact["readonly"] else "表示欄"


def _remark(fact, index, names, facts):
    """備考の文を XAML と Command から確かめられる事実だけで作る(推測しない)。

    動的な振る舞い(押下時・遷移など)は備考に書かない決まり(16_docx出力ハンドオフ §18)。
    「Enter で進む先」は XAML に書かれた移動先の指定を、項目の配置の事実として書く。
    """
    name, kind = names[index], fact["kind"]
    if kind == "AppHeader":
        return "画面上端題名。"
    if kind == "AppActionBar":
        keys = "・".join(f"{key}({label})" for key, label in fact["bar_keys"])
        return "画面下端操作キー帯。" + (f"キー: {keys}。" if keys else "")
    if kind in ("Button", "ImageButton"):
        if re.fullmatch(r"F\d+", fact["name"] or ""):
            return f"操作キー{fact['name']}割当ボタン。" + ("画面タップ不可、キー操作専用。" if fact["tap_disabled"] else "")
        return f"{name}ボタン。"
    if kind == "SwipeGestureRecognizer":
        return f"画面{name}受付領域。" if fact["direction"] in ("Up", "Down") else ""
    if kind == "TapGestureRecognizer":
        return "一覧行タップ受付領域。"
    if kind in ENTRY_TYPES:
        if fact["readonly"]:
            return f"{name}表示欄。読み取り専用。"
        parts = [f"{name}{'選択欄。候補から選択' if kind in SELECT_TYPES else '入力欄'}。"]
        if fact["keyboard"] == "Numeric":
            parts.append("数字キーボード入力。")
        if fact["max_length"].isdigit():
            parts.append(f"最大{fact['max_length']}{'桁' if fact['keyboard'] == 'Numeric' else '文字'}。")
        if fact["readonly_dynamic"]:
            parts.append("状態別読み取り専用化。")
        target = next((i for i, f in enumerate(facts) if fact["next_field"] and f["name"] == fact["next_field"]), None)
        if target is not None and names[target] != "論理名未定":
            parts.append(f"Enter キー: {names[target]}{_noun(facts[target])}へ移動。")
        return "".join(parts)
    if kind == "Label":
        if fact["heading_for"] is not None:
            target = facts[fact["heading_for"]]
            return f"{names[fact['heading_for']]}{_noun(target)}見出し。"
        # 固定文言はその文言を示す。文言が無い(実行時値)なら書くことが無いので空(呼出元で「-」になる)
        return f"固定表示:「{fact['text']}」。" if fact["text"] else ""
    if kind in ("CollectionView", "ListView"):
        return "一覧表示領域。"
    return ""


def _wants_remark_question(fact):
    """動作の補足の確認項目を作る項目: 入力欄(読み取り専用を除く)・ボタン・F キーの帯。見出しだけのラベルには作らない。"""
    return fact["kind"] in ("Button", "ImageButton", "AppActionBar") or (fact["kind"] in ENTRY_TYPES and not fact["readonly"])


def layout_data(facts, review, texts, dates):
    groups = {}
    for fact in facts:
        groups.setdefault(_area_key(fact), []).append(fact)
    areas = {}
    items, initializations, notes = [], [], []
    for group, members in groups.items():
        number = len(areas) + 1
        name, description = _area_name(number, members, review, {a["area_name"] for a in areas.values()})
        areas[group] = {"area_no": f"AR{number}", "area_name": name, "screen_no": str(number),
                        "description": description, "src": members[0]["src"]}
    for fact in facts:
        area = areas[_area_key(fact)]
        number = len(items) + 1
        item_id = f"IT{number}"
        binding = binding_path(fact["binding"])
        evidence = {"src": fact["src"], "binding": fact["binding"], "element": fact["name"] or fact["kind"]}
        name = review.name(item_id + ".item_name", binding or fact["name"],
                           fact["label"] or ITEM_NAME_BY_KIND.get(fact["kind"], ""), evidence)
        active = fact["active"]
        visible = fact["visible"]
        if active == "未確定":
            active = review.decide(item_id + ".active", "初期表示時の活性", evidence, ("活性", "非活性", "条件付き(式)"))
        if visible == "未確定":
            visible = review.decide(item_id + ".visible", "初期表示時の表示", evidence, ("表示", "非表示", "条件付き(式)"))
        if fact["text"]:
            initial = fact["text"]
        elif binding:
            initial = review.decide(item_id + ".initial_value", "初期表示時の値", evidence)
        else:
            initial = "Blank"
        kinds = {"Editor": "TextArea", "Picker": "ComboBox", "AppDropDown": "ComboBox", "DatePicker": "Calendar",
                 "Switch": "Checkbox", "CheckBox": "Checkbox", "Button": "Button",
                 "ImageButton": "Button", "CollectionView": "Grid", "ListView": "Grid",
                 # ジェスチャを受ける領域は、辞書(15_中間JSONスキーマ)の種別のうち Grid を使う(旧の設計書も Grid)
                 "SwipeGestureRecognizer": "Grid", "TapGestureRecognizer": "Grid"}
        kind = kinds.get(fact["kind"], "Input" if fact["kind"] in ENTRY_TYPES else "Label")
        if fact["readonly"] and fact["kind"] in ENTRY_TYPES:
            kind = "Label"
        data_type, fmt, length = _typing(fact)
        # 値を持つ項目だけフォーマットと例示値を付ける。見出し・固定文言・ボタンは「-」
        spec, note, example = value_spec(fact, texts, dates), "", "-"
        if spec:
            if fmt == "-":
                data_type, fmt, note = spec
            example = fact["placeholder"] or fact["text"]
            if data_type == "date" and fmt == "yyyy/MM/dd":
                example = SAMPLE_DATE
            elif not example:
                example = review.decide(item_id + ".example", "項目の例示値(サンプル)", evidence, fallback="-",
                                        check=lambda value, shape=fmt: valid_example(value, shape))
        notes.append(note)
        items.append({
            **evidence, "no": item_id, "item_name": name, "item_type": kind, "area_ref": area["area_no"],
            "screen_no": area["screen_no"], "initial_active": active, "initial_visible": visible,
            "remarks": "", "data_type": data_type, "format": fmt, "length": length,
            "example": example, "binding_name": binding or "",
        })
        initializations.append({"no": item_id, "screen_no": area["screen_no"], "item_name": name,
                                "active": active, "visible": visible, "initial_value": initial, "src": fact["src"]})
    # 備考: 機械で書ける事実の文に、動作の補足(確認項目への回答)を後ろへ足す。見出しだけのラベルには確認項目を作らない。
    # 注意: すべての項目名が決まってから書く(入力欄の「Enter で進む先」が後ろの項目を指すため)
    names = [item["item_name"] for item in items]
    for index, (item, fact) in enumerate(zip(items, facts)):
        text = _remark(fact, index, names, facts) + notes[index]
        if _wants_remark_question(fact):
            answer = review.decide(item["no"] + ".remarks", "項目の動作の補足(備考)", {"src": fact["src"], "binding": fact["binding"], "element": fact["name"] or fact["kind"]}, fallback="")
            if answer:
                text += answer if answer.endswith("。") else answer + "。"
        item["remarks"] = text or "-"
    if not areas:
        areas[("", "")] = {"area_no": "AR1", "area_name": "表示項目エリア", "screen_no": "1", "description": "画面全体"}
    return {"areas": list(areas.values()), "items": items}, initializations


UPLOAD_NO_RESPONSE = "応答なし(送信専用)"


def upload_request_params(draft, sites, review):
    """結果ファイルの送信の要求項目: 先頭行の業務の種類コードと、明細行の各項目。抽出器が読めたときだけ返す(読めないときは空)。

    WHY: 送信の呼出し(sites のファイルと行)と同じ位置の抽出結果(下書きの upload_files)を、場所で照合する。
    項目名は案件設定の maui_approved_names、無ければモデルのプロパティのコメントの日本語。どちらも無い項目は
    名前を作らず「名称記載なし」とする(確認項目にしない。追加の確認を増やさないため)。呼出元: exchange_rows()。
    """
    where = {(os.path.realpath(s["file"]), n) for s in sites for n in range(s["line_start"], s["line_end"] + 1)}
    found = [u for u in draft.get("upload_files", []) if (os.path.realpath(u["file"]), u["line"]) in where]
    contents = {(u["flow"], u["flow_label"], u["model"], tuple((i["field"], i["label"]) for i in u["items"])) for u in found}
    if len(contents) != 1 or not found[0]["items"]:
        return []
    upload = found[0]
    params = []
    if upload["flow"]:
        params.append({"name": "業務種類コード", "location": "body", "description": f"送信ファイル先頭行(値 {upload['flow']})",
                       "source_expression": "PdaProtocol.MessageType." + upload["flow_label"]})
    for item in upload["items"]:
        params.append({"name": review.dictionary.get(item["field"]) or item["label"] or "名称記載なし",
                       "location": "body", "description": f"送信ファイル明細行: 第{item['pos']}項目",
                       "source_expression": item["field"]})
    return params


def exchange_rows(draft, source_paths, layout, review, naming, uploads, unattached_uploads):
    api_spec, db_operations, backends = [], [], {}
    by_binding = {}
    for item in layout["items"]:
        by_binding.setdefault(item["binding_name"], []).append(item)
    for index, operation in enumerate(draft["db_operations"], 1):
        exchange = operation["api_endpoint"]
        action = exchange["action"]
        sites = [s for site in exchange["call_sites"] for s in ref(source_paths[site["file"]], site["line"])]
        name = review.name(f"AP{index}.name", exchange.get("flow_label"), "",
                           {"src": sites, "code": action, "constant": exchange.get("flow_label")})
        req, resp, mappings, destinations = [], [], [], []
        # WHY: 要求・応答ファイルの名前の組み立て(ftp_naming)が読めないと path が空になる。黙って空にせず、どの連携かを指して確認項目にする。
        if not naming.get("request"):
            review.decide(f"AP{index}.file_name", "要求ファイルと応答ファイルの名前の組み立て", {"src": sites})
        for field in exchange["request_fields"]:
            key = field["field"]
            label = review.name(f"AP{index}.request.{field['pos']}", key,
                                "電文種別" if key == "Type" else "",
                                {"src": sites, "field": field})
            req.append({"name": label, "location": "body", "description": f"要求ファイル第{field['pos']}項目",
                        "source_expression": field["source"]})
        for field in exchange["response_fields"]:
            key = f"第{field['pos'] + 1}列"
            label = review.name(f"AP{index}.response.{field['pos']}", None, "",
                                {"src": sites, "field": field})
            resp.append({"key": key, "name": label, "description": label, "display": field["display"]})
            for binding in field["display"]:
                if binding.get("screen") or binding["element"] == "dialog":
                    target_path = source_paths.get(binding.get("screen"))
                    refs = ref(target_path, binding["line"]) if target_path else sites
                    destination = "ダイアログ" if binding["element"] == "dialog" else review.name(
                        f"AP{index}.destination.{field['pos']}.{len(destinations)}", binding.get("path"), "",
                        {"src": refs, "binding": binding})
                    destinations.append({"key": key, "destination": destination, "src": refs})
                    continue
                candidates = by_binding.get(binding.get("path"), [])
                for item in candidates:
                    mappings.append({"api_field_path": key, "item_ref": item["no"],
                                     "screen_no": item["screen_no"], "screen_area_no": item["area_ref"],
                                     "screen_item_name": item["item_name"], "transform": "応答列表示",
                                     "src": item["src"]})
        description = f"ファイル連携実行（連携{index}）"
        api = {"no": f"AP{index}", "method": "FTP", "path": naming.get("path", ""), "action": action,
               "name": name, "description": description, "request_params": req, "response_items": resp,
               "response_to_screen_mapping": mappings, "src": sites}
        if resp and not mappings:
            api["response_to_screen_mapping_none_reason"] = "ソース確認済み反映先: 連携根拠欄に記録"
        api_spec.append(api)
        for operation_type, label in (("WRITE", "要求ファイル書込み"), ("READ", "応答ファイル取得")):
            db_operations.append({"id": f"DB{len(db_operations) + 1}", "operation_type": operation_type,
                                  "dataset_name": label, "src": sites,
                                  "api_endpoint": {"action": action, "trigger_events": exchange["trigger_events"]}})
        backends[action] = {"process_id": f"BE{index}", "name": name, "overview": description,
                            "endpoint": {"method": "FTP", "path": api["path"], "action": action},
                            "request_spec": {"params": req}, "response_spec": {"items": resp},
                            "called_by_front": [], "file_exchange": naming, "response_destinations": destinations,
                            "src": sites,
                            "processing": [{"step_no": "ST1", "kind": "external", "description": "要求ファイル送信・応答ファイル取得"}],
                            "error_patterns_none_reason": "ファイル連携: HTTP 状態コードなし"}
    if uploads or unattached_uploads:
        index = len(api_spec) + 1
        sites = [source for calls in uploads.values() for call in calls for source in call["src"]]
        for source in unattached_uploads:
            if source not in sites:
                sites.append(source)
            review.decide(f"AP{index}.upload.{source['line_start']}", "結果送信を起動する操作",
                          {"src": [source]})
        upload = naming.get("upload", {})
        endpoint = {"method": "FTP", "path": upload.get("path", ""), "action": "result_upload"}
        name = "結果ファイル送信"
        req = upload_request_params(draft, sites, review)
        api_spec.append({"no": f"AP{index}", **endpoint, "name": name,
                         "description": "処理結果ファイル送信", "src": sites,
                         "request_params": req, "response_items": [], "response_to_screen_mapping": []})
        db_operations.append({"id": f"DB{len(db_operations) + 1}", "operation_type": "WRITE", "dataset_name": name,
                              "src": sites, "api_endpoint": {"action": endpoint["action"], "trigger_events": list(uploads)}})
        backends[endpoint["action"]] = {"process_id": f"BE{index}", "name": name,
                                       "overview": "ファイル連携先結果送信", "endpoint": endpoint,
                                       "file_exchange": {**upload, "upload_only": True}, "called_by_front": [],
                                       # WHY: 送信だけの処理(UploadOnlyAsync)は応答ファイルを受け取らない。空欄にせず、応答なしを明記する。
                                       "request_spec": {"params": req},
                                       "response_spec": {"items": [], "none_reason": UPLOAD_NO_RESPONSE},
                                       "processing": [{"step_no": "ST1", "kind": "external", "description": name}],
                                       "error_patterns_none_reason": "ファイル連携: HTTP 状態コードなし",
                                       "src": sites}
    # Services 経由の送受信は1呼出し1行。WHY: ViewModel に FTP 呼出が無いので db_operations(電文の交換)には現れない。
    # ファイル名はソースから読んでいないので、推測せず確認項目にする。既存の連携番号を変えないよう最後に足す。
    for call in draft.get("service_transfers", []):
        if not call["trigger_events"]:
            continue
        index = len(api_spec) + 1
        sites = ref(source_paths[call["file"]], call["line"])
        label = {"download": "ファイル受信", "upload": "ファイル送信", "both": "ファイル送受信"}[call["kind"]]
        name = review.name(f"AP{index}.name", None, "", {"src": sites, "code": call["service"]})
        review.decide(f"AP{index}.file_name", "送受信するファイルの名前", {"src": sites})
        endpoint = {"method": "FTP", "path": "", "action": f"service_transfer_{index}"}
        none_reason = "応答項目なし(" + label + ")"
        api_spec.append({"no": f"AP{index}", **endpoint, "name": name, "description": label, "src": sites,
                         "request_params": [], "response_items": [], "response_to_screen_mapping": []})
        db_operations.append({"id": f"DB{len(db_operations) + 1}",
                              "operation_type": "WRITE" if call["kind"] == "upload" else "READ",
                              "dataset_name": label, "src": sites,
                              "api_endpoint": {"action": endpoint["action"], "trigger_events": call["trigger_events"]}})
        backends[endpoint["action"]] = {"process_id": f"BE{index}", "name": name, "overview": label,
                                        "endpoint": endpoint, "called_by_front": [], "src": sites,
                                        "file_exchange": {"service": label, "src": sites},
                                        "request_spec": {"params": []},
                                        "response_spec": {"items": [], "none_reason": none_reason},
                                        "processing": [{"step_no": "ST1", "kind": "external", "description": label}],
                                        "error_patterns_none_reason": "ファイル連携: HTTP 状態コードなし"}
    return api_spec, db_operations, backends


def add_prompt_messages(messages, prompts, source_paths, review):
    """共通部品(ExitPrompt など)を通して出すメッセージを、6章の行(alert_messages と同じ形)に足す。

    WHY: ViewModel に Show*Async が現れない呼出しは alert_messages が拾わない。文面が読めないものは確認項目にする。
    接続: main() が alert_messages の直後に呼ぶ(下書きの prompt_calls と、alert_messages の unread)。
    """
    by_text = {row["message"]: row for row in messages}
    for call in prompts:
        sites = ref(source_paths[call["file"]], call["line"])
        text = call["text"]
        if not text:
            # WHY: 文面は改行や {名称} を含むので、論理名の検査ではなく空でないことだけを見る。回答があれば6章の行にする
            text = review.decide(f"MS.{call['file']}.{call['line']}", "表示するメッセージの文面", {"src": sites},
                                 fallback=None, check=lambda value: bool(value.strip()))
            if not text:
                continue
        row = by_text.get(text)
        if row is None:
            severity = "error" if "失敗" in text or "エラー" in text else (
                "warning" if re.search(r"てください|て下さい|できません", text) else "info")
            prefix = {"error": "E", "warning": "W", "info": "I"}[severity]
            number = f"MS{prefix}{len(messages) + 1:05d}"
            row = by_text[text] = {"message": text, "severity": severity, "src": [],
                                   "message_id": number, "code": number}
            messages.append(row)
        row["src"].extend(source for source in sites if source not in row["src"])


def ftp_naming(page, hashes):
    services = Path(page).parent.parent / "Services"
    naming = services / "PdaFileNaming.cs"
    settings = services / "PdaIniSettings.cs"
    service = services / "FtpService.cs"
    if not all(p.is_file() for p in (naming, settings, service)):
        return {}
    contents = {}
    for p in (naming, settings, service):
        data = p.read_bytes()
        hashes[str(p.resolve())] = sha256(data).hexdigest()
        contents[p] = data.decode("utf-8-sig")
    result = {}
    matches = [(line, match) for line, text in enumerate(contents[naming].splitlines(), 1)
               if (match := re.search(r'\$"(st_[^"]+)"', text))]
    if (len(matches) == 1 and "CreateRequestFileName(" in contents[service]
            and '"ed_"' in contents[naming] and '"SVRRCV"' in contents[settings]
            and "ReceiveFolder" in contents[service]):
        line, match = matches[0]
        pattern = re.sub(r"\{[^{}]+\}", "*", match[1])
        result = {"request": pattern, "response": "ed_" + pattern[3:],
                  "path": "/SVRRCV/" + pattern, "src": ref(naming, line)}
    uploads = [(line, hit[1]) for line, text in enumerate(contents[naming].splitlines(), 1)
               if (hit := re.search(r'\$"(Up_[^"]+)"', text))]
    if (len(uploads) == 1 and "CreateUploadFileName(" in contents[service]
            and "SendFolder" in contents[service] and '"SVRSND"' in contents[settings]):
        line, raw = uploads[0]
        pattern = re.sub(r"\{[^{}]+\}", "*", raw)
        result["upload"] = {"request": pattern, "path": "/SVRSND/" + pattern, "src": ref(naming, line)}
    return result


def _event_item(event, items, facts):
    """イベントの操作(Command・イベントのハンドラ・F キー)に対応する画面項目を返す。無ければ None。

    WHY: XAML から出たイベントは、要素の Command 名・ハンドラ名で項目と突き合わせる(x:Name が無いスワイプ・行タップも結ぶ)。
    同じハンドラが複数の要素にあるときは、イベントの行より前にある要素のうち一番近いもの。
    F キーのイベントは、キー名(ui_label)を名前に持つボタン。
    """
    source = event["source"]
    if source["file"].endswith(".xaml") and source["handler"]:
        hits = [i for i, f in enumerate(facts) if source["handler"] in f["handlers"]]
        before = [i for i in hits if facts[i]["src"] and facts[i]["src"][0]["line_start"] <= (source["line"] or 0)]
        picked = before[-1] if before else hits[0] if hits else None
        return items[picked] if picked is not None else None
    if re.fullmatch(r"F\d+", event["ui_label"] or ""):
        return next((item for item, f in zip(items, facts)
                     if f["kind"] == "Button" and f["name"] == event["ui_label"]), None)
    return None


def _handler_hit(flow, event):
    """イベントのハンドラのメソッド。同名が複数なら、イベントが書かれたファイルのもの。"""
    handler = event["source"]["handler"]
    for candidate in method_candidates(handler) if handler else ():
        hits = find_methods(flow.units, candidate)
        if hits:
            own = [hit for hit in hits if hit[0]["file"] == event["source"]["file"]]
            return hits[0] if len(hits) == 1 else own[0] if len(own) == 1 else None
    return None


def process_rows(draft, implementation, layout, screen_name, apis, backends, review, source_paths, uploads, facts,
                 flow, errors):
    events, fronts, details, groups = [], [], [], {}
    ops = {api["action"]: api for api in apis}
    captions = {"branch": "条件分岐", "exit": "処理終了",
                "wait": "呼出先完了待ち", "assignment": "値設定", "process": "処理実行"}
    for i, event in enumerate(draft["events"], 1):
        code, action = event["event_code"], event["action"]
        event_id, front_id = f"EV{i}", f"FR{i}"
        source = event["source"]
        event_src = ref(source_paths.get(source["file"], source["file"]), source["line"])
        implementation_row = implementation.get(code, {})
        evidence = {"src": event_src + implementation_row.get("src", []), "handler": source["handler"]}
        legacy_item = next((item for item in layout["items"] if event["ui_label"]
                            and item["element"] == event["ui_label"]), None)
        item = legacy_item or _event_item(event, layout["items"], facts)
        is_initial = code == "EV00"
        group_name = "画面表示時" if is_initial else "画面操作"
        group_kind = "auto" if is_initial else "screen_operation"
        group = groups.setdefault(group_kind, {"kind": group_kind, "category": group_name, "triggers": []})
        area = item["area_ref"] if item else layout["areas"][0]["area_no"]
        label = ""
        if legacy_item:
            label = item["item_name"]
        elif not is_initial:
            literal_key = event["ui_label"] if re.fullmatch(r"F\d+|[.]", event["ui_label"] or "") else ""
            if literal_key:
                label = f"{literal_key}キー"
            elif item:
                # 項目に結べる操作は項目名を使う。以前に「操作の名称」を回答済みなら、その回答を優先する
                label = review.recall(event_id + ".label", evidence) or item["item_name"]
            else:
                label = review.name(event_id + ".label", event["ui_label"], "", evidence)
        # F キーの操作は、項目に結び付いていてもキー番号つきで書く(「F3 キー押下」)
        key_name = re.fullmatch(r"F\d+", event["ui_label"] or "")
        if key_name and action == "F キー押下":
            action = f"{key_name[0]} キー押下"
        area_name = next(a["area_name"] for a in layout["areas"] if a["area_no"] == area)
        # 発生場所の三つ目は、画面項目一覧の項目名の字面のまま書く決まり(verify_intermediate の権威語彙の検査)。
        # 項目に結べない操作(キーだけの操作など)は領域までにする。
        location = [screen_name] if is_initial else [screen_name, area_name] + ([item["item_name"]] if item else [])
        place = item['no'] if item else area
        trigger = f"{screen_name}表示" if is_initial else (
            f"{screen_name}[{place}]: {action}" if key_name else f"{screen_name}[{place}]{label}: {action}")
        overview = review.decide(front_id + ".overview", "この操作の処理の目的(30字以内)",
                                 {**evidence, "operation": "初期表示" if is_initial else f"{event['ui_label'] or action}の操作"}, limit=30)
        events.append({"event_code": code, "trigger": trigger, "action": action, "content": overview,
                       "classification": ("サーバー(ファイル連携)" if code in uploads or event.get("service_transfers")
                                          else event["classification"]),
                       "location": location, "src": event_src})
        trigger_id = f"TR{i}"
        # WHY: §4 の表は、発生場所(location)の二つ目の領域名で領域ごとの表に振り分け、三つ目以降を「項目」列として出す。
        #      location と action が無いとどの領域にも属さず、表が1つも出ない(generate_docx.js sectionTriggerGroups)。
        group["triggers"].append({"trigger_no": trigger_id, "no": trigger_id, "event_ref": event_id,
                                  "area_ref": area, "location": location, "action": "初期表示" if is_initial else action,
                                  "trigger": trigger, "description": trigger, "front_refs": [front_id]})
        if item and not item.get("event_ref"):
            item["event_ref"] = event_id

        def exchange_steps():
            added = []
            for call in draft["exchange_calls"].get(code, []):
                if call["flow"] not in ops:
                    continue
                api = ops[call["flow"]]
                backend = backends[call["flow"]]
                if front_id not in backend["called_by_front"]:
                    backend["called_by_front"].append(front_id)
                source_ref = ref(source_paths[call["file"]], call["line"])
                added.append({"kind": "backend_call", "description": "要求ファイル送信・応答取得",
                              "backend_call": {"backend_ref": backend["process_id"]}, "src": source_ref})
                mappings = api["response_to_screen_mapping"]
                if mappings:
                    added.append({"kind": "response_mapping", "description": "画面項目へ応答反映",
                                  "response_mapping": {"backend_ref": backend["process_id"], "transport": "FTP",
                                                       "mappings": mappings}, "src": source_ref})
            for call in uploads.get(code, []):
                backend = backends["result_upload"]
                if front_id not in backend["called_by_front"]:
                    backend["called_by_front"].append(front_id)
                added.append({"kind": "backend_call", "description": "結果ファイル送信",
                              "backend_call": {"backend_ref": backend["process_id"]}, "src": call["src"]})
            return added

        hit = _handler_hit(flow, event)
        walked = flow.walk(hit) if hit else []
        phases(walked)
        if hit:
            errors.no_data(hit[0]["path"], walked)
        steps, sent = [], False
        for entry in walked:
            prefix = f"【{entry['phase']}】" if entry.get("phase") else ""
            if entry["type"] == "upload":
                added, sent = [] if sent else exchange_steps(), True
                for step in added:
                    if step["kind"] == "backend_call":
                        step["description"] = prefix + step["description"]
                steps.extend(added)
                continue
            if entry["type"] == "fact":
                description = review.decide(f"{front_id}.step.{entry['src'][0]['line_start']}", "処理の業務上の内容",
                                            entry["fact"], fallback=captions[entry["kind"]] + "（詳細未確定）")
            else:
                description = entry.get("text", "")
            step = {"kind": "branch" if entry["kind"] == "branch" else "process",
                    "description": prefix + description, "src": entry["src"]}
            if entry["type"] == "check":
                step["_check"] = (prefix, entry["site"]["message"])
            if entry["type"] == "goto":
                # 2.1 の図に画面を離れる先を描く印(diagram_specs が取り出して消す)
                phase = entry.get("phase")
                step["_leave"] = (f"{phase}:\n" if phase else "") + entry["text"]
            steps.append(step)
        if not sent:
            steps.extend(exchange_steps())
        steps.extend(errors.notes(walked))
        if not steps:
            description = review.decide(front_id + ".details", "操作後に行う処理の内容", evidence)
            steps.append({"kind": "process", "description": description, "src": evidence["src"]})
        for j, step in enumerate(steps, 1):
            step["step_no"] = f"ST{j}"
        details.append({"event_code": code, "details": [], "src": evidence["src"]})
        fronts.append({"process_id": front_id, "name": "初期表示" if is_initial else f"{label}操作",
                       "overview": overview, "area": next(a["area_name"] for a in layout["areas"] if a["area_no"] == area),
                       "called_by_triggers": [{"group_kind": group_kind, "group_category": group_name, "trigger_no": trigger_id}],
                       "steps": steps, "src": evidence["src"]})
    return events, details, fronts, list(groups.values())


def view_model_title(page):
    """ViewModel が Title に入れる固定の文字列(直接の文字列か、Services の文字列定数)。

    日本語のものが1種類だけのときに返し、読めなければ空。実行時にデータで替わる代入(関数の結果など)は数えない。
    """
    view_model = next(iter(vm_sources(os.path.abspath(page), str(Path(os.path.abspath(page)).parent.parent))), None)
    if not view_model:
        return ""
    text = code_without_comments(Path(view_model).read_text(encoding="utf-8-sig"))
    names = set()
    for value in re.findall(r'(?<![\w.])(?:this\.)?Title\s*=(?!=)\s*([^;]+);', text):
        value = value.strip()
        constant = re.fullmatch(r"([A-Z]\w*)\.([A-Z]\w*)", value)
        if constant:
            file = Path(os.path.abspath(page)).parent.parent / "Services" / (constant[1] + ".cs")
            found = file.is_file() and re.search(rf'\bconst\s+string\s+{constant[2]}\s*=\s*("[^"\\]*")\s*;',
                                                 code_without_comments(file.read_text(encoding="utf-8-sig")))
            value = found[1] if found else value
        literal = re.fullmatch(r'"([^"\\{}]+)"', value)
        if literal and business_name(literal[1]):
            names.add(literal[1])
    return names.pop() if len(names) == 1 else ""


def validation_rows(sites, messages, layout, facts, issuer, review):
    """5.3 の行。最大桁数の検査と、エラーメッセージを出して止める検査を、連番で返す。"""
    rows = [{"field": item["item_name"], "rule": f"最大{fact['max_length']}文字", "applied_when": "画面入力時",
             "kind": "入力長", "src": item["src"]}
            for item, fact in zip(layout["items"], facts)
            if fact["max_length"].isdigit() and fact["kind"] in ENTRY_TYPES and not fact["readonly"]]
    ids = {message["message"]: message["message_id"] for message in messages}
    for site in sites:
        if "message" not in site:
            continue
        key = f"VL.{site['owner']}.{site['line']}"
        evidence = {"src": ref(site["file"], site["line"]), "condition": site["condition"], "message": site["message"]}
        when = issuer(site["file"], site["line"])
        rows.append({"field": review.decide(key + ".field", "検査の対象の項目", evidence),
                     "rule": review.decide(key + ".rule", "エラーにする条件", evidence, limit=200),
                     "applied_when": f"{when or '画面操作'}実行時: メッセージ表示・処理中止",
                     "kind": "入力検査", "message_id": ids[site["message"]], "src": evidence["src"]})
    return [{"no": f"VL{number}", **row} for number, row in enumerate(rows, 1)]


def diagram_specs(screen_name, mock, events, fronts, backends):
    """構成図の spec(screen_config の diagrams)を、画面の事実から作る。形は 17_構成図生成.md。

    process_structure: イベント駆動の形。画面表示 -> 初期表示 -> 操作の受付(待ち) -> 操作を対等に並べた枠(2〜3列)。
      操作どうしは結ばず、枠から受付へ戻る。各操作の下に連携先と、画面を離れる先を置く(spec.grid)。
      画面を離れる先は、手順の印 _leave(C# の遷移の呼出しと、離れる確認)があるものだけ描く。
    screen_structure: 画面の配置図(type=screen_mock)。エリアを枠で描き、枠の中に XAML の行・列どおりラベルと入力欄を並べる。素は _maui_mock_layout.mock_layout。
    """
    be_names = {b["process_id"]: b["name"] for b in backends.values()}
    nodes = [{"id": "start", "label": f"{screen_name}表示", "style": "start"}]
    edges, prev, ops = [], "start", []
    leaves = {front["process_id"]: list(dict.fromkeys(
        step.pop("_leave") for step in front["steps"] if "_leave" in step)) for front in fronts}
    side = []
    for event, front in zip(events, fronts):
        if event["event_code"] == "EV00":
            nodes.append({"id": "init", "label": front["name"], "style": "process"})
            edges.append({"from": "start", "to": "init"})
            prev = "init"
            for leave in leaves[front["process_id"]]:
                nodes.append({"id": "init_leave", "label": f"条件該当時:\n{leave}", "style": "end"})
                edges.append({"from": "init", "to": "init_leave"})
                side.append(["init", "init_leave"])
                break
        else:
            ops.append(front)
    cells = []
    if ops:
        nodes.append({"id": "accept", "label": "操作受付（待ち）", "style": "process"})
        edges.append({"from": prev, "to": "accept"})
    for i, front in enumerate(ops, 1):
        nodes.append({"id": f"op{i}", "label": front["name"], "style": "process"})
        edges.append({"from": "accept", "to": f"op{i}"})
        cells.append([f"op{i}"])
        called = next((be_names[s["backend_call"]["backend_ref"]] for s in front["steps"]
                       if s["kind"] == "backend_call" and s["backend_call"]["backend_ref"] in be_names), "")
        if called:
            nodes.append({"id": f"be{i}", "label": called, "style": "data"})
            edges.append({"from": f"op{i}", "to": f"be{i}"})
            cells[-1].append(f"be{i}")
        for j, leave in enumerate(leaves[front["process_id"]], 1):
            nodes.append({"id": f"leave{i}_{j}", "label": leave, "style": "end"})
            edges.append({"from": cells[-1][-1], "to": f"leave{i}_{j}"})
            cells[-1].append(f"leave{i}_{j}")
    columns = 1 if len(ops) == 1 else 2 if len(ops) <= 4 else 3
    grid = {"grid": {"from": "accept", "columns": columns, "cells": cells, "side": side,
                     "return_label": "処理後: 受付へ戻る(画面残留時)"}} if ops else {}
    return {
        "process_structure": {"type": "flowchart", "title": "処理構成図", "doc_section": "§2.1",
                              "embed_size": {"width_px": 600, "height_px": 480},
                              "spec": {"nodes": nodes, "edges": edges, **grid}},
        "screen_structure": {"type": "screen_mock", "title": "画面構成図", "doc_section": "§3.1",
                             "embed_size": {"width_px": 640, "height_px": 480},
                             "spec": {"screen": screen_name, **mock}},
    }


# 「未確定の点」の表示用。確認項目の id(内部用、unresolved.json に残る)は表に出さず、項目番号と項目名つきの文にする。
ITEM_FIELD_TEXT = {"item_name": "論理名", "active": "初期表示時活性", "visible": "初期表示時表示",
                   "initial_value": "初期表示時値", "remarks": "動作補足(備考)", "example": "例示値(サンプル)"}
# 確認項目の質問文は回答の id の材料なので変えない。未確定の点の表に出すときだけ、名詞止めの表記にする
QUESTION_TEXT = {
    "画面や業務で使う論理名": "論理名", "画面の概要の目的": "画面概要: 目的", "画面の概要の使う人": "画面概要: 利用者",
    "画面の概要の使う場面": "画面概要: 利用場面", "画面の概要の前提": "画面概要: 前提", "この画面遷移が起きる条件": "画面遷移条件",
    "遷移先・遷移元の画面の呼び名": "遷移先・遷移元画面名", "画面間で引き継ぐ項目の日本語名": "パラメーター名称",
    "失敗の後に入力した値がどうなるか(送信前に書き換える処理がある)": "失敗後入力値(送信前書き換えあり)",
    "失敗の後に同じ操作をしたとき何が行われるか": "失敗後再操作時動作", "失敗の後に入力した値がどうなるか": "失敗後入力値",
    "失敗の後に同じ操作をやり直せるか": "失敗後再操作可否", "失敗後に送り直すときの注意": "失敗後再送信時注意",
    "該当なしの後に入力した値がどうなるか": "該当なし後入力値", "該当なしの後に同じ操作をやり直せるか": "該当なし後再操作可否",
    "この共通処理は今の画面で効果を持つか(節として出す・注記にする・出さない)": "当画面での効果(節として出す・注記にする・出さない)",
    "節にしない理由": "節対象外理由", "この共通処理の目的(30字以内。名称と同じ文にしない)": "共通処理目的(30字以内、名称と別表現)",
    "計算の名称": "計算名称", "共通処理の名称": "共通処理名称", "計算の式(業務の言葉)": "計算式(業務表現)",
    "共通処理の内容(業務の言葉)": "共通処理内容(業務表現)", "検査の対象の項目": "対象項目", "エラーにする条件": "エラー条件"}


def _screen_label(screen_name):
    """ファイル説明の文頭に置く画面の呼び方。論理名が「〜画面」で終わるときは重ねず、未定なら「この画面」にする。"""
    name = screen_name.removesuffix("画面")
    return "当画面" if name in ("", "論理名未定", "未確定") else f"{name}画面"


def file_rows(page, draft, screen_name, descriptions, review, shared=()):
    """1.1 の表の行(file・kind・path・description)を返す。説明は読者(業務担当者・設計者)がファイルの役割を分かる日本語1文にする。

    WHY: 「画面定義」「画面の実装」のような種類名だけの固定文では、ファイルごとの役割が分からない。
    画面の XAML・code-behind・x:DataType の ViewModel の3種は、画面の論理名から機械で文にする。
    それ以外(基底 ViewModel と Services など)は、案件設定 file_descriptions(ファイル名→日本語1文)から引く。
    辞書に無いファイルは固定文に落とさず、確認項目 FILE.<ファイル名> にして未確定にする(回答は answers.json で取り込む)。
    接続: main が呼ぶ。ViewModel の特定は extract_maui_draft.vm_sources(解析と同じ規則)。
    """
    page = os.path.abspath(page)
    root = Path(page).parent.parent
    label = _screen_label(screen_name)
    view_model = next(iter(vm_sources(page, str(root))), None)
    rows = []
    for file in [*draft["source_files"], *draft.get("related_files", [])]:
        name = Path(file).name
        # 3画面以上が使う共通部品は、別冊「共通部品一覧」に1回だけ書く
        if str(Path(file).resolve()) in shared:
            continue
        if file.endswith(".xaml"):
            text = f"{label}配置定義: 題名帯・入力欄・表示欄・操作キー帯。"
        elif file.endswith(".xaml.cs"):
            text = f"{label}操作(キー入力・入力欄移動)受付、画面処理呼出。"
        elif view_model and Path(file) == Path(view_model):
            text = f"{label}入力値保持、確定等操作処理。"
        elif name in descriptions:
            text = descriptions[name]
        else:
            text = review.decide(f"FILE.{name}", "このファイルの役割(業務担当者向けの日本語1文)", {"src": ref(file, 1)})
        rows.append({"file": name, "kind": "xaml" if file.endswith(".xaml") else "cs",
                     "path": Path(file).relative_to(root).as_posix() if Path(file).is_relative_to(root) else name,
                     "description": text})
    return rows


def review_rows(questions, layout, fronts, events, apis, screen_name):
    """確認項目を『項目・処理』『確認事項』の文にして返す。戻り: {確認項目の id: (target, display)}。

    WHY: 読者には 20桁の id や汎用文(画面や業務で使う論理名など)では、どの項目の何を答えるのかが通らない。
    項目名が未定の項目は、部品の種類(操作キー帯など)で呼ぶ。x:Name などコード上の名前は本文に出さない。
    """
    items = {i["no"]: i for i in layout["items"]}
    areas = {a["area_no"]: a for a in layout["areas"]}
    front = {f["process_id"]: f for f in fronts}
    api = {a["no"]: a for a in apis}
    rows = {}
    for q in questions:
        key = q["field"]
        asked = QUESTION_TEXT.get(q["question"], q["question"])
        target, display = "確認事項", asked
        if key == "screen_name":
            target, display = "画面", "画面論理名"
        elif m := re.fullmatch(r"(IT\d+)\.(\w+)", key):
            item = items.get(m[1], {})
            name = item.get("item_name", "")
            if name == "論理名未定":
                name = {"AppActionBar": "操作キー帯", "AppHeader": "題名"}.get(item.get("element")) or {
                    "Input": "入力欄", "TextArea": "入力欄", "Button": "ボタン", "Grid": "一覧・操作領域"}.get(
                    item.get("item_type"), "表示項目")
            target, display = "画面項目", f"{m[1]} {name}: {ITEM_FIELD_TEXT.get(m[2], asked)}"
        elif m := re.fullmatch(r"(AR\d+)\.area_name", key):
            target, display = "画面エリア", f"{m[1]} {areas.get(m[1], {}).get('area_name', '')}: エリア論理名"
        elif m := re.fullmatch(r"(FR\d+)\.step\.(\d+)", key):
            proc = front.get(m[1], {})
            step = next((s for s in proc.get("steps", []) if s.get("src") and s["src"][0]["line_start"] == int(m[2])), {})
            target, display = "処理の手順", f"{m[1]} {proc.get('name', '')}{' ' + step['step_no'] if step else ''}: 手順内容(業務表現)"
        elif m := re.fullmatch(r"(FR\d+)\.overview", key):
            target, display = "処理の手順", f"{m[1]} {front.get(m[1], {}).get('name', '')}: 処理目的(30字以内)"
        elif key.startswith(("OV.", "NAV.", "EX.")):
            target, display = {"OV": "画面概要", "NAV": "画面遷移", "EX": "異常時動作"}[key.split(".")[0]], asked
        elif m := re.fullmatch(r"CL\.\w+\.\w+\.(effect|reason|summary)", key):
            target, display = "共通ロジック", f"{asked}(根拠処理)"
        elif m := re.fullmatch(r"(FR\d+)\.details", key):
            target, display = "処理の手順", f"{m[1]} {front.get(m[1], {}).get('name', '')}: 操作後処理内容"
        elif m := re.fullmatch(r"EV(\d+)\.label", key):
            target, display = "操作", f"EV{m[1]}: 操作対象名称"
        elif m := re.fullmatch(r"(AP\d+)\.(\w+)(?:\.(\d+))?.*", key):
            what = {"name": "連携名称", "request": f"要求ファイル第{m[3]}項目名称",
                    "response": f"応答ファイル第{int(m[3] or 0) + 1}列名称(参照: {'・'.join(q['evidence'].get('field', {}).get('fields', []))})",
                    "destination": "応答反映先名称",
                    "upload": "結果送信起動操作", "file_name": "要求・応答ファイル名組み立て確認"}.get(m[2], asked)
            target, display = "ファイル連携", f"{m[1]} {api.get(m[1], {}).get('name', '')}: {what}"
        elif m := re.fullmatch(r"FILE\.(.+)", key):
            target, display = "構成ファイル", f"{m[1]}: ファイル役割説明"
        elif m := re.fullmatch(r"(CAL|CL)\.\w+\.\w+\.(name|content)", key):
            target = "計算式" if m[1] == "CAL" else "共通ロジック"
            display = f"{asked}(根拠処理)"
        elif re.fullmatch(r"VL\.\w+\.\d+\.(field|rule)", key):
            target, display = "バリデーション", f"「{q['evidence']['message']}」: {asked}"
        elif key.startswith("MS."):
            target, display = "メッセージ", f"{asked}(根拠処理)"
        elif key.startswith("extraction."):
            # WHY: 抽出器が書いた具体的な理由(どのメソッドのどの呼出しの何が読めないか)をそのまま確認事項にする。
            #      理由が無い旧形式の確認項目だけ従来の文面にする。
            reason = q["evidence"].get("reason", "").removeprefix("ソースで判断できなかった所: ")
            target, display = "ソース解析", reason or "画面操作から追跡不可箇所確認"
        rows[q["id"]] = (target, display)
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=("prepare", "finish"))
    parser.add_argument("page")
    parser.add_argument("directory", type=Path)
    parser.add_argument("feature")
    parser.add_argument("--project-config", type=Path)
    parser.add_argument("--answers", type=Path)
    args = parser.parse_args()
    directory, feature = args.directory, args.feature
    state_file = directory / "maui_merge.json"
    target = directory / f"{feature}.json"
    if args.stage == "finish":
        state = read_json(state_file)
        merged = read_json(target)
        merged.update(state["sections"])
        merged["meta"].update(state["meta"])
        merged["meta"]["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        ids = {}
        for i, event in enumerate(merged["events"], 1):
            code, event_id = event.pop("event_code"), f"EV{i}"
            ids[code] = event_id
            event.update({"no": event_id, "legacy_event_code": code})
        # 合成は common_logic の No を数字に振り直すので、計算式(CA)と同じ形の ID に戻す
        for row in merged.get("common_logic") or []:
            row["no"] = f"CL{row['no']}" if str(row["no"]).isdigit() else row["no"]
        for proc in merged["event_processes"]:
            proc["event_ref"] = ids[proc.pop("event_code")]
        for op in merged["db_operations"]:
            endpoint = op["api_endpoint"]
            endpoint["trigger_events"] = [ids[key] for key in endpoint["trigger_events"]]
        write_json(target, merged)
        return

    draft = read_json(directory / f"{feature}_maui_draft.json")
    implementation, paths = processing_facts(draft)
    title, facts = xaml_layout(args.page)
    hashes = draft["input_hashes"]
    uploads = {}
    for code, method in implementation.items():
        calls = [fact for fact in method["facts"] if re.search(r"\bUploadOnlyAsync\s*\(", fact["statement"])]
        if calls:
            uploads[code] = calls
    attached = {(src["file"], src["line_start"]) for calls in uploads.values()
                for call in calls for src in call["src"]}
    unattached_uploads = []
    for source in draft["source_files"]:
        if not source.endswith(".cs"):
            continue
        lines = code_without_comments(Path(source).read_text(encoding="utf-8-sig")).splitlines()
        for line, text in enumerate(lines, 1):
            if (source, line) not in attached and re.search(r"^\s*await\s+[\w.]+\.UploadOnlyAsync\s*\(", text):
                unattached_uploads.extend(ref(source, line))
    naming = ftp_naming(args.page, hashes) if draft["db_operations"] or uploads or unattached_uploads else {}
    services = called_services(draft["source_files"], args.page, hashes)
    sites = check_sites(draft["source_files"], services)
    unread = []
    messages = alert_messages(draft["source_files"], args.page, hashes, sites, unread)
    project_config_bytes = args.project_config.read_bytes() if args.project_config else b"{}"
    project = json.loads(project_config_bytes)
    dictionary = project.get("maui_approved_names", {})
    if not isinstance(dictionary, dict) or any(not business_name(value) for value in dictionary.values()):
        raise ValueError("maui_approved_names の値には日本語の論理名が必要")
    descriptions = project.get("file_descriptions", {})
    if not isinstance(descriptions, dict) or any(not business_name(value) for value in descriptions.values()):
        raise ValueError("file_descriptions の値には日本語の説明が必要")
    # WHY: 画面番号は確認項目の入力でないので指紋に含めない(番号を足しただけで既存の回答が無効にならないようにする)。
    #      番号を除いた形は、番号を足す前の設定ファイル(字下げ2・末尾改行)と同じバイト列になる。番号が無い案件は生バイトのまま。
    hashed_bytes = project_config_bytes
    if "maui_screen_numbers" in project:
        rest = {key: value for key, value in project.items() if key != "maui_screen_numbers"}
        hashed_bytes = (json.dumps(rest, ensure_ascii=False, indent=2) + "\n").encode()
    fingerprint = digest({"inputs": hashes, "project_config": sha256(hashed_bytes).hexdigest()})
    approved = read_json(args.answers) if args.answers else {"input_hash": fingerprint, "answers": {}}
    if (not isinstance(approved, dict) or set(approved) != {"input_hash", "answers"}
            or approved["input_hash"] != fingerprint or not isinstance(approved["answers"], dict)
            or any(not isinstance(value, str) for value in approved["answers"].values())):
        raise ValueError("回答の形式または入力ハッシュが一致しない")
    review = Review(fingerprint, dictionary, approved["answers"])
    # WHY: 確認項目の id に置き場の絶対パスを含めないよう、unread はファイル名を鍵にする
    unread_paths = {Path(call["file"]).name: call["file"] for call in unread}
    add_prompt_messages(messages, draft.get("prompt_calls", []) + [
        {**call, "file": Path(call["file"]).name} for call in unread], {**paths, **unread_paths}, review)
    screen_name = plain_name(review.name("screen_name", Path(args.page).stem, title or view_model_title(args.page),
                                         {"src": ref(args.page, 1)}))
    texts = value_sources(args.page, draft["source_files"])
    layout, initialization = layout_data(facts, review, texts, date_names(texts))
    # 3.1 の配置図。ASCII は図の PNG が作れなかったときだけ docx に出る代替
    mock = mock_layout(args.page, layout, {_area_key(f): i["area_ref"] for f, i in zip(facts, layout["items"])})
    layout["diagram_ascii"] = mock_ascii(mock)
    apis, db_ops, backends = exchange_rows(draft, paths, layout, review, naming, uploads, unattached_uploads)
    errors = Errors(Path(args.page).parent.parent, review)
    root = Path(args.page).parent.parent

    def screen_of_route(route):
        page_class = routes(root).get(route, "")
        return (page_screen_name(root / "Views" / (page_class + ".xaml"), project) if page_class else "") or "次画面"

    downloads = any("UploadThenDownloadAsync(" in Path(s).read_text(encoding="utf-8-sig")
                    for s in draft["source_files"] if s.endswith(".cs"))
    flow = Flow(draft["source_files"], args.page, sites, screen_of_route,
                lambda path, line, block: errors.describe(path, line, block, downloads))
    errors.flow = flow
    events, details, fronts, groups = process_rows(
        draft, implementation, layout, screen_name, apis, backends, review, paths, uploads, facts, flow, errors)
    # 発行元: 画面の操作の名前。初期表示から呼ぶ処理は「初期表示」
    event_names = {event["event_code"]: front["name"] for event, front in zip(events, fronts)}
    issuer = issuers(draft["source_files"], implementation, event_names)
    for message in messages:
        names = dict.fromkeys(name for source in message["src"] if source["file"].endswith(".cs")
                              for name in issuer(source["file"], source["line_start"]).split("・") if name)
        message["issued_by"] = list(names)
    validations = validation_rows(sites, messages, layout, facts, issuer, review)
    fill_checks(fronts, details, validations)
    operation = exit_operation(args.page, draft["source_files"], flow)
    if operation:
        add_exit_rows(operation, screen_name, layout, events, details, fronts, groups)
    calculations, common_logic, excluded = logic_rows(services, review, draft["source_files"], issuer, fronts)
    navigation = {"transitions": transitions(args.page, draft["source_files"], project, review),
                  "items": carried_items(args.page, draft["source_files"], review)}
    overview = add_overview(review, args.page, screen_name, events, fronts)
    history = project.get("revision_history") or []
    if not isinstance(history, list) or any(not isinstance(row, dict) for row in history):
        raise ValueError("revision_history は {版・日付・作成者・変更内容} の配列にする")
    for i, unknown in enumerate(draft["unresolved"], 1):
        review.decide(f"extraction.{i}", "未確定の操作または連携を確認する", {**unknown,
                      "src": ref(paths.get(unknown["file"], unknown["file"]), unknown["line"])})
    shared = common_files(Path(args.page).parent)
    frontend_files = file_rows(args.page, draft, screen_name, descriptions, review, shared)
    pending = review.export(directory)
    shown = review_rows(pending, layout, fronts, events, apis, screen_name)
    parts, unknown = split_partials({"screen_layout": layout, "events": events, "event_processes": details,
                                     "validations_frontend": validations, "messages_backend": messages,
                                     "calculations": calculations, "common_logic": common_logic,
                                     "api_spec": apis, "db_operations": db_ops})
    if unknown:
        raise ValueError(f"共通 partial に所属しない欄: {unknown}")
    for key, value in parts.items():
        write_json(directory / f"_partial_{key}.json", value)
    write_json(directory / f"{feature}_screen_config.json", {
        "feature_name": feature, "screen_name": screen_name, "source_files": draft["source_files"],
        "source_html_path": "", "project_root": str(Path(args.page).parent.parent),
        "diagrams": diagram_specs(screen_name, mock, events, fronts, backends),
    })
    write_json(directory / f"{feature}_project_config.json", project)
    write_json(state_file, {
        # WHY: 1.1 の表は kind を種別、path をパスとして出す(generate_docx.js の §1.1)。絶対パスは端末ごとに違い
        #      読者に意味が無いので、MAUI のソースの最上位(Views の1つ上)からの相対パスで出す。最上位の外にあるファイルは名前だけにする。
        # WHY: 画面が使う Services のファイル(extract_maui_draft が related_files に集める)も file_rows が並べる。解析の入力ではないので入力ハッシュには入れない。
        "meta": {"frontend_files": frontend_files,
                 "screen_name": screen_name, "source_kind": "maui",
                 **({"common_parts_note": COMMON_NOTE} if shared else {})},
        "sections": {**({} if validations else {"validations_none_reason": "最大桁数指定・エラー中止検査: ソースに記述なし"}),
                     **({} if messages else {"messages_none_reason": "画面固定文面: ソースに記述なし"}),
                     "initialization": {"overview": events[0]["content"], "items": initialization},
                     "trigger_groups": groups, "front_processes": fronts, "backend_processes": list(backends.values()),
                     "maui_overview": overview, "maui_revision_history": history,
                     "maui_navigation": navigation, "maui_errors": errors.table,
                     "maui_excluded_common_logic": excluded,
                     "maui_review": {"pending": [{"id": q["id"], "question": q["question"],
                                                  "target": shown[q["id"]][0], "display": shown[q["id"]][1],
                                                  "src": q["evidence"].get("src", [])} for q in pending],
                                     "accepted": [{"question": q["question"], "answer": q["answer"],
                                                   "src": q["evidence"].get("src", [])}
                                                  for q in review.questions.values() if "answer" in q],
                                     "input_hash": fingerprint, "input_hashes": hashes,
                                     "extractor_unresolved": len(draft["unresolved"])}},
    })


if __name__ == "__main__":
    main()
