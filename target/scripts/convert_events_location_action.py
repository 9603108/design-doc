#!/usr/bin/env python3
# 目的: 中間JSON events[].trigger（例: 「サンプル画面のワークフローステッパー[5]「確定」ボタンをクリックする。」）を
#       解析し、各 event に location（階層配列）と action（動作短文）を追加する。
# 意味合い: 設計書の§5/§7のイベント表で「トリガー1列で長文」を「発生階層列 + アクション列」に分離し、可読性を上げる。
#           ユーザーフィードバック：「サンプル画面 / ワークフローステッパー[5] / 「確定」ボタン」の階層表示を実現
# 接続情報: 入力 = target/intermediate/{機能名}.json の events[].trigger
#           出力 = 同 JSON に events[].location と events[].action を追加（trigger は維持、後方互換）
#           次工程 = generate_docx.js が location/action を読んで §5/§7 表に出力
# 過去経緯: v7 で「明細タブ（[1]〜[3]の各タブ）」が3階層に誤分解 → v8 で丸括弧内の [N]/「の」マスクを追加

import json
import re
import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # G17: python3 -I でも同じフォルダの import を通す
from pathlib import Path

# 2026-10-05 汎用化: 中間 JSON の絶対パス直書きをやめ、機能名から組み立てる。
# 目的: 特定案件の置き場・画面名に依存せず、どの機能の中間 JSON でも処理できるようにする。
# 接続情報: 機能名は第1引数か環境変数 FEATURE_NAME（どちらも無ければ _config_loader 側が SystemExit で止める）。
#           INTERMEDIATE は main() が読み込みと上書き保存の両方に使う。
# 2026-10-09 項目名の「の」対応: get_screen_name / get_areas を追加。
# 目的: parse_trigger が screen_config の screen_name と areas[].area_name を前方一致で先に取り除き、
#       残りの項目名を「の」で割らずに保てるようにする（「売上表の名称リンク」など）。
# 接続情報: どちらも _config_loader の既存アクセサで、FEATURE_NAME を明示で渡す（normalize_screen_terminology.py と同じ流儀）。
from _config_loader import INTERMEDIATE_DIR, get_feature_name_from_argv, get_screen_name, get_areas

# WHY: --selftest は機能名を取らない(argv[1] を機能名にすると画面設定の読込で落ちる)。selftest のときだけ機能名を仮の値にする。
SELFTEST_MODE = "--selftest" in sys.argv
FEATURE_NAME = "selftest" if SELFTEST_MODE else get_feature_name_from_argv()
INTERMEDIATE = INTERMEDIATE_DIR / f"{FEATURE_NAME}.json"

# 末尾の動作動詞句 → action ラベルへの対応表（先に登場するほど優先）
ACTION_PATTERNS = [
    (r'を?(ダブルクリック)する$', 'ダブルクリック'),
    (r'を?クリックする$',           'クリック'),
    (r'を?変更する$',               '変更'),
    (r'を?切替する$',               '切替'),
    (r'からフォーカスを外す$',       'フォーカス外し'),
    (r'を?チェックする$',           'チェック'),
    # WHY: 「押下する」は「押下」の後ろに「する」が付く形なので、「押下」だけでは末尾に合わず action が空になる。
    (r'を?(押す|押下する|押下)$',     '押下'),
    (r'を?スクロールする$',         'スクロール'),
    (r'(初期表示時|画面表示時)$',   '初期表示'),
    (r'を?入力する$',               '入力'),
    (r'を?選択する$',               '選択'),
    (r'を?タップする$',             'タップ'),
    (r'を?ドラッグする$',           'ドラッグ'),
    (r'を?ホバーする$',             'ホバー'),
    (r'を?(リロード|更新|再表示)する$', '更新'),
    (r'を?切り替える$',             '切替'),
    (r'を?(呼び出す|呼出す|呼出)$', '呼出'),
    (r'を?(送信|サブミット)する$',   '送信'),
    (r'を?キャンセルする$',         'キャンセル'),
    (r'を?(削除|消去)する$',         '削除'),
    (r'を?開く$',                   '開く'),
    (r'を?閉じる$',                 '閉じる'),
    # WHY: 上下スワイプの動詞句が表に無いと action が空になり『を上スワイプする』が location に残る。extract_maui_draft.py の下書きの動作語『スワイプ(上)』『スワイプ(下)』と揃える。
    (r'を?上スワイプする$', 'スワイプ(上)'),
    (r'を?下スワイプする$', 'スワイプ(下)'),
    # WHY: 利用者の操作ではなく外からの出来事。SCREEN_ACTIONS に入れないことで画面操作以外に分類する。
    (r'(を?受信する|の?受信時)$', '受信'),
    (r'([がを]?切断される|を?切断する)$', '切断'),
]


