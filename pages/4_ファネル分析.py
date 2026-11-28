import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import metrics as M
import ui

st.set_page_config(page_title="ファネル分析", layout="wide")
st.title("キーイベント別の分析(ファネル)")
st.caption(
    "LP到達 → 申込ボタンのクリック(GA4の form_start) → 本申込(GA4の application_submit)の流れで、"
    "どこで離脱が多いかをチャネル別に比べます。"
)

master, ga4, ads, apps = ui.load_or_stop()
data_start, data_end = ga4["date"].min(), ga4["date"].max()


def fmt_pct(x):
    return "—" if pd.isna(x) else f"{x:.1%}"


def fmt_int(x):
    return "—" if pd.isna(x) else f"{x:,.0f}"


# ---------- 絞り込み ----------
c1, c2, c3 = st.columns([1, 2, 2])
course_name = c1.selectbox("講座", sorted(master["course_name"].unique()))
terms = master[master["course_name"] == course_name].sort_values("recruitment_start")
landing_page, course_id = terms["landing_page"].iloc[0], terms["course_id"].iloc[0]

periods = {
    f"{t['term_id']} 募集期間": (t["recruitment_start"], min(t["recruitment_end"], data_end))
    for _, t in terms.iterrows()
}
periods["全期間"] = (data_start, data_end)
labels = list(periods)
choice = c2.selectbox("期間", labels, index=len(terms) - 1)  # 初期値は最新の募集回
start, end = periods[choice]

all_channels = sorted(ga4["channel"].unique())
channels = c3.multiselect("流入チャネル", all_channels, default=all_channels)
if not channels:
    st.warning("流入チャネルを1つ以上選んでください。")
    st.stop()

g, a = M.select_data(ga4, ads, landing_page, course_id, start, end, channels)
by_channel = M.summarize(g, a, ["channel"])
total = M.with_total(by_channel).iloc[-1]
if total["sessions"] == 0:
    st.info("この条件では、データがありません。")
    st.stop()

# ---------- 1. 全体のファネル ----------
st.subheader("全体のファネル")
stages = M.funnel_stages(total)
view = pd.DataFrame(
    {
        "段階": stages["stage"],
        "件数": stages["count"].map(fmt_int),
        "前の段階からの転換率": stages["step_rate"].map(fmt_pct),
        "LP到達に対する割合": stages["overall_rate"].map(fmt_pct),
        "離脱した件数": stages["lost"].map(fmt_int),
    }
)
left, right = st.columns([3, 2])
left.dataframe(view, hide_index=True)
bars = pd.DataFrame({"件数": stages["count"].to_numpy()}, index=stages["stage"])
with right:
    ui.bar_chart(bars, ui.INT_FORMAT, horizontal=True)

# どの段階で離れているか
step = stages.iloc[1:].sort_values("step_rate").iloc[0]
st.info(
    f"転換率がいちばん低いのは「{step['stage']}」への段階で、前の段階の{fmt_pct(step['step_rate'])}しか進んでいません"
    f"({fmt_int(step['lost'])}件が離脱)。"
)

# ---------- 2. チャネル別の比較 ----------
st.subheader("チャネル別の比較")
table = by_channel.sort_values("cvr_all", ascending=False)
overall = total
rows = pd.DataFrame(
    {
        "チャネル": table["channel"],
        "LP到達": table["sessions"].map(fmt_int),
        "申込ボタンのクリック": table["form_start"].map(fmt_int),
        "本申込": table["submit"].map(fmt_int),
        "CVR①(クリック÷LP到達)": table["cvr1"].map(fmt_pct),
        "CVR②(本申込÷クリック)": table["cvr2"].map(fmt_pct),
        "CVR(通し)": table["cvr_all"].map(fmt_pct),
        "通しCVRの全体との差": (table["cvr_all"] - overall["cvr_all"]).map(
            lambda x: "—" if pd.isna(x) else f"{x * 100:+.2f}pt"
        ),
    }
)
st.dataframe(rows, hide_index=True)
rate_chart = table.set_index("channel")[["cvr1", "cvr2"]].rename(
    columns={"cvr1": M.LABELS["cvr1"], "cvr2": M.LABELS["cvr2"]}
)
ui.bar_chart(rate_chart, ui.PCT_FORMAT)
st.caption(
    "「全体」の値は、チャネルごとの値の平均ではなく、件数を合計してから割った値です。"
    "LP到達が少ないチャネルは、少しの件数の違いで転換率が大きく動きます。"
)

# ---------- 3. 推移 ----------
st.subheader("転換率の推移(チャネル別)")
r1, r2 = st.columns(2)
measure = r1.selectbox("指標", ["cvr1", "cvr2", "cvr_all"], format_func=lambda k: M.LABELS[k])
freq = r2.radio("集計単位", ["週", "日"], horizontal=True)
trend = M.summarize(g, a, ["period", "channel"], freq)
pivot = trend.pivot(index="period", columns="channel", values=measure)
ui.line_chart(pivot, ui.PCT_FORMAT, x_is_date=True)
st.caption("件数が少ない週や日は、転換率が大きくぶれます。傾向は期間全体の表とあわせて見てください。")
