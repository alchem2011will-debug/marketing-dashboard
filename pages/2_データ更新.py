import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py と ui.py を読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import data_update as U
import metrics as M
import ui

st.set_page_config(page_title="データ更新", layout="wide")
st.title("データ更新")
st.caption("データを更新したあとに、この画面で問題がないかを確認します。")

with st.expander("更新の手順(ファイルを直接置き換える方法。くわしくは README にあります)"):
    st.markdown(
        """
1. 最新のCSVを用意します。**ファイル名は変えません**
   (`ga4_daily.csv` / `ads_daily.csv` / `applications_daily.csv` / `course_master.csv`)。
2. `data` フォルダの同じ名前のファイルに**上書き**します(更新するファイルだけで構いません)。
3. ブラウザでこの画面を**再読み込み**します。
4. 下の「チェック結果」に **エラーがない**ことを確認します。警告は内容を読んで、必要なら元のデータを直します。
"""
    )

# ---------- 画面からアップロード ----------
st.subheader("CSVを画面からアップロードして更新する")
st.caption(
    "ファイル名が4つのCSV名と同じものだけを使います(更新するファイルだけで構いません)。"
    "いまのデータに重ねて**先にチェック**し、エラーがなければ反映できます。"
    "反映する前のファイルは data/backup/ に残ります。"
)
files = st.file_uploader("CSVを選ぶ(複数可)", type=["csv"], accept_multiple_files=True, key="data_upload")
if files:
    uploads = {f.name: f.getvalue() for f in files}
    staged = U.stage(uploads)
    if staged["unknown"]:
        st.warning("次のファイルは、名前が4つのCSVと違うため使いません: " + "、".join(staged["unknown"]))
    if not staged["accepted"]:
        st.info("使えるファイルがありません。ファイル名を変えずにアップロードしてください。")
    elif staged["problems"]:
        st.error("このファイルは反映できません。")
        for p in staged["problems"]:
            st.write("・" + p)
    else:
        issues_up = staged["issues"]
        counts_up = issues_up["重要度"].value_counts()
        st.write(
            "**アップロード後のデータのチェック結果**: "
            f"エラー {counts_up.get('エラー', 0)}件 / 警告 {counts_up.get('警告', 0)}件 / 情報 {counts_up.get('情報', 0)}件"
        )
        for level, show in [("エラー", st.error), ("警告", st.warning), ("情報", st.info)]:
            for _, r in issues_up[issues_up["重要度"] == level].iterrows():
                show(f"**{r['ファイル']}**  {r['内容']}")
        rows = []
        for name in M.REQUIRED_COLUMNS:
            b, a = (staged["before"] or {}).get(name), staged["after"][name]
            rows.append(
                {
                    "ファイル": name + ("(更新)" if name in staged["accepted"] else "(そのまま)"),
                    "行数(いま → 反映後)": f"{b[0]:,} → {a[0]:,}" if b else f"→ {a[0]:,}",
                    "最終日(いま → 反映後)": (f"{b[1]:%Y-%m-%d} → " if b else "→ ") + f"{a[1]:%Y-%m-%d}",
                }
            )
        st.dataframe(pd.DataFrame(rows), hide_index=True)
        if not U.can_apply(staged):
            st.error("エラーがあるため、反映できません。元のデータを直して、もう一度アップロードしてください。")
        else:
            warned = bool((issues_up["重要度"] == "警告").any())
            ok = st.checkbox("警告の内容を確認しました", key="upload_confirm") if warned else True
            if st.button("この内容で反映する", type="primary", disabled=not ok):
                backup = U.apply_upload(uploads)
                st.success(f"反映しました。反映前のファイルは {backup.relative_to(M.DATA_DIR.parent)} に残してあります。")
                st.caption("下の表示は、このあと画面を操作すると新しいデータに切り替わります。")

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
