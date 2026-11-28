import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import metrics as M
import ui

st.set_page_config(page_title="前回との比較", layout="wide")
st.title("前回の募集回との比較")

master, ga4, ads, apps = ui.load_or_stop()
as_of = apps["date"].max()  # データの最終日を「現在」とみなす

st.caption(
    "同じ講座の前回の募集回と、募集開始からの経過日数をそろえて比べます。"
    f"{as_of:%Y-%m-%d} 時点。申込数は申込システムの実数です。"
)

# 前回の募集回がある募集回を先頭に出し、新しいものを最初の選択肢にする
start_of = master.set_index("term_id")["recruitment_start"]
labels = {r["term_id"]: f"{r['course_name']} {r['term_name']}({r['term_id']})" for _, r in master.iterrows()}
has_prev = [t for t in master["term_id"] if M.previous_term(master, t) is not None]
others = [t for t in master["term_id"] if t not in has_prev]
options = sorted(has_prev, key=lambda t: start_of[t], reverse=True) + others
term_id = st.selectbox(
    "募集回", options, format_func=lambda t: labels[t] + ("" if t in has_prev else " ― 前回なし")
)

table, s = M.compare_with_previous(master, apps, term_id, as_of)
if table is None:
    st.info(
        "この募集回には、同じ講座の前回の募集回がありません。比較できるのは、"
        + "、".join(labels[t] for t in has_prev)
        + " です。"
    )
    st.stop()

if s["elapsed"] == 0:
    st.info("この募集回はまだ始まっていません。")
    st.stop()


def fmt_pct(x):
    return "—" if pd.isna(x) else f"{x:.1%}"


# ---------- 数字 ----------
better = s["diff"] >= 0
headline = (
    f"募集開始から{s['elapsed']}日目で、前回({s['prev_term_id']})の同じ日数より"
    f"{abs(s['diff']):,.0f}件({fmt_pct(abs(s['diff_rate']))})"
    f"{'多い' if better else '少ない'}です。"
)
(st.success if better else st.warning)(headline)

c = st.columns(4)
c[0].metric(f"申込数({s['elapsed']}日目まで)", f"{s['cur_at']:,.0f}件", f"{s['diff']:+,.0f}件(前回比)")
c[1].metric("前回の同じ日数での申込数", f"{s['prev_at']:,.0f}件")
c[2].metric("達成率", fmt_pct(s["cur_achieve"]), f"{(s['cur_achieve'] - s['prev_achieve']) * 100:+.1f}pt(前回比)")
c[3].metric("前回の同じ日数での達成率", fmt_pct(s["prev_achieve"]))

if s["prev_shorter"]:
    st.caption(
        f"前回の募集期間は{s['prev_total_days']}日で、今回の経過日数より短いため、"
        "前回の最終値と比べています。"
    )
if s["cur_target"] != s["prev_target"]:
    st.caption(
        f"目標が違います(今回 {s['cur_target']:,}件、前回 {s['prev_target']:,}件)。"
        "申込数は件数どおり、達成率は各回の目標に対する割合です。"
    )

# ---------- グラフ ----------
measure = st.radio("グラフの指標", ["累計の申込数", "達成率"], horizontal=True)
cols = ("cur", "prev") if measure == "累計の申込数" else ("cur_rate", "prev_rate")
chart = pd.DataFrame(
    {f"今回({term_id})": table[cols[0]], f"前回({s['prev_term_id']})": table[cols[1]]}
)
chart.index = table["day"]
ui.line_chart(
    chart,
    ui.INT_FORMAT if measure == "累計の申込数" else ui.PCT_FORMAT,
    x_title="募集開始からの経過日数",
)
st.caption(
    f"前回の最終結果: {s['prev_final']:,.0f}件"
    f"(目標 {s['prev_target']:,}件に対して {fmt_pct(s['prev_final_achieve'])})"
)

with st.expander("比べ方(クリックで開く)"):
    st.markdown(
        """
- **前回の募集回** = 同じ講座で、この募集回より前に始まった募集回のうち、いちばん新しいもの。
- **経過日数** = 募集開始日を1日目と数えた日数。募集期間の長さが違っても、日数でそろえて比べます。
- 募集中の場合は、今日までの経過日数で比べます。
- 「目標進捗」画面の判定(遅れ・注意・順調)は、過去の全募集回の平均との比較です。
  この画面は直前の1回との比較なので、見え方が違うことがあります。
"""
    )
