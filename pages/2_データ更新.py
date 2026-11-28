import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py と ui.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import metrics as M
import ui

st.set_page_config(page_title="データ更新", layout="wide")
st.title("データ更新")
st.caption("データを更新したあとに、この画面で問題がないかを確認します。")

with st.expander("更新の手順(かんたん版。くわしくは README にあります)", expanded=True):
    st.markdown(
        """
1. 最新のCSVを用意します。**ファイル名は変えません**
   (`ga4_daily.csv` / `ads_daily.csv` / `applications_daily.csv` / `course_master.csv`)。
2. `data` フォルダの同じ名前のファイルに**上書き**します(更新するファイルだけで構いません)。
3. ブラウザでこの画面を**再読み込み**します。
4. 下の「チェック結果」に **エラーがない**ことを確認します。警告は内容を読んで、必要なら元のデータを直します。
"""
    )

(master, ga4, ads, apps), issues = ui.load_with_issues()

# ---------- データの状態 ----------
st.subheader("データの状態")
info = M.file_info(master, ga4, ads, apps)
info_view = pd.DataFrame(
    {
        "ファイル": info["ファイル"],
        "行数": info["行数"].map(lambda x: f"{x:,}"),
        "最終日": info["最終日"].map(lambda d: "—" if pd.isna(d) else f"{d:%Y-%m-%d}"),
        "ファイルの更新日時(日本時間)": info["ファイルの更新日時(日本時間)"].map(
            lambda d: "—" if pd.isna(d) else f"{d:%Y-%m-%d %H:%M}"
        ),
    }
)
st.dataframe(info_view, hide_index=True)
st.caption(f"「現在」は、申込の実績の最終日({apps['date'].max():%Y-%m-%d})として扱います。")

# ---------- チェック結果 ----------
st.subheader("チェック結果")
if issues.empty:
    st.success("問題は見つかりませんでした。")
else:
    counts = issues["重要度"].value_counts()
    st.write(
        f"エラー {counts.get('エラー', 0)}件 / 警告 {counts.get('警告', 0)}件 / 情報 {counts.get('情報', 0)}件"
    )
    for level, show in [("エラー", st.error), ("警告", st.warning), ("情報", st.info)]:
        for _, r in issues[issues["重要度"] == level].iterrows():
            show(f"**{r['ファイル']}**  {r['内容']}")

with st.expander("チェックの内容と、見つかったときの対処"):
    st.markdown(
        """
| 重要度 | 意味 | 対処 |
|---|---|---|
| エラー | 数値が不正確になります | 元のデータを直して、上書きし直してから使います |
| 警告 | データの欠けやずれ。気づかずに使うと判断を誤るおそれがあります | 内容を読み、元データの取得漏れなら取り直します。実際に出稿や申込がなかった日なら、そのままで構いません |
| 情報 | 知っておけばよいこと | 対処は不要です |

**チェックしている項目**: 必要なCSV・列がそろっているか / 同じ日付の行の重複 / マイナスの数値 /
マスタにない募集回 / 数字のつじつま(LP到達 ≧ フォーム遷移 ≧ 本申込、表示回数 ≧ クリック数) /
データの最終日のずれ / 募集期間中の日付の欠け(GA4・広告・申込)
"""
    )
