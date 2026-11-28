import pandas as pd
import streamlit as st

import metrics as M

st.set_page_config(page_title="マーケ数値管理App", layout="wide")
st.title("マーケ数値管理App")
st.caption("講座LPごとの流入チャネル別の数値(開発・検証用のダミーデータ)")


@st.cache_data
def get_data():
    return M.load_data()


master, ga4, ads, apps = get_data()
data_start, data_end = ga4["date"].min(), ga4["date"].max()


# ---------- 表示用の小さな関数 ----------
def fmt_int(x):
    return "—" if pd.isna(x) else f"{x:,.0f}"


def fmt_pct(x):
    return "—" if pd.isna(x) else f"{x:.1%}"


def fmt_yen(x):
    return "—" if pd.isna(x) else f"{x:,.0f}円"


# ---------- 左側の絞り込み ----------
with st.sidebar:
    st.header("絞り込み")

    course_name = st.selectbox("講座", sorted(master["course_name"].unique()))
    terms = master[master["course_name"] == course_name].sort_values("recruitment_start")
    course_id = terms["course_id"].iloc[0]
    landing_page = terms["landing_page"].iloc[0]

    # 期間の選び方: 募集回ごと / 全期間 / 日付を指定
    periods = {}
    for _, t in terms.iterrows():
        label = (
            f"{t['term_id']} 募集期間 "
            f"({t['recruitment_start']:%Y-%m-%d}〜{t['recruitment_end']:%Y-%m-%d})"
        )
        # データは data_end までなので、募集中の回はそこまでで区切る
        periods[label] = (t["recruitment_start"], min(t["recruitment_end"], data_end))
    periods["全期間"] = (data_start, data_end)
    periods["日付を指定"] = None

    labels = list(periods)
    choice = st.selectbox("期間", labels, index=len(terms) - 1)  # 初期値は最新の募集回

    if periods[choice] is None:
        picked = st.date_input(
            "日付の範囲",
            value=(data_start.date(), data_end.date()),
            min_value=data_start.date(),
            max_value=data_end.date(),
        )
        if len(picked) != 2:
            st.info("開始日と終了日の両方を選んでください。")
            st.stop()
        start, end = pd.Timestamp(picked[0]), pd.Timestamp(picked[1])
    else:
        start, end = periods[choice]

    all_channels = sorted(ga4["channel"].unique())
    channels = st.multiselect("流入チャネル", all_channels, default=all_channels)
    if not channels:
        st.warning("流入チャネルを1つ以上選んでください。")
        st.stop()

    freq = st.radio("グラフの集計単位", ["週", "日"], horizontal=True)
    chart_metric = st.selectbox(
        "グラフに表示する指標",
        ["sessions", "form_start", "submit", "cvr1", "cvr2", "cvr_all", "cpa", "cpa_ref"],
        format_func=lambda k: M.LABELS[k],
        index=3,
    )

# ---------- 絞り込んだデータ ----------
g = ga4[
    (ga4["landing_page"] == landing_page)
    & (ga4["date"] >= start)
    & (ga4["date"] <= end)
    & (ga4["channel"].isin(channels))
]
a = ads[
    (ads["course_id"] == course_id)
    & (ads["date"] >= start)
    & (ads["date"] <= end)
    & (ads["channel"].isin(channels))
]
if g.empty:
    st.warning("この条件に当てはまるデータがありません。")
    st.stop()

st.subheader(f"{course_name}  {start:%Y-%m-%d} 〜 {end:%Y-%m-%d}")
if choice in ("全期間", "日付を指定"):
    st.caption("※ 募集期間外は申込フォームが閉じているため、CVRは低く表示されます。")

with st.expander("指標の定義(クリックで開く)"):
    st.markdown(
        """
- **セッション数(LP到達)**: GA4のセッション数
- **CVR①**: 申込フォーム遷移数 ÷ LP到達数
- **CVR②**: 本申込数 ÷ 申込フォーム遷移数
- **CVR(通し)**: 本申込数 ÷ LP到達数
- **CPA(主)**: 広告費 ÷ GA4の**有料チャネル(Paid Search / Paid Social)**の本申込数
- **CPA(参考)**: 広告費 ÷ 広告媒体が報告したコンバージョン数

CVRの本申込数はGA4の数値です。GA4は申込システムの実数より約1割少なく計測されるため、
CPA(主)は実際より約1割高く出ます。目標進捗には、GA4ではなく申込システムの実数を使います。
CPAは広告費がかかるチャネルだけ計算します。
"""
    )

# ---------- 全体の数字 ----------
by_channel = M.summarize(g, a, ["channel"]).sort_values("sessions", ascending=False)
table = M.with_total(by_channel)
tot = table.iloc[-1]

c = st.columns(6)
c[0].metric("セッション数", fmt_int(tot["sessions"]))
c[1].metric("フォーム遷移数", fmt_int(tot["form_start"]))
c[2].metric("本申込数(GA4)", fmt_int(tot["submit"]))
c[3].metric("CVR① (LP→フォーム)", fmt_pct(tot["cvr1"]))
c[4].metric("CVR② (フォーム→本申込)", fmt_pct(tot["cvr2"]))
c[5].metric("CVR(通し)", fmt_pct(tot["cvr_all"]))

c = st.columns(3)
c[0].metric("広告費", fmt_yen(tot["cost"]))
c[1].metric("CPA(主・GA4有料本申込)", fmt_yen(tot["cpa"]))
c[2].metric("CPA(参考・媒体CV)", fmt_yen(tot["cpa_ref"]))

# ---------- 時系列グラフ ----------
st.subheader(f"推移: {M.LABELS[chart_metric]}")
ts = M.summarize(g, a, ["period", "channel"], freq)
wide = ts.pivot(index="period", columns="channel", values=chart_metric)
wide = wide.dropna(axis=1, how="all")
if chart_metric in ("sessions", "form_start", "submit"):
    wide = wide.fillna(0)  # 行がない日・週は「0件」
if chart_metric in M.PERCENT_COLS:
    wide = wide * 100  # 0.2 -> 20(%)
if wide.empty:
    st.info("この指標は、選んだチャネルでは計算できません(CPAは有料チャネルのみ)。")
else:
    wide.index = wide.index.strftime("%Y-%m-%d")  # 横軸を「2026-07-06」の文字にする
    st.line_chart(wide)
    unit = "%" if chart_metric in M.PERCENT_COLS else ("円" if "cpa" in chart_metric else "件")
    st.caption(f"縦軸の単位: {unit}。週は月曜始まりで、期間の端は途中の週を含みます。")

# ---------- チャネル別の表 ----------
st.subheader("流入チャネル別の表")
show = pd.DataFrame(
    {
        "流入チャネル": table["channel"],
        "セッション数": table["sessions"].map(fmt_int),
        "フォーム遷移数": table["form_start"].map(fmt_int),
        "本申込数(GA4)": table["submit"].map(fmt_int),
        "CVR①": table["cvr1"].map(fmt_pct),
        "CVR②": table["cvr2"].map(fmt_pct),
        "CVR(通し)": table["cvr_all"].map(fmt_pct),
        "広告費": table["cost"].map(lambda x: fmt_yen(x) if x else "—"),
        "CPA(主)": table["cpa"].map(fmt_yen),
        "CPA(参考)": table["cpa_ref"].map(fmt_yen),
    }
)
st.dataframe(show, hide_index=True)
