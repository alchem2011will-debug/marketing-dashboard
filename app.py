from pathlib import Path

import pandas as pd
import streamlit as st

DATA_DIR = Path(__file__).parent / "data"

st.set_page_config(page_title="マーケ数値管理App", layout="wide")
st.title("マーケ数値管理App")
st.caption("ステップ2: 4種類のデータを読み込めるか確認する画面")


@st.cache_data
def load_data():
    master = pd.read_csv(
        DATA_DIR / "course_master.csv",
        parse_dates=["recruitment_start", "recruitment_end", "course_start"],
    )
    ga4 = pd.read_csv(DATA_DIR / "ga4_daily.csv")
    # GA4だけ日付が 20251101 の形式なので、他と同じ日付型にそろえる
    ga4["date"] = pd.to_datetime(ga4["date"].astype(str), format="%Y%m%d")
    ads = pd.read_csv(DATA_DIR / "ads_daily.csv", parse_dates=["date"])
    apps = pd.read_csv(DATA_DIR / "applications_daily.csv", parse_dates=["date"])
    return master, ga4, ads, apps


master, ga4, ads, apps = load_data()

tables = {
    "講座目標マスタ (course_master.csv)": master,
    "流入・キーイベント (ga4_daily.csv)": ga4,
    "広告の実績 (ads_daily.csv)": ads,
    "申込の実績 (applications_daily.csv)": apps,
}

st.subheader("読み込み結果")
summary = pd.DataFrame(
    {
        "データ": list(tables.keys()),
        "行数": [len(df) for df in tables.values()],
        "開始日": [df["date"].min() if "date" in df else None for df in tables.values()],
        "終了日": [df["date"].max() if "date" in df else None for df in tables.values()],
    }
)
st.dataframe(summary, hide_index=True)

for name, df in tables.items():
    with st.expander(name):
        st.dataframe(df.head(20), hide_index=True)