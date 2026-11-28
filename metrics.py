"""データの読み込みと、指標(CVR・CPAなど)の計算。

画面(app.py)から計算の部分を切り離してあります。
指標の定義を変えるときは、このファイルだけを直します。
"""
from pathlib import Path

import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).parent / "data"

# 広告費がかかる(= CPAを計算する)GA4の流入チャネル
PAID_CHANNELS = ["Paid Search", "Paid Social"]

# 広告媒体と、GA4の流入チャネルの対応(データのREADMEより)
PLATFORM_TO_CHANNEL = {
    "Google広告": "Paid Search",
    "Meta広告": "Paid Social",
    "X広告": "Paid Social",
}

# 画面に表示する指標の名前(内部の列名 -> 表示名)
LABELS = {
    "sessions": "セッション数(LP到達)",
    "form_start": "申込フォーム遷移数",
    "submit": "本申込数(GA4)",
    "cvr1": "CVR① フォーム遷移 ÷ LP到達",
    "cvr2": "CVR② 本申込 ÷ フォーム遷移",
    "cvr_all": "CVR(通し) 本申込 ÷ LP到達",
    "cost": "広告費(円)",
    "cpa": "CPA(主) 広告費 ÷ GA4有料本申込",
    "cpa_ref": "CPA(参考) 広告費 ÷ 媒体CV",
}
PERCENT_COLS = ["cvr1", "cvr2", "cvr_all"]
ADDITIVE_COLS = ["sessions", "form_start", "submit", "paid_submit", "cost", "platform_cv"]


def load_data():
    """4種類のCSVを読み込み、日付の形式をそろえて返す。"""
    master = pd.read_csv(
        DATA_DIR / "course_master.csv",
        parse_dates=["recruitment_start", "recruitment_end", "course_start"],
    )

    ga4 = pd.read_csv(DATA_DIR / "ga4_daily.csv")
    # GA4だけ日付が 20251101 の形式なので、他と同じ日付型にそろえる
    ga4["date"] = pd.to_datetime(ga4["date"].astype(str), format="%Y%m%d")
    ga4 = ga4.rename(
        columns={
            "landingPage": "landing_page",
            "sessionDefaultChannelGroup": "channel",
            "keyEvents_form_start": "form_start",
            "keyEvents_application_submit": "submit",
        }
    )

    ads = pd.read_csv(DATA_DIR / "ads_daily.csv", parse_dates=["date"])
    ads["channel"] = ads["platform"].map(PLATFORM_TO_CHANNEL)
    ads = ads.rename(columns={"cost_jpy": "cost", "platform_conversions": "platform_cv"})

    apps = pd.read_csv(DATA_DIR / "applications_daily.csv", parse_dates=["date"])
    return master, ga4, ads, apps


def safe_div(numerator, denominator):
    """割り算。分母が0のときは、0ではなく「値なし(NaN)」にする。"""
    return numerator / denominator.where(denominator != 0)


def add_period(df, freq):
    """日付を「日」または「週(月曜始まり)」にまとめるための列 period を足す。"""
    df = df.copy()
    if freq == "週":
        df["period"] = df["date"].dt.to_period("W-SUN").dt.start_time
    else:
        df["period"] = df["date"]
    return df


def summarize(ga4, ads, by, freq="日"):
    """GA4と広告を日付×チャネルでつなぎ、byごとに合計して指標を計算する。

    ga4, ads: すでに講座・期間・チャネルで絞り込み済みのもの
    by:       まとめ方の列名のリスト(例: ["channel"] や ["period", "channel"])
    freq:     "period" でまとめるときの単位("日" または "週")
    """
    key = ["date", "channel"]
    g = ga4.groupby(key, as_index=False)[["sessions", "form_start", "submit"]].sum()
    a = ads.groupby(key, as_index=False)[["cost", "clicks", "platform_cv"]].sum()
    # GA4と広告のどちらか片方にしかない日も残す(なければ0)
    df = g.merge(a, on=key, how="outer").fillna(0)

    # CPA(主)の分母は「有料チャネルの本申込数」だけ
    df["paid_submit"] = df["submit"].where(df["channel"].isin(PAID_CHANNELS), 0)
    df = add_period(df, freq)

    out = df.groupby(by, as_index=False)[ADDITIVE_COLS].sum()
    return add_ratios(out)


