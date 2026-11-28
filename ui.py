"""画面で共通して使う、データの読み込み部分。"""
import streamlit as st

import metrics as M


@st.cache_data
def _load(signature):
    # signature(CSVの更新日時とサイズ)が変わったときだけ、読み込み直す
    data = M.load_data()
    return data, M.validate_data(*data)


def load_with_issues():
    """データとチェック結果を返す。CSVに問題があって読めないときは、説明を出して画面を止める。"""
    problems = M.check_files()
    if problems:
        st.error("データを読み込めません。data フォルダのCSVを確認してください(手順は README にあります)。")
        for p in problems:
            st.write("・" + p)
        st.stop()
    try:
        return _load(M.data_signature())
    except Exception as error:
        st.error("CSVの中身を読み込めませんでした。日付の形式などを確認してください。")
        st.code(str(error))
        st.stop()


def load_or_stop():
    """データを返す。チェックで問題があれば、画面の上に知らせを出す。"""
    data, issues = load_with_issues()
    serious = issues[issues["重要度"].isin(["エラー", "警告"])]
    if not serious.empty:
        st.warning(
            f"データに確認が必要な点が{len(serious)}件あります。"
            "左のメニュー「データ更新」で内容を確認してください。"
        )
    return data
