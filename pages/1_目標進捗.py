import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import metrics as M

st.set_page_config(page_title="目標進捗", layout="wide")
st.title("目標進捗・ギャップ")


@st.cache_data
def get_data():
    return M.load_data()


master, ga4, ads, apps = get_data()
as_of = apps["date"].max()  # データの最終日を「現在」とみなす
prog = M.goal_progress(master, apps, as_of)

st.caption(
    f"{as_of:%Y-%m-%d} 時点。申込数は、申込システムの実数(GA4ではありません)を使っています。"
)


def fmt_pct(x):
    return "—" if pd.isna(x) else f"{x:.1%}"


def fmt_num(x, unit=""):
    return "—" if pd.isna(x) else f"{x:,.0f}{unit}"


def fmt_pt(x):
    return "—" if pd.isna(x) else f"{x * 100:+.1f}pt"


ICON = {"遅れ": "🔴", "注意": "🟡", "順調": "🟢", "達成": "🟢", "未達": "🟠", "募集前": "⚪"}

# ---------- 募集中の講座(遅れているものを上に) ----------
st.subheader("募集中の講座")
ongoing = prog[prog["status"] == "募集中"].sort_values("gap")
if ongoing.empty:
    st.info("現在、募集中の講座はありません。")

for _, r in ongoing.iterrows():
    with st.container(border=True):
        message = (
            f"{ICON[r['judgement']]} {r['course_name']}({r['term_id']})  "
            f"判定: {r['judgement']}  ペース差 {fmt_pt(r['gap'])}"
        )
        if r["judgement"] == "遅れ":
            st.error(message)
        elif r["judgement"] == "注意":
            st.warning(message)
        else:
            st.success(message)

        c = st.columns(4)
        c[0].metric("達成率(実績 ÷ 目標)", fmt_pct(r["achieve"]))
        c[1].metric("標準達成率(過去の平均ならこの時点で)", fmt_pct(r["expected"]))
        c[2].metric("実績 / 目標", f"{r['actual']:,} / {r['target']:,}")
        c[3].metric("締切まで", f"{r['remaining_days']}日")

        st.progress(min(float(r["achieve"]), 1.0))
        st.caption(
            f"目標に届くには、これから1日あたり約{fmt_num(r['required_per_day'])}件の申込が必要です"
            f"(これまでの平均は1日あたり約{fmt_num(r['current_per_day'])}件)。"
        )

# ---------- 全募集回の一覧 ----------
st.subheader("全募集回の一覧")
ongoing_part = prog[prog["status"] != "終了"].sort_values("gap")
ended_part = prog[prog["status"] == "終了"].sort_values("end", ascending=False)
ordered = pd.concat([ongoing_part, ended_part])

table = pd.DataFrame(
    {
        "判定": ordered["judgement"].map(lambda j: f"{ICON[j]} {j}"),
        "講座": ordered["course_name"],
        "募集回": ordered["term_id"],
        "状態": ordered["status"],
        "募集期間": ordered.apply(lambda r: f"{r['start']:%Y-%m-%d}〜{r['end']:%Y-%m-%d}", axis=1),
        "目標": ordered["target"].map(fmt_num),
        "実績": ordered["actual"].map(fmt_num),
        "達成率": ordered["achieve"].map(fmt_pct),
        "経過率": ordered["elapsed_rate"].map(fmt_pct),
        "標準達成率": ordered["expected"].map(fmt_pct),
        "ペース差": ordered["gap"].map(fmt_pt),
        "1日あたり(これまで)": ordered["current_per_day"].map(fmt_num),
        "1日あたり(必要)": ordered["required_per_day"].map(fmt_num),
    }
)
st.dataframe(table, hide_index=True)

with st.expander("判定の基準と根拠(クリックで開く)"):
    st.markdown(
        f"""
- **達成率** = 現在までの申込数(実数) ÷ 目標申込数
- **経過率** = 募集開始からの経過日数 ÷ 募集期間の日数
- **標準達成率** = 過去の終了した募集回(5回)の平均的な進み方で、
  その経過率の時点なら達成しているはずの割合(過去の募集回が目標どおりに終わったと仮定)
- **ペース差** = 達成率 − 標準達成率(マイナスなら、標準より遅れている)
- **募集中の判定**: ペース差が **{M.ALERT_GAP * 100:.0f}pt以下 → 🔴遅れ**、
  **{M.WARN_GAP * 100:.0f}pt以下 → 🟡注意**、それより良ければ 🟢順調
- **終了した募集回の判定**: 達成率が100%以上なら 🟢達成、満たなければ 🟠未達
- **1日あたり(必要)** = 残りの目標申込数 ÷ 締切までの残り日数
  (締切直前は申込が増えるため、現実には終盤にかけて1日あたりの申込が増えます)

**標準の進み方を使う根拠**: 過去5回の募集回は、毎回ほぼ同じ形で申込を積み上げていました
(回ごとのずれは±2pt程度)。ただしその形は直線ではなく、締切直前に申込が集中します。
経過率が70%の時点で、累計は最終申込数の約63%にとどまります。経過率そのものを基準にすると、
順調な募集回でも終盤は「遅れ」と判定されてしまいます(過去5回の途中118か所のうち、
直線基準では32か所、標準の進み方を基準にすると4か所が「注意」以下でした)。

**しきい値の根拠**: 回ごとのずれ(±2pt)の約2.5倍を「注意」(−5pt)、約5倍を「遅れ」(−10pt)としました。
過去の募集回のうち、最後に目標に届かなかった講座A 秋・講座B 秋は、終盤に注意の水準になっています。
"""
    )
