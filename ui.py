"""画面で共通して使う、データの読み込み部分。"""
import pandas as pd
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


# ---------- グラフ(縦軸・横軸の数字をカンマ区切りにする) ----------
INT_FORMAT = ",.0f"  # 12,345
PCT_FORMAT = ".1~%"  # 0.1952 -> 19.5%


def _long(wide, x_is_date):
    """横に並んだ表(行=横軸、列=系列)を、altair用の縦長の表に直す。"""
    long = wide.rename_axis("x").reset_index().melt("x", var_name="series", value_name="value")
    if x_is_date:
        long["x"] = pd.to_datetime(long["x"])
    return long


def line_chart(wide, number_format=INT_FORMAT, x_title="", x_is_date=False, y_title=""):
    """折れ線グラフ。縦軸と吹き出しの数字を、number_format(カンマ区切りなど)で表示する。"""
    import altair as alt

    long = _long(wide, x_is_date)
    if x_is_date:
        x = alt.X("x:T", title=x_title or None, axis=alt.Axis(format="%Y-%m-%d"))
        x_tip = alt.Tooltip("x:T", title="日付", format="%Y-%m-%d")
    else:
        x = alt.X("x:Q", title=x_title or None)
        x_tip = alt.Tooltip("x:Q", title=x_title or "x")
    chart = (
        alt.Chart(long)
        .mark_line(point=alt.OverlayMarkDef(size=20))
        .encode(
            x=x,
            y=alt.Y("value:Q", title=y_title or None, axis=alt.Axis(format=number_format)),
            color=alt.Color("series:N", title=None),
            tooltip=[x_tip, alt.Tooltip("series:N", title="系列"), alt.Tooltip("value:Q", title="値", format=number_format)],
        )
        .properties(height=340)
    )
    st.altair_chart(chart)


def bar_chart(wide, number_format=INT_FORMAT, horizontal=False, y_title=""):
    """棒グラフ。行=項目、列=系列。数字をカンマ区切りなどで表示する。"""
    import altair as alt

    long = _long(wide, False).rename(columns={"x": "label"})
    value = alt.Axis(format=number_format)
    tip = [
        alt.Tooltip("label:N", title="項目"),
        alt.Tooltip("series:N", title="系列"),
        alt.Tooltip("value:Q", title="値", format=number_format),
    ]
    multi = long["series"].nunique() > 1
    if horizontal:
        enc = dict(
            y=alt.Y("label:N", sort=None, title=None),
            x=alt.X("value:Q", title=y_title or None, axis=value),
        )
    else:
        enc = dict(
            x=alt.X("label:N", sort=None, title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("value:Q", title=y_title or None, axis=value),
        )
        if multi:
            enc["xOffset"] = "series:N"
    if multi:
        enc["color"] = alt.Color("series:N", title=None)
    chart = alt.Chart(long).mark_bar().encode(tooltip=tip, **enc).properties(height=300)
    st.altair_chart(chart)