def add_ratios(out):
    """合計済みの列から、CVRとCPAを計算して足す。"""
    out = out.copy()
    out["cvr1"] = safe_div(out["form_start"], out["sessions"])
    out["cvr2"] = safe_div(out["submit"], out["form_start"])
    out["cvr_all"] = safe_div(out["submit"], out["sessions"])
    out["cpa"] = safe_div(out["cost"], out["paid_submit"])
    out["cpa_ref"] = safe_div(out["cost"], out["platform_cv"])
    return out


def with_total(by_channel):
    """チャネル別の表の末尾に「合計」の行を足す。

    CVRやCPAは、チャネルごとの値を平均するのではなく、
    合計した数から計算し直す(平均すると値が狂うため)。
    """
    total = by_channel[ADDITIVE_COLS].sum().to_frame().T
    total.insert(0, "channel", "合計")
    return pd.concat([by_channel, add_ratios(total)], ignore_index=True)


# ---------- 目標進捗(M-3) ----------
# ペース差(= 達成率 − 標準達成率)がこの値以下なら、遅れの判定にする
ALERT_GAP = -0.10  # 遅れ(赤)
WARN_GAP = -0.05  # 注意(黄)


def judge(status, achieve, gap):
    """募集回の状態と数字から、判定の言葉を返す。"""
    if status == "募集前":
        return "募集前"
    if status == "終了":
        return "達成" if achieve >= 1 else "未達"
    if gap <= ALERT_GAP:
        return "遅れ"
    if gap <= WARN_GAP:
        return "注意"
    return "順調"


def standard_curve(master, apps, as_of):
    """過去の終了した募集回が、期間中にどう申込を積み上げたかの平均を返す。

    返り値: (経過率 0〜1 を101等分した値, その時点の累計申込数が最終申込数に占める割合の平均)
    募集締切の直前は申込が増えるため、この曲線は直線より下に膨らむ。
    終了した募集回がなければ、直線(経過率そのまま)を返す。
    """
    grid = np.linspace(0, 1, 101)
    curves = []
    for _, t in master.iterrows():
        if t["recruitment_end"] >= as_of:
            continue  # 終了した募集回だけを使う
        days = pd.date_range(t["recruitment_start"], t["recruitment_end"])
        daily = (
            apps[apps["term_id"] == t["term_id"]]
            .set_index("date")["applications"]
            .reindex(days, fill_value=0)
        )
        if daily.sum() == 0:
            continue
        cumulative = (daily.cumsum() / daily.sum()).to_numpy()
        elapsed = np.arange(1, len(days) + 1) / len(days)
        curves.append(np.interp(grid, np.r_[0, elapsed], np.r_[0, cumulative]))
    if not curves:
        return grid, grid
    return grid, np.mean(curves, axis=0)


def goal_progress(master, apps, as_of):
    """募集回ごとの目標進捗を計算する。

    as_of: 「現在」とみなす日(データの最終日)
    目標との比較には、GA4ではなく申込システムの実数(applications_daily)を使う。
    標準達成率: 過去の募集回の平均的な進み方で、この経過率なら達成しているはずの割合
                (過去の募集回が目標どおりに終わったと仮定した値)
    """
    as_of = pd.Timestamp(as_of)
    grid, curve = standard_curve(master, apps, as_of)
    rows = []
    for _, t in master.iterrows():
        start, end = t["recruitment_start"], t["recruitment_end"]
        total_days = (end - start).days + 1

        if as_of < start:
            status, elapsed = "募集前", 0
        elif as_of <= end:
            status, elapsed = "募集中", (as_of - start).days + 1
        else:
            status, elapsed = "終了", total_days

        mine = apps[(apps["term_id"] == t["term_id"]) & (apps["date"] <= as_of)]
        actual = int(mine["applications"].sum())
        target = int(t["target_applications"])
        achieve = actual / target
        elapsed_rate = elapsed / total_days
        expected = float(np.interp(elapsed_rate, grid, curve))
        gap = achieve - expected

        remaining_days = (end - as_of).days if status == "募集中" else 0
        required = max(target - actual, 0) / remaining_days if remaining_days > 0 else float("nan")
        current = actual / elapsed if elapsed > 0 else float("nan")

        rows.append(
            {
                "course_name": t["course_name"],
                "term_id": t["term_id"],
                "start": start,
                "end": end,
                "status": status,
                "target": target,
                "actual": actual,
                "achieve": achieve,
                "elapsed_rate": elapsed_rate,
                "expected": expected,
                "gap": gap,
                "remaining_days": remaining_days,
                "required_per_day": required,
                "current_per_day": current,
                "judgement": judge(status, achieve, gap),
            }
        )
    return pd.DataFrame(rows)
