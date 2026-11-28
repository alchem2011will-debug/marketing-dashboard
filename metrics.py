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


def load_data(data_dir=None):
    """4種類のCSVを読み込み、日付の形式をそろえて返す。data_dir を省略すると data フォルダを使う。"""
    folder = Path(data_dir) if data_dir else DATA_DIR
    master = pd.read_csv(
        folder / "course_master.csv",
        encoding="utf-8-sig",
        parse_dates=["recruitment_start", "recruitment_end", "course_start"],
    )

    ga4 = pd.read_csv(folder / "ga4_daily.csv", encoding="utf-8-sig")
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

    ads = pd.read_csv(folder / "ads_daily.csv", parse_dates=["date"], encoding="utf-8-sig")
    ads["channel"] = ads["platform"].map(PLATFORM_TO_CHANNEL)
    ads = ads.rename(columns={"cost_jpy": "cost", "platform_conversions": "platform_cv"})

    apps = pd.read_csv(folder / "applications_daily.csv", parse_dates=["date"], encoding="utf-8-sig")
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


def select_data(ga4, ads, landing_page, course_id, start, end, channels):
    """画面の絞り込み(講座・期間・流入チャネル)。画面とテストで同じ処理を使う。"""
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
    return g, a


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


# ---------- キーイベント別の分析(R-1) ----------
FUNNEL_STEPS = [
    ("LP到達", "sessions"),
    ("申込ボタンのクリック(form_start)", "form_start"),
    ("本申込", "submit"),
]


def funnel_stages(row):
    """合計の1行(sessions, form_start, submit)から、段階ごとの件数と転換率の表を作る。

    step_rate:    1つ前の段階からの転換率(1行目は空)
    overall_rate: LP到達に対する割合
    lost:         前の段階から離脱した件数(1行目は空)
    """
    counts = [float(row[col]) for _, col in FUNNEL_STEPS]
    first = counts[0]
    out = []
    for i, (name, col) in enumerate(FUNNEL_STEPS):
        prev = counts[i - 1] if i else float("nan")
        out.append(
            {
                "stage": name,
                "count": counts[i],
                "step_rate": counts[i] / prev if i and prev else float("nan"),
                "overall_rate": counts[i] / first if first else float("nan"),
                "lost": prev - counts[i] if i else float("nan"),
            }
        )
    return pd.DataFrame(out)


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


def _daily_by_term(apps):
    """募集回ごとの「日付 → 申込数」を1回の集計でまとめる(同じ日の行が重複していても合計する)。"""
    daily = apps.groupby(["term_id", "date"])["applications"].sum()
    return {term: part.droplevel(0) for term, part in daily.groupby(level=0)}


def standard_curve(master, apps, as_of, exclude=None):
    """過去の終了した募集回が、期間中にどう申込を積み上げたかの平均を返す。

    返り値: (経過率 0〜1 を101等分した値, その時点の累計申込数が最終申込数に占める割合の平均)
    募集締切の直前は申込が増えるため、この曲線は直線より下に膨らむ。
    終了した募集回がなければ、直線(経過率そのまま)を返す。
    exclude に募集回IDを渡すと、その回だけ除いて作る(着地予測の過去検証で、答えを見ないために使う)。
    """
    grid = np.linspace(0, 1, 101)
    curves = []
    by_term = _daily_by_term(apps)
    for _, t in master.iterrows():
        if t["recruitment_end"] >= as_of:
            continue  # 終了した募集回だけを使う
        if t["term_id"] not in by_term or t["term_id"] == exclude:
            continue
        days = pd.date_range(t["recruitment_start"], t["recruitment_end"])
        daily = by_term[t["term_id"]].reindex(days, fill_value=0)
        if daily.sum() == 0:
            continue
        cumulative = (daily.cumsum() / daily.sum()).to_numpy()
        elapsed = np.arange(1, len(days) + 1) / len(days)
        curves.append(np.interp(grid, np.r_[0, elapsed], np.r_[0, cumulative]))
    if not curves:
        return grid, grid
    return grid, np.mean(curves, axis=0)