def _mask_in_parens(text: str) -> str:
    """丸括弧 `（...）` 内の `[N]` と `の` を一時マスクする。
    意味合い: 「明細タブ（[1]〜[3]の各タブ）」のような括弧内の修飾語が、
              [N]区切りや「の」区切りで誤分解されるのを防ぐ。括弧内は1階層として保持する設計。"""
    def repl(m):
        inner = m.group(0)
        inner = re.sub(r'\[(\d+)\]', r'__BR_\1__', inner)
        inner = inner.replace('の', '__NO__')
        return inner
    return re.sub(r'（[^）]*）', repl, text)


def _unmask(text: str) -> str:
    """_mask_in_parens で施したマスクを元に戻す"""
    text = re.sub(r'__BR_(\d+)__', r'[\1]', text)
    text = text.replace('__NO__', 'の')
    return text


# source_kind 分類用ルール
# 意味合い: 「画面トリガー」(業務担当者が直接操作) と「内部処理」(裏で呼ばれる) を機械的に判定
# 過去経緯: ユーザー要望「§5を5.1画面トリガー/5.2内部処理に分割」 → action と location からヒューリスティック分類
SCREEN_ACTIONS = {
    'クリック', '変更', 'ダブルクリック', '押下', 'フォーカス外し',
    'チェック', 'タップ', '初期表示', '切替', '入力', '選択',
    'ドラッグ', 'ホバー', '開く', '閉じる', 'キャンセル',
    'スワイプ(上)', 'スワイプ(下)',
}
INTERNAL_ACTIONS = {
    '実行', '受信', '切断', '更新', '呼出', '送信', 'サブミット', '削除',
}
INTERNAL_LOC_HINTS = ['DevTools', 'コンソール', '通知', '自動', 'WebSocket', '裏側', '内部', 'ブラウザ']


def classify_source_kind(action: str, location: list, trigger: str = '', content: str = '') -> str:
    """action と location/trigger/content から source_kind ('screen' or 'internal') を自動判定する。
    意味合い: §5.1 画面トリガー（業務担当者の明示操作）と §5.2 内部処理（裏で呼ばれる関数）の分類根拠。
    過去経緯（v15）: location のみ判定では WebSocket受信系（trigger に「WebSocket経由で...通知を受信」と書かれる）が
                     誤って screen に落ちる事例多発 → trigger と content も判定対象に追加。
    フォールバック: 判定不能時は 'screen'（業務担当者が見るデフォルト）"""
    if action in SCREEN_ACTIONS:
        return 'screen'
    if action in INTERNAL_ACTIONS:
        return 'internal'
    # location + trigger + content の全文に対して internal ヒント検索（v15 で範囲拡大）
    full_text = ' '.join((location or []) + [trigger or '', content or ''])
    if any(h in full_text for h in INTERNAL_LOC_HINTS):
        return 'internal'
    return 'screen'


