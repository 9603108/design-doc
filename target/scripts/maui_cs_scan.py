#!/usr/bin/env python3
"""MAUI ソースフォルダ配下の *.cs を走査し、設計書作成用の事実を JSON で標準出力する。

目的: 設計書の材料になる「クラス名・メソッド名・UploadThenDownloadAsync の呼出とその第1引数・
PdaProtocol の種別コード定数・DisplayAlert の呼出位置」を、人手で読まずに一覧にする。
理由: 正規表現による近似で足りる範囲に絞り、外部ライブラリを使わない(標準ライブラリのみ)。
接続: 呼出元は設計書生成の作業。入力は MAUI ソースのフォルダ(引数1)。出力は標準出力の JSON。
注意: 正規表現による近似のため、複数行にまたがる宣言や文字列内の語は取りこぼす・誤検出することがある。
"""
import json
import os
import re
import sys

# クラス・構造体・レコード・インターフェース・列挙の宣言名を拾う
CLASS_RE = re.compile(r"\b(class|struct|record|interface|enum)\s+(\w+)")

# メソッド宣言の行頭(修飾子・戻り値の型)の後ろで「名前(」を拾う
METHOD_RE = re.compile(
    r"^\s*(?:(?:public|private|protected|internal|static|async|override|virtual|"
    r"sealed|abstract|new|partial|extern|unsafe)\s+)*(?:[\w<>\[\],?.]+\s+)+(\w+)\s*\("
)

# メソッド名として扱わない制御語・式の語(if(...) などが宣言に見えるのを防ぐ)
NOT_METHOD = {"if", "for", "foreach", "while", "switch", "using", "catch", "lock",
              "return", "else", "new", "nameof", "typeof", "await", "throw"}

# 種別コード定数(const 型 名前 = 値;)
CONST_RE = re.compile(r"\bconst\s+[\w<>\[\]?.]+\s+(\w+)\s*=\s*([^;]+);")

# UploadThenDownloadAsync の呼出。宣言(Task/void の後ろ)は除く
UPLOAD_RE = re.compile(r"\bUploadThenDownloadAsync\s*\(")
UPLOAD_DEF_RE = re.compile(r"\b(Task|void)\s+UploadThenDownloadAsync\s*\(")

# DisplayAlert の呼出位置
ALERT_RE = re.compile(r"\bDisplayAlert\s*\(")

# 走査しないフォルダ(ビルド成果物と管理情報)
SKIP_DIRS = {"bin", "obj", ".git"}

# PdaProtocol の定数だけを集める対象のクラス名
PDA_CLASS = "PdaProtocol"


def first_arg(rest):
    """呼出の括弧の後ろの文字列 rest から、第1引数の生の文字列を返す。深さ0のカンマか閉じ括弧で切る。

    WHY: 引数の中の括弧(例: request.ToSV2PDAString())を数えないと、途中で切れて流れ名の判定がずれる。
    呼出元: scan_file()。呼出先: なし。
    """
    depth = 0
    for k, ch in enumerate(rest):
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return rest[:k].strip()
            depth -= 1
        elif ch == "," and depth == 0:
            return rest[:k].strip()
    return rest.strip()


def scan_file(path, rel):
    """1つの .cs を読み、クラス・メソッド・呼出・定数・ダイアログの一覧を返す。

    呼出元: main(). 呼出先: なし(標準ライブラリのみ)。
    """
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    result = {"path": rel, "classes": [], "methods": [], "uploadThenDownload": [],
              "pdaProtocolConsts": [], "displayAlerts": []}
    # 直前に現れたクラス名。定数がどのクラスの中かの判定に使う
    current_class = None

    for no, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("//"):
            continue

        for m in CLASS_RE.finditer(line):
            current_class = m.group(2)
            result["classes"].append({"name": m.group(2), "kind": m.group(1), "line": no})

        # 文末が ; の行は呼出や代入なので、宣言の判定から外す。ただし式形式の1行宣言(=>)は宣言として拾う
        # WHY: 「await X(); // コメント」は ; で終わらず、宣言に見える。await を戻り値の型と読まない(本体の境界が切れて手順が落ちる)
        if (not line.endswith(";") or "=>" in line) and not re.match(r"(?:await|return|throw|yield|else)\b", line):
            m = METHOD_RE.match(line)
            # 名前の直前が , で <> が閉じていれば、複数行の呼出しの引数(「a, PanelEdits(x),」)なので宣言と数えない
            # WHY: 数えると後続の行がその名前のメソッドに属し、本体の境界が切れる。Dictionary<string, int> は <> が開いたままなので残る
            head = line[:m.start(1)].rstrip() if m else ''
            argument = head.endswith(',') and head.count('<') <= head.count('>')
            if m and not argument and m.group(1) not in NOT_METHOD:
                result["methods"].append({"name": m.group(1), "class": current_class, "line": no})

        if current_class == PDA_CLASS:
            for m in CONST_RE.finditer(line):
                result["pdaProtocolConsts"].append(
                    {"name": m.group(1), "value": m.group(2).strip(), "line": no})

        if not UPLOAD_DEF_RE.search(line):
            m = UPLOAD_RE.search(line)
            if m:
                # 第1引数は、呼出の括弧の後ろから、深さ0のカンマか閉じ括弧までの文字列
                # WHY: 単純に ")" で切ると request.ToSV2PDAString() が途中で切れる(括弧の入れ子を数える)
                result["uploadThenDownload"].append({"line": no, "firstArg": first_arg(line[m.end():])})

        if ALERT_RE.search(line):
            result["displayAlerts"].append({"line": no, "text": line[:200]})

    return result


def main():
    """引数1のフォルダ配下の *.cs を走査し、JSON を標準出力する。

    呼出元: コマンドライン。呼出先: scan_file()。
    """
    if len(sys.argv) != 2:
        print("usage: maui_cs_scan.py <MAUI ソースのフォルダ>", file=sys.stderr)
        sys.exit(2)
    base = sys.argv[1]
    if not os.path.isdir(base):
        print(f"not a directory: {base}", file=sys.stderr)
        sys.exit(2)

    files = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.endswith(".cs"):
                full = os.path.join(dirpath, name)
                rel = os.path.relpath(full, base).replace(os.sep, "/")
                files.append(scan_file(full, rel))

    out = {"root": os.path.abspath(base), "fileCount": len(files), "files": files}
    json.dump(out, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
