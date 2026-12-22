"""MAUI 画面項目の型・フォーマット・例示値の根拠を C# から読む。

接続情報: 呼出元 = compose_maui_design.py(main が value_sources を呼び、layout_data が value_spec・valid_example を呼ぶ)。
値を持つ項目 = 入力欄と、実行時の値を表示する欄(Binding のある Label)。見出し・固定文言・ボタンは対象外。
"""
import re
from pathlib import Path

from _maui_design_facts import ENTRY_TYPES, binding_path

# 例示値の日付。WHY: 生成日を使うと作り直すたびに文書が変わるため固定する
SAMPLE_DATE = "2026/12/22"


def value_sources(page, sources):
    """画面の C# と、そこから名前で参照する Services の C# を {パス: 本文} で返す。

    WHY: 日付の整形や入力検査は ViewModel ではなく Services/*Rules.cs にあり、下書きの source_files に入らない。
    """
    texts = {p: Path(p).read_text(encoding="utf-8-sig") for p in sources if str(p).endswith(".cs")}
    services = Path(page).parent.parent / "Services"
    for name in sorted(set(re.findall(r"\b[A-Z]\w+\b", "\n".join(texts.values())))):
        path = services / f"{name}.cs"
        if path.is_file():
            texts[str(path)] = path.read_text(encoding="utf-8-sig")
    return texts


def date_names(texts):
    """TryNormalizeDate に渡る値の元の名前(小文字)。同じメソッド内の代入を遡って集める。"""
    names = set()
    for text in texts.values():
        for call in re.finditer(r"TryNormalizeDate\(ref (\w+)", text):
            heads = list(re.finditer(r"^\s*(?:public|private|internal|protected)[^;=\n]*\(", text[:call.start()], re.M))
            body = text[heads[-1].start() if heads else 0:call.start()]
            found, pairs = {call[1]}, re.findall(r"\b(\w+)\s*=(?![=>])\s*([^;]+);", body)
            while True:
                more = {w for lhs, rhs in pairs if lhs in found for w in re.findall(r"[A-Za-z_]\w*", rhs)} - found
                if not more:
                    break
                found |= more
            names |= {n.lower() for n in found}
    return names


def value_spec(fact, texts, dates):
    """値を持つ項目の (型, フォーマット, 備考の追記)。値を持たない項目は None。根拠の無いフォーマットは「-」。"""
    prop = binding_path(fact["binding"])
    entry = fact["kind"] in ENTRY_TYPES
    if not (entry or fact["kind"] == "Label" and prop):
        return None
    code = "\n".join(texts.values())
    typed = entry and not fact["readonly"]
    if prop and prop.lower() in dates:
        return "date", "yyyy/MM/dd", "8桁・6桁入力の自動変換(yyyy/MM/dd)。" if typed else ""
    options = fact["items_source"]
    if options and re.search(rf"\b{options}\s*=[^;]*\{{\w+\.Code\}}:\{{\w+\.Name\}}", code):
        return "string", "コード:名称", ""
    digits = fact["max_length"] if fact["max_length"].isdigit() else ""
    # floor: の名前付き引数を持つ表示用の関数は、整数化の有無を呼出し側で指定する
    shown = prop and re.search(rf"\b{prop}\s*=\s*\w+\([^;]*\bfloor:\s*(true|false)\)", code)
    if shown or fact["keyboard"] == "Numeric":
        blank = shown and re.search(r"== 0\)\s*\{?\s*return string\.Empty", code)
        # 入力値を decimal で解釈する欄は小数を受け付ける
        parsed = typed and prop and re.search(rf"var (\w+) = {prop}\b[\s\S]*?decimal\.TryParse\(\1\b", code)
        parts = (["小数可"] if parsed else []) + ([f"最大{digits}桁"] if digits else []) + (["0時: 空欄"] if blank else [])
        word = "整数" if shown and shown[1] == "true" else "数値"
        return "number", word + (f"({'、'.join(parts)})" if parts else ""), ""
    if typed:
        name = fact["name"] or ""
        limit = name and re.search(rf"TypedMaxLength\.Apply\({name},\s*(\d+)\)", code)
        if not limit and name and "TypedTextLimit.Apply(" in code:
            limit = re.search(rf"const int {re.sub('Entry$', '', name)}MaxLength\s*=\s*(\d+)", code)
        if limit:
            return "string", f"文字列(キー入力{limit[1]}文字まで)", ""
        if digits:
            return "string", f"文字列({digits}文字まで)", ""
    return "string", "-", ""


def valid_example(value, fmt):
    """例示値(回答)がフォーマット・桁数・制約に合うか。"""
    value = value.strip()
    if not value or len(value) > 40 or re.search(r"[\r\n{}<>\[\]]", value):
        return False
    if fmt.startswith(("整数", "数値")):
        digits = re.search(r"最大(\d+)桁", fmt)
        shape = r"\d+" if fmt.startswith("整数") else r"\d+(\.\d+)?"
        return bool(re.fullmatch(shape, value)) and (not digits or len(value.replace(".", "")) <= int(digits[1]))
    if fmt == "コード:名称":
        return bool(re.fullmatch(r"[^:]+:[^:]+", value))
    limit = re.search(r"(\d+)文字まで", fmt)
    return not limit or len(value) <= int(limit[1])