def parse_trigger(trigger: str) -> dict:
    """trigger 文字列を action（動作）と location（階層配列）に分解する。
    意味合い: 「サンプル画面のワークフローステッパー[5]「確定」ボタンをクリックする。」を
              ['サンプル画面', 'ワークフローステッパー[5]', '「確定」ボタン'] + 'クリック' に分解。
    分割規則（2026-10-09 改訂）:
      新規則: screen_config の screen_name（直後の「（…）」は任意）を先頭から前方一致で取り除き、
              続く「の」「で」を区切りとする。次に areas[].area_name のどれかが前方一致すれば（最長一致）
              そのエリア名（直後に [N] があれば結合）を1要素とし、直後の「の」を捨てる。残りは [N] 区切りの
              階層としてだけ分割し、各要素は「の」で割らない（例: ['売上レポート画面', '[22]', '売上表の名称リンク']）。
      従来規則: screen_name が空・前方一致しない・screen_config が無い（FileNotFoundError）ときは、
              非貪欲に「…画面」までを画面名とし、残りを [N] と「の」の両方で分割する。
    接続情報: 出力の location は少なくとも migrate_v17_to_v18.py と normalize_screen_terminology.py が入力に使う。
    フォールバック: 解析できなかった場合、全文を location[0] に入れ、action は空文字。"""
    if not trigger or not isinstance(trigger, str):
        return {"action": "", "location": [], "raw": trigger or ""}

    # 末尾の句点と空白を除去
    s = trigger.rstrip("。 ").strip()
    raw = trigger

    # 1. action 抽出（末尾の動詞句）
    action = ''
    rest = s
    for pat, label in ACTION_PATTERNS:
        m = re.search(pat, s)
        if m:
            action = label
            rest = s[:m.start()].rstrip()
            break

    # 2. 末尾の助詞「を」「で」を除去
    rest = re.sub(r'[をで]$', '', rest).strip()

    parts = []

    # 2026-10-09 項目名の「の」対応: screen_config の screen_name / areas[].area_name を読む。
    # 目的: 画面名とエリア名を前方一致で先に取り除き、残りの項目名を「の」で割らないようにする。
    # 意味合い: screen_config が無い機能では load_screen_config が FileNotFoundError を出す。
    #           新しい設定を要求せず従来どおり動かすための仕様として捕まえ、従来規則（split_no=True）に落とす。
    # 接続情報: get_screen_name / get_areas（_config_loader）。screen_name は trigger 文の先頭の語と同じ字面である前提。
    try:
        screen_name = get_screen_name(FEATURE_NAME)
        area_names = [a.get('area_name', '') for a in get_areas(FEATURE_NAME)]
    except FileNotFoundError:
        screen_name, area_names = '', []
    m_new = re.match('^(' + re.escape(screen_name) + r'(?:（[^）]+）)?)(?:の|で)(.+)$', rest) if screen_name else None
    split_no = m_new is None  # 従来規則のときだけ、項目名を「の」でも割る

    # 3. 画面名（「...画面(...)」）を最初に抽出
    if m_new:
        parts.append(m_new.group(1))
        rest = m_new.group(2)
        # 3b. エリア名の前方一致（最長一致）。直後の [N] は結合して1要素、直後の区切りの「の」は捨てる
        # 2026-10-10 境界つきの前方一致:
        # 目的: 「明細エリア一覧の行追加ボタン」が、エリア名「明細エリア」で途中から切れて「一覧の行追加ボタン」になるのを防ぐ。
        # 意味合い: エリア名の直後が [N]・「の」・文末のいずれかのときだけエリアとみなす。それ以外は項目名の一部として1要素に保つ。
        # 接続情報: 直後の m_area が同じ形（[N] と「の」）で読み進めるので、ここでも同じ形で判定する。
        hits = [a for a in area_names if a and re.match(re.escape(a) + r'(?:\[\d+(?:/\[\d+\])*\])?(?:の|$)', rest)]
        if hits:
            area = max(hits, key=len)
            m_area = re.match(re.escape(area) + r'(\[\d+(?:/\[\d+\])*\])?の?', rest)
            parts.append(area + (m_area.group(1) or ''))
            rest = rest[m_area.end():]
    else:
        m = re.match(r'^(.+?画面(?:（[^）]+）)?)(?:の|で)(.+)$', rest)
        if m:
            parts.append(m.group(1))
            rest = m.group(2)
        elif rest.endswith('画面') or '画面' in rest:
            # 「で」「の」が無くても画面名で終わる場合（初期表示時など）
            parts.append(rest)
            rest = ''

    # 4. 残り部分を [N] 区切りで分解（丸括弧内の [N] と「の」は事前マスクで保護）
    #    例: 「ワークフローステッパー[5]「確定」ボタン」
    #    → ['ワークフローステッパー[5]', '「確定」ボタン']
    #    丸括弧の例: 「明細タブ（[1]〜[3]の各タブ）」 → ['明細タブ（[1]〜[3]の各タブ）']（1階層）
    if rest:
        masked_rest = _mask_in_parens(rest)
        tokens = re.split(r'(\[\d+(?:/\[\d+\])*\])', masked_rest)
        merged = []
        i = 0
        while i < len(tokens):
            tok = tokens[i].strip()
            if not tok:
                i += 1
                continue
            if i + 1 < len(tokens) and tokens[i + 1].startswith('['):
                merged.append(tok + tokens[i + 1])
                i += 2
            else:
                merged.append(tok)
                i += 1

        # 5. 各 merged 要素を「の」で分割（括弧内の「の」はマスク済なので保護される）
        #    2026-10-09: 新規則（split_no=False）では「の」で割らず1要素に保つ（例: 「売上表の名称リンク」）
        for chunk in merged:
            # 2026-10-10 [N] 直後の区切りの「の」:
            # 目的: 「[1]の受注番号」が「[1]」と「の受注番号」に割れるのを防ぐ（新規則は「の」で割らないため、先頭の「の」が残る）。
            # 意味合い: [N] の直後の「の」は階層の区切りなので、先頭の1つだけ捨てる。従来規則（split_no）は split が空要素にするので触らない。
            # 接続情報: 下の末尾クリーンアップは末尾の「の」しか除かないため、ここで先頭を除く。
            if not split_no:
                chunk = re.sub(r'^の', '', chunk, count=1)
            for sub in (chunk.split('の') if split_no else [chunk]):
                sub_unmasked = _unmask(sub).strip()
                if sub_unmasked:
                    parts.append(sub_unmasked)

    # 末尾クリーンアップ（助詞「の」「を」「で」を末尾から除去、「サンプル画面の」→「サンプル画面」）
    parts = [re.sub(r'[をでの]+$', '', p).strip() for p in parts if p.strip()]

    return {
        "action": action,
        "location": parts,
        "raw": raw,
    }


