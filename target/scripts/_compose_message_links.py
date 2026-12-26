"""error_patterns の message_id と messages の emitted_by_api を、画面に出す文(display)と本文(message)の一致で埋める。

呼出元: _units._run_fillers(out, log) が ORDER 順に fill(out, log) を呼ぶ。ORDER=127(メッセージ ID の振り直し 125 の後、
  取得エラーの例示 130 の前。ID が確定してから結ぶ)。
WHY: 単位は本文と ID を別々に書くので、結びが空のまま残る。一致は前後の空白を除き、{名前} の差し込みは任意の文字とみなす。
  候補が2件以上のときは推測せず WARN にする。既に書かれた値は変えない。
"""
import re
import sys

ORDER = 127


def _pattern(text):
    return re.compile(".+".join(re.escape(p) for p in re.split(r"\{[^{}]*\}", text)), re.DOTALL)


def _same(a, b):
    a, b = str(a or "").strip(), str(b or "").strip()
    return bool(a and b) and bool(_pattern(a).fullmatch(b) or _pattern(b).fullmatch(a))


def fill(out, log):
    """空の message_id を埋め、次に空の emitted_by_api を逆向きに埋める。"""
    messages = [m for k in ("messages", "messages_backend") for m in out.get(k) or [] if isinstance(m, dict)]
    errors = [(api.get("action"), e) for api in out.get("api_spec") or [] if isinstance(api, dict)
              for e in api.get("error_patterns") or [] if isinstance(e, dict)]
    for action, e in errors:
        if e.get("message_id"):
            continue
        # WHY: 「{項目名}が未入力です」のような汎用文も差し込みで当たるので、本文がそのまま一致する行があればそれを採る
        display = str(e.get("display") or "").strip()
        ids = sorted({m["message_id"] for m in messages if m.get("message_id") and display and str(m.get("message") or "").strip() == display})
        ids = ids or sorted({m["message_id"] for m in messages if m.get("message_id") and _same(e.get("display"), m.get("message"))})
        if len(ids) == 1:
            e["message_id"] = ids[0]
        elif ids:
            log.append(f"WARN _compose_message_links: {action} の「{e.get('display')}」は {', '.join(ids)} に当たるので message_id を埋めない")
    for m in messages:
        if m.get("emitted_by_api"):
            continue
        actions = sorted({a for a, e in errors if a and _same(e.get("display"), m.get("message"))})
        if len(actions) == 1:
            m["emitted_by_api"] = actions
        elif actions:
            log.append(f"WARN _compose_message_links: {m.get('message_id')} は {', '.join(actions)} に当たるので emitted_by_api を埋めない")


def _selftest():
    out = {"api_spec": [
        {"action": "save", "error_patterns": [{"display": " 店 A は使えません "}, {"display": "重複"}, {"display": "別の文"}]},
        {"action": "get", "error_patterns": [{"display": "重複"}]}],
        "messages_backend": [
            {"message_id": "MSE00001", "message": "店 {名} は使えません"},
            {"message_id": "MSE00002", "message": "重複"}]}
    log = []
    fill(out, log)
    errs = out["api_spec"][0]["error_patterns"]
    assert [e.get("message_id") for e in errs] == ["MSE00001", "MSE00002", None], errs
    assert out["messages_backend"][0]["emitted_by_api"] == ["save"], out
    assert "emitted_by_api" not in out["messages_backend"][1] and len(log) == 1, log
    two = {"api_spec": [{"action": "a", "error_patterns": [{"display": "同じ"}]}],
           "messages": [{"message_id": "MSE00001", "message": "同じ"}, {"message_id": "MSE00002", "message": "同じ"}]}
    log = []
    fill(two, log)
    assert "message_id" not in two["api_spec"][0]["error_patterns"][0] and len(log) == 1, log
    both = {"api_spec": [{"action": "a", "error_patterns": [{"display": "コードが未入力です"}]}],
            "messages": [{"message_id": "MSE00001", "message": "コードが未入力です"}, {"message_id": "MSE00002", "message": "{項目名}が未入力です"}]}
    fill(both, [])
    assert both["api_spec"][0]["error_patterns"][0]["message_id"] == "MSE00001", both
    print("[selftest OK] _compose_message_links (本文の一致で message_id と emitted_by_api を結ぶ・2件以上は WARN)")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    else:
        print("usage: _compose_message_links.py --selftest (fill は _units._run_fillers から呼ばれる)")