def forecast_from_progress(actual, elapsed_rate, grid, curve):
    """着地予測 = これまでの累計申込数 ÷ (標準曲線が示す、この経過率での累計の割合)。

    例: 標準では経過率50%で最終の40%に達する → 実績が2,000件なら 2,000 ÷ 0.4 = 5,000件で着地。
    経過率が0%、または曲線が0のときは予測できないので None を返す。
    """
    share = float(np.interp(elapsed_rate, grid, curve))
    if elapsed_rate <= 0 or share <= 0:
        return None
    return actual / share


def forecast_final(master, apps, term_id, as_of):
    """ある募集回の、募集終了時点の申込数の予測を返す(辞書)。

    終了済みの回は予測の対象外(None)。募集前も None。
    返り値: forecast(予測件数), forecast_rate(目標比), target, actual, elapsed_rate
    """
    row = master[master["term_id"] == term_id].iloc[0]
    start, end = row["recruitment_start"], row["recruitment_end"]
    if as_of < start or as_of >= end:
        return None
    total_days = (end - start).days + 1
    elapsed_days = (as_of - start).days + 1
    elapsed = elapsed_days / total_days
    by_term = _daily_by_term(apps)
    daily = by_term.get(term_id)
    actual = int(daily[daily.index <= as_of].sum()) if daily is not None else 0
    grid, curve = standard_curve(master, apps, as_of, exclude=term_id)
    f = forecast_from_progress(actual, elapsed, grid, curve)
    if f is None:
        return None
    return {
        "term_id": term_id, "forecast": f, "forecast_rate": f / row["target_applications"],
        "target": int(row["target_applications"]), "actual": actual, "elapsed_rate": elapsed,
    }


BACKTEST_POINTS = (0.3, 0.5, 0.7, 0.9)


def backtest_forecast(master, apps, as_of, points=BACKTEST_POINTS):
    """終了済みの募集回で「経過率○%の時点で予測していたら、最終結果とどれだけずれたか」を調べる。

    その回自身は標準曲線から除く(答えを見ずに予測する)。比較用に、
    直線(経過率で割るだけ)と、直近7日のペースを延ばす方法の誤差も出す。
    返り値: 1行=募集回×経過率 の表(final, forecast, error_rate, linear_error, recent7_error)
    """
    by_term = _daily_by_term(apps)
    rows = []
    for _, t in master.iterrows():
        if t["recruitment_end"] >= as_of or t["term_id"] not in by_term:
            continue
        days = pd.date_range(t["recruitment_start"], t["recruitment_end"])
        d = by_term[t["term_id"]].reindex(days, fill_value=0).to_numpy()
        final, n = d.sum(), len(d)
        if final == 0:
            continue
        grid, curve = standard_curve(master, apps, as_of, exclude=t["term_id"])
        for r in points:
            k = int(round(r * n))
            if k < 7:
                continue
            cum, el = d[:k].sum(), k / n
            f = forecast_from_progress(cum, el, grid, curve)
            if f is None:
                continue
            lin = cum / el
            rec = cum + d[k - 7:k].mean() * (n - k)
            rows.append({
                "term_id": t["term_id"], "point": r, "final": int(final), "forecast": f,
                "error_rate": (f - final) / final,
                "linear_error": (lin - final) / final,
                "recent7_error": (rec - final) / final,
            })
    return pd.DataFrame(rows)


def backtest_summary(bt):
    """経過率ごとの平均誤差・最大誤差(絶対値)をまとめる。"""
    g = bt.assign(a=bt["error_rate"].abs(), l=bt["linear_error"].abs(), r=bt["recent7_error"].abs()).groupby("point")
    return pd.DataFrame({
        "mean_abs": g["a"].mean(), "max_abs": g["a"].max(),
        "linear_mean_abs": g["l"].mean(), "recent7_mean_abs": g["r"].mean(),
    })