def fill_action(action: str, event_code: str, draft_actions: dict) -> str:
    """trigger から取れた動作語を返し、空なら react 下書きの同じ event_code の動作語で補う。
    WHY: 末尾の動詞句がどの対応表にも合わない操作は trigger から action が空になる。
         下書きは実装のハンドラ(onClick 等)から動作語を取っているので、その語で補う。補えなければ空のまま残す(推測で埋めない)。"""
    return action or draft_actions.get(event_code, "")


def load_draft_actions(feature: str) -> dict:
    """{機能名}_react_draft.json の events[] から event_code → action の対応を作る。下書きが無ければ空。"""
    p = INTERMEDIATE_DIR / f"{feature}_react_draft.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    return {e["event_code"]: e["action"] for e in d.get("events") or []
            if isinstance(e, dict) and e.get("event_code") and e.get("action")}


# 2026-10-14 第14回 R4: 項目名に付いた種別の語を、screen_layout の item_name の字面へ直す。
# WHY: H1 が trigger に「空欄項目も表示のチェックボックス」「空欄項目も表示のチェッ」のように種別の語を付けると、
#      location の末尾要素が item_name「空欄項目も表示」と一致せず、verify_intermediate のルール18が差し戻す。
#      run12・run13 で同じ揺れが毎回出て止まったので、モデルに直させず合成で機械的に直す。
# 意味合い: 直すのは「item_name + (の) + 種別の語（途中で切れたものを含む）」の形だけ。語尾の揺れは字面の問題で、
#           どの項目かはソースと screen_layout が決めている。item_name が1つに決まらなければ直さず、従来どおり差し戻す(推測で選ばない)。
# 接続情報: main() が parse_trigger の後に呼ぶ。trigger の文(H1 の文面)は表示用なので触らない
#           （_units.py の [項目名] 検査は item_name の部分一致で通る）。
ITEM_KIND_WORDS = [
    'チェックボックス', 'チェック', 'ボタン', 'ラジオボタン', 'ラジオ', 'セレクトボックス', 'セレクト',
    'プルダウン', 'ドロップダウン', 'テキストボックス', '入力欄', '入力', '欄',
]


def snap_location_to_item_names(location: list, item_names: set, authority: set) -> list:
    """location の各要素が権威語彙に無く、末尾の種別の語（と「の」）を除くと item_name に一致するなら、item_name の字面にする。
    一致する item_name が1つに決まらない（0件または2件以上）ときは、その要素を直さない。"""
    out = []
    for elem in location:
        if elem in authority or not isinstance(elem, str):
            out.append(elem)
            continue
        hits = set()
        for n in item_names:
            if not elem.startswith(n):
                continue
            rest = elem[len(n):].lstrip('の')
            # 途中で切れた種別の語（「チェッ」など）も、種別の語の前方一致として受ける
            if rest == '' or any(w.startswith(rest) for w in ITEM_KIND_WORDS):
                hits.add(n)
        out.append(next(iter(hits)) if len(hits) == 1 else elem)
    return out


