"""ソースファイルの文字コードを UTF-8 → cp932 の順に当てて読む共通関数。

目的: 日本語を含む旧ソースが UTF-8 で読めないときに、例外で落とさず読めるようにする。
接続: target/scripts の抽出・組立スクリプトから import して使う。
"""


def read_src_text(path):
    """path のバイト列を UTF-8 として読み、失敗したら cp932 として読んで文字列を返す。

    両方で読めなければ UnicodeDecodeError を上げる。ファイルが無ければ従来どおり OSError を上げる。
    Why: UTF-8 を先に試すのは、既存の多くのソースが UTF-8 のため。
    """
    with open(path, "rb") as f:
        data = f.read()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp932")