def goal_progress(master, apps, as_of):
    """募集回ごとの目標進捗を計算する。

    as_of: 「現在」とみなす日(データの最終日)
    目標との比較には、GA4ではなく申込システムの実数(applications_daily)を使う。
    標準達成率: 過去の募集回の平均的な進み方で、この経過率なら達成しているはずの割合
                (過去の募集回が目標どおりに終わったと仮定した値)
    """
    as_of = pd.Timestamp(as_of)
    grid, curve = standard_curve(master, apps, as_of)
    # 現在までの申込数を、募集回ごとに1回の集計でまとめる
    actual_by_term = apps[apps["date"] <= as_of].groupby("term_id")["applications"].sum()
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

        actual = int(actual_by_term.get(t["term_id"], 0))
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


# ---------- 前回の募集回との比較(R-3) ----------
def previous_term(master, term_id):
    """同じ講座で、この募集回より前に始まった募集回のうち、いちばん新しいもの。なければ None。"""
    this = master[master["term_id"] == term_id].iloc[0]
    earlier = master[
        (master["course_id"] == this["course_id"])
        & (master["recruitment_start"] < this["recruitment_start"])
    ]
    if earlier.empty:
        return None
    return earlier.sort_values("recruitment_start").iloc[-1]


def compare_with_previous(master, apps, term_id, as_of):
    """この募集回と前回の募集回を、募集開始からの経過日数をそろえて比べる。

    返り値: (一覧表, 要約の辞書)。前回の募集回がなければ (None, None)。
    経過日数は募集開始日を1日目と数える。前回の募集期間が今回と違っても、日数でそろえる。
    """
    prev = previous_term(master, term_id)
    if prev is None:
        return None, None
    cur = master[master["term_id"] == term_id].iloc[0]
    as_of = pd.Timestamp(as_of)
    by_term = _daily_by_term(apps)

    def cumulative(term, last_day):
        """募集開始日から last_day(含む)までの、日ごとの累計申込数。"""
        days = pd.date_range(term["recruitment_start"], last_day)
        daily = by_term.get(term["term_id"], pd.Series(dtype=float)).reindex(days, fill_value=0)
        return daily.cumsum().to_numpy()

    cur_last = min(as_of, cur["recruitment_end"])
    elapsed = max((cur_last - cur["recruitment_start"]).days + 1, 0)
    cur_cum = cumulative(cur, cur_last) if elapsed > 0 else np.array([])
    prev_cum = cumulative(prev, prev["recruitment_end"])

    n = max(len(cur_cum), len(prev_cum))
    table = pd.DataFrame({"day": np.arange(1, n + 1)})
    table["cur"] = pd.Series(cur_cum, dtype=float).reindex(range(n)).to_numpy()
    table["prev"] = pd.Series(prev_cum, dtype=float).reindex(range(n)).to_numpy()
    cur_target, prev_target = int(cur["target_applications"]), int(prev["target_applications"])
    table["cur_rate"] = table["cur"] / cur_target
    table["prev_rate"] = table["prev"] / prev_target

    # 今日(経過日数 elapsed)の時点での比較。前回の募集期間が短いときは、前回の最終値と比べる
    prev_at = float(prev_cum[min(elapsed, len(prev_cum)) - 1]) if elapsed > 0 else 0.0
    cur_at = float(cur_cum[-1]) if elapsed > 0 else 0.0
    summary = {
        "prev_term_id": prev["term_id"],
        "elapsed": elapsed,
        "cur_total_days": (cur["recruitment_end"] - cur["recruitment_start"]).days + 1,
        "prev_total_days": len(prev_cum),
        "cur_at": cur_at,
        "prev_at": prev_at,
        "diff": cur_at - prev_at,
        "diff_rate": (cur_at - prev_at) / prev_at if prev_at else float("nan"),
        "cur_achieve": cur_at / cur_target,
        "prev_achieve": prev_at / prev_target,
        "prev_final": float(prev_cum[-1]),
        "prev_final_achieve": float(prev_cum[-1]) / prev_target,
        "cur_target": cur_target,
        "prev_target": prev_target,
        "prev_shorter": len(prev_cum) < elapsed,
    }
    return table, summary