def main():
    if not INTERMEDIATE.exists():
        raise FileNotFoundError(f"中間JSON が見つからない: {INTERMEDIATE}")
    with INTERMEDIATE.open(encoding="utf-8") as f:
        d = json.load(f)

    events = d.get("events", []) or []
    draft_actions = load_draft_actions(FEATURE_NAME)
    converted = 0
    failed = 0
    samples = []

    # R4: screen_layout の語彙（画面名・area_name・item_name）を権威として、種別の語付きの項目名を直す
    sl = d.get("screen_layout") or {}
    item_names = {it.get("item_name") for it in sl.get("items") or [] if it.get("item_name")}
    authority = item_names | {a.get("area_name") for a in sl.get("areas") or [] if a.get("area_name")}
    try:
        authority.add(get_screen_name(FEATURE_NAME))
    except FileNotFoundError:
        pass

    for e in events:
        trigger = e.get("trigger", "")
        result = parse_trigger(trigger)
        result["location"] = snap_location_to_item_names(result["location"], item_names, authority)
        result["action"] = fill_action(result["action"], e.get("event_code", ""), draft_actions)
        e["location"] = result["location"]
        e["action"] = result["action"]
        e["source_kind"] = classify_source_kind(
            result["action"], result["location"],
            trigger=e.get("trigger", ""), content=e.get("content", "")
        )

        if result["location"]:
            converted += 1
        else:
            failed += 1

        if len(samples) < 5:
            samples.append({
                "code": e.get("event_code", ""),
                "trigger": trigger[:60],
                "location": result["location"],
                "action": result["action"],
                "source_kind": e["source_kind"],
            })

    with INTERMEDIATE.open("w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "total_events": len(events),
        "converted": converted,
        "failed": failed,
        "samples": samples,
    }, ensure_ascii=False, indent=2))


def selftest() -> int:
    """動作語(押下する・押す)、下書きからの補い、補えないときの空欄を assert する。終了コード 0=OK / 1=NG。
    WHY: 画面名・エリア名の設定(screen_config)が無くても動くよう、get_screen_name / get_areas を空に差し替えて確かめる。実案件の設定に依らない。"""
    global get_screen_name, get_areas
    saved = (get_screen_name, get_areas)
    get_screen_name = lambda _feature: ""
    get_areas = lambda _feature: []
    try:
        r = parse_trigger("サンプル画面の表示ボタンを押下する。")
        assert r["action"] == "押下" and r["location"][-1] == "表示ボタン", r
        r = parse_trigger("サンプル画面の表示ボタンを押す。")
        assert r["action"] == "押下" and r["location"][-1] == "表示ボタン", r
        assert parse_trigger("サンプル画面の表示ボタンをクリックする。")["action"] == "クリック"
        r = parse_trigger("サンプル画面の一覧の上スワイプを上スワイプする。")
        assert r["action"] == "スワイプ(上)" and r["location"][-1] == "上スワイプ", r
        r = parse_trigger("サンプル画面の一覧の下スワイプを下スワイプする。")
        assert r["action"] == "スワイプ(下)" and r["location"][-1] == "下スワイプ", r
        for trig, act in (("サンプル画面の通知を受信する。", "受信"), ("サンプル画面の通知の受信時。", "受信"),
                          ("サンプル画面の接続が切断される。", "切断"), ("サンプル画面の接続を切断する。", "切断")):
            r = parse_trigger(trig)
            assert r["action"] == act and r["location"][-1] in ("通知", "接続"), r
            assert classify_source_kind(r["action"], r["location"], trigger=trig) != "screen", r
        assert fill_action("", "EV01", {"EV01": "クリック"}) == "クリック"
        assert fill_action("押下", "EV01", {"EV01": "クリック"}) == "押下"
        assert fill_action("", "EV09", {"EV01": "クリック"}) == ""
        # R4: 種別の語（途中で切れたものを含む）付きの項目名は item_name の字面へ直す
        names, auth = {"空欄項目も表示", "表示"}, {"空欄項目も表示", "表示", "サンプル画面"}
        snap = lambda loc: snap_location_to_item_names(loc, names, auth)
        assert snap(["サンプル画面", "空欄項目も表示のチェックボックス"]) == ["サンプル画面", "空欄項目も表示"]
        assert snap(["空欄項目も表示のチェッ"]) == ["空欄項目も表示"]
        assert snap(["空欄項目も表示チェック"]) == ["空欄項目も表示"]
        assert snap(["空欄項目も表示"]) == ["空欄項目も表示"]  # 既に一致なら触らない
        assert snap(["空欄項目も表示のヘルプ"]) == ["空欄項目も表示のヘルプ"]  # 種別の語でない末尾は直さない
        assert snap(["別の項目ボタン"]) == ["別の項目ボタン"]  # 一致なしは直さない(差し戻しへ)
        # 一致が1つに決まらないときは直さない（「金額」+「チ」と「金額チ」の両方が当たる）
        amb = snap_location_to_item_names(["金額チ"], {"金額", "金額チ"}, set())
        assert amb == ["金額チ"], amb
    except AssertionError as e:
        print(f"[selftest NG] {e}")
        return 1
    finally:
        get_screen_name, get_areas = saved
    print("[selftest OK] convert_events_location_action")
    return 0


if __name__ == "__main__":
    if SELFTEST_MODE:
        sys.exit(selftest())
    main()
