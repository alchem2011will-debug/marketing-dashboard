import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import metrics as M
import ui

st.set_page_config(page_title="目標進捗", layout="wide")
st.title("目標進捗・ギャップ")


master, ga4, ads, apps = ui.load_or_stop()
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

# ---------- 着地予測(O-3) ----------
st.subheader("着地予測(募集終了時の申込数の目安)")
st.caption(
    "過去の終了した募集回の「申込の積み上がり方」の平均を使い、"
    "「今の実績 ÷ 標準ではこの時点で最終の何%に達しているか」で最終の申込数を見積もります。"
    "目安であり、上の「遅れ/注意/順調」の判定には使っていません。"
)
bt = M.backtest_forecast(master, apps, as_of)
bt_sum = M.backtest_summary(bt) if not bt.empty else None
for _, r in ongoing.iterrows():
    f = M.forecast_final(master, apps, r["term_id"], as_of)
    if f is None:
        st.info(f"{r['course_name']}({r['term_id']}): 予測するための実績がまだ足りません。")
        continue
    with st.container(border=True):
        c = st.columns(3)
        c[0].metric(f"{r['course_name']}({r['term_id']}) 予測着地", fmt_num(f["forecast"], "件"))
        c[1].metric("目標に対する予測", fmt_pct(f["forecast_rate"]))
        c[2].metric("目標", fmt_num(f["target"], "件"))
        if bt_sum is not None:
            near = bt_sum.index[abs(bt_sum.index - f["elapsed_rate"]).argmin()]
            err = bt_sum.loc[near, "max_abs"]
            st.caption(
                f"過去の{bt['term_id'].nunique()}回で検証すると、経過率{near:.0%}時点の予測は"
                f"最大で±{err:.1%}ずれました。"
                f"今回の予測なら、およそ{f['forecast'] * (1 - err):,.0f}〜{f['forecast'] * (1 + err):,.0f}件の幅で見てください。"
            )
        if f["forecast_rate"] < 1:
            st.warning(f"このペースだと目標に約{f['target'] - f['forecast']:,.0f}件届かない見込みです。")
        else:
            st.success("このペースなら目標に届く見込みです。")

if bt_sum is not None:
    with st.expander("予測の精度(過去の募集回での検証)"):
        shown = pd.DataFrame(
            {
                "経過率": [f"{i:.0%}" for i in bt_sum.index],
                "この方法の平均誤差": bt_sum["mean_abs"].map(fmt_pct),
                "この方法の最大誤差": bt_sum["max_abs"].map(fmt_pct),
                "比較: 直線で延ばす(平均)": bt_sum["linear_mean_abs"].map(fmt_pct),
                "比較: 直近7日のペース(平均)": bt_sum["recent7_mean_abs"].map(fmt_pct),
            }
        )
        st.dataframe(shown, hide_index=True, width="stretch")
        st.caption(
            "各募集回を、その回自身を除いた平均曲線で予測した結果です(答えを見ない検証)。"
            f"検証できたのは終了済みの{bt['term_id'].nunique()}回だけで、過去の回は形が似ていたため、"
            "実際の誤差はこれより大きくなる可能性があります。広告や施策を大きく変えた場合も当たりにくくなります。"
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