# ---------- データ更新時のチェック(M-4) ----------
# 各CSVに必要な列(ここにない列は、あっても使いません)
REQUIRED_COLUMNS = {
    "course_master.csv": [
        "course_id", "course_name", "landing_page", "term_id", "term_name",
        "recruitment_start", "recruitment_end", "course_start",
        "target_applications", "ad_budget_jpy",
    ],
    "ga4_daily.csv": [
        "date", "landingPage", "sessionDefaultChannelGroup", "sessions", "totalUsers",
        "newUsers", "engagedSessions", "keyEvents_form_start", "keyEvents_application_submit",
    ],
    "ads_daily.csv": [
        "date", "platform", "campaign_name", "course_id", "term_id",
        "impressions", "clicks", "cost_jpy", "platform_conversions",
    ],
    "applications_daily.csv": ["date", "course_id", "term_id", "applications"],
}


def check_files(data_dir=None):
    """CSVがそろっているか、必要な列があるかを確認する。問題の説明のリストを返す(空なら問題なし)。"""
    folder = Path(data_dir) if data_dir else DATA_DIR
    problems = []
    for name, columns in REQUIRED_COLUMNS.items():
        path = folder / name
        if not path.exists():
            problems.append(f"{name} が data フォルダにありません。")
            continue
        try:
            header = list(pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns)
        except Exception as error:  # 文字コードや形式の問題
            problems.append(f"{name} を読み込めません(UTF-8のCSVか確認してください): {error}")
            continue
        missing = [c for c in columns if c not in header]
        if missing:
            problems.append(f"{name} に必要な列がありません: {', '.join(missing)}")
    return problems


def data_signature():
    """4つのCSVの更新日時とサイズ。ファイルを置き換えると変わるので、画面の再読み込みの合図に使う。"""
    sig = []
    for name in REQUIRED_COLUMNS:
        path = DATA_DIR / name
        if path.exists():
            stat = path.stat()
            sig.append((name, stat.st_mtime_ns, stat.st_size))
    return tuple(sig)


def file_info(master, ga4, ads, apps):
    """データの状態(行数・最終日・ファイルの更新日時)の表を返す。"""
    rows = []
    for name, df in [
        ("course_master.csv", master),
        ("ga4_daily.csv", ga4),
        ("ads_daily.csv", ads),
        ("applications_daily.csv", apps),
    ]:
        path = DATA_DIR / name
        modified = (pd.Timestamp(path.stat().st_mtime, unit="s") + pd.Timedelta(hours=9)) if path.exists() else pd.NaT
        rows.append(
            {
                "ファイル": name,
                "行数": len(df),
                "最終日": df["date"].max() if "date" in df else pd.NaT,
                "ファイルの更新日時(日本時間)": modified,
            }
        )
    return pd.DataFrame(rows)


def _ranges(dates):
    """連続する日付を「2026-08-25〜2026-08-27」のようにまとめた文字列のリストにする。"""
    dates = sorted(pd.Timestamp(d) for d in dates)
    out, start, prev = [], None, None
    for d in dates:
        if start is None:
            start = prev = d
        elif (d - prev).days == 1:
            prev = d
        else:
            out.append((start, prev))
            start = prev = d
    if start is not None:
        out.append((start, prev))
    return [f"{a:%Y-%m-%d}" if a == b else f"{a:%Y-%m-%d}〜{b:%Y-%m-%d}" for a, b in out]


def validate_data(master, ga4, ads, apps):
    """読み込んだデータに、集計を狂わせる問題がないか調べる。

    返り値: 列「重要度・ファイル・内容」の表。重要度は次のとおり。
      エラー: 数値が不正確になる(直してから使う)
      警告:   欠けやずれ。気づかずに使うと判断を誤るおそれがある
      情報:   知っておけばよいこと
    """
    issues = []

    def add(level, file, message):
        issues.append({"重要度": level, "ファイル": file, "内容": message})

    # --- 講座目標マスタ ---
    dup = master[master.duplicated("term_id", keep=False)]
    if not dup.empty:
        add("エラー", "course_master.csv", f"募集回ID(term_id)が重複しています: {', '.join(sorted(dup['term_id'].unique()))}")
    reversed_ = master[master["recruitment_end"] < master["recruitment_start"]]
    if not reversed_.empty:
        add("エラー", "course_master.csv", f"募集終了日が募集開始日より前です: {', '.join(reversed_['term_id'])}")
    if (master["target_applications"] <= 0).any():
        add("エラー", "course_master.csv", "目標申込数が0以下の募集回があります。")

    # --- 同じ日・同じ項目の重複行 ---
    for df, key, name in [
        (ga4, ["date", "landing_page", "channel"], "ga4_daily.csv"),
        (ads, ["date", "platform", "campaign_name"], "ads_daily.csv"),
        (apps, ["date", "term_id"], "applications_daily.csv"),
    ]:
        n = int(df.duplicated(key).sum())
        if n:
            add("エラー", name, f"同じ日付・項目の行が{n}行重複しています(同じ期間のデータを二重に入れていないか確認)。")

    # --- マイナスの数値 ---
    for df, cols, name in [
        (ga4, ["sessions", "form_start", "submit"], "ga4_daily.csv"),
        (ads, ["impressions", "clicks", "cost", "platform_cv"], "ads_daily.csv"),
        (apps, ["applications"], "applications_daily.csv"),
    ]:
        if (df[cols] < 0).any().any():
            add("エラー", name, "マイナスの数値があります。")

    # --- マスタにない募集回 / LP ---
    unknown = (set(ads["term_id"]) | set(apps["term_id"])) - set(master["term_id"])
    if unknown:
        add("エラー", "course_master.csv", f"広告・申込のデータにある募集回がマスタにありません: {', '.join(sorted(unknown))}(マスタに追加してください)")
    unknown_lp = set(ga4["landing_page"]) - set(master["landing_page"])
    if unknown_lp:
        add("情報", "ga4_daily.csv", f"マスタにないLPのデータは画面に表示されません: {', '.join(sorted(unknown_lp))}")

    # --- 数字のつじつま ---
    bad = int(((ga4["form_start"] > ga4["sessions"]) | (ga4["submit"] > ga4["form_start"])).sum())
    if bad:
        add("警告", "ga4_daily.csv", f"「LP到達 ≧ フォーム遷移 ≧ 本申込」にならない行が{bad}行あります。")
    bad = int((ads["clicks"] > ads["impressions"]).sum())
    if bad:
        add("警告", "ads_daily.csv", f"クリック数が表示回数より多い行が{bad}行あります。")

    # --- データの最終日がそろっているか ---
    ends = {"GA4": ga4["date"].max(), "広告": ads["date"].max(), "申込": apps["date"].max()}
    if (max(ends.values()) - min(ends.values())).days >= 1:
        text = "、".join(f"{k} {v:%Y-%m-%d}" for k, v in ends.items())
        add("警告", "ga4/ads/applications", f"データの最終日がそろっていません({text})。最新の日だけ数字が足りない可能性があります。")

    # --- 募集期間中の日付の欠け(現在 = 申込データの最終日) ---
    as_of = apps["date"].max()
    # 募集回(またはLP)ごとの日付を、先に1回でまとめておく(募集回ごとに全行を探すと、データが増えたとき遅い)
    dates_apps = {k: set(v) for k, v in apps.groupby("term_id")["date"]}
    dates_ads = {k: set(v) for k, v in ads.groupby("term_id")["date"]}
    dates_ga4 = {k: set(v) for k, v in ga4.groupby("landing_page")["date"]}
    for _, t in master.iterrows():
        if t["recruitment_start"] > as_of:
            continue
        days = pd.date_range(t["recruitment_start"], min(t["recruitment_end"], as_of))
        have = {
            "申込": dates_apps.get(t["term_id"], set()),
            "広告": dates_ads.get(t["term_id"], set()),
            "GA4": dates_ga4.get(t["landing_page"], set()),
        }
        files = {"申込": "applications_daily.csv", "広告": "ads_daily.csv", "GA4": "ga4_daily.csv"}
        for label, existing in have.items():
            missing = [d for d in days if d not in existing]
            if missing:
                add("警告", files[label], f"{t['term_id']}: 募集期間中の{label}データが{len(missing)}日分ありません({'、'.join(_ranges(missing))})。")

    return pd.DataFrame(issues, columns=["重要度", "ファイル", "内容"])
