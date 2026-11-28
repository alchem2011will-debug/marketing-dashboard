"""数値の正しさの自動テスト(M-5)。

画面と同じ数値を、pandasを使わない別の方法(Pythonの標準機能だけで、CSVを1行ずつ足し算)で
計算し直して、metrics.py の結果と一致するかを確かめる。

実行:  python -m unittest discover -s tests -v
"""
import csv
import datetime as dt
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import metrics as M  # noqa: E402

DATA = ROOT / "data"
ALL_CHANNELS = ["Direct", "Organic Search", "Organic Social", "Paid Search", "Paid Social", "Referral", "Unassigned"]
TOLERANCE = 1e-9  # 率の許容誤差(件数・金額は完全一致)
CURVE_TOLERANCE = 1e-4  # 標準達成率の許容誤差(1%刻みの近似のため。0.01pt)


# ---------- 別の方法(標準機能だけ)で計算するための小さな道具 ----------
def read_csv(name):
    with open(DATA / name, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def iso(text):
    return dt.date.fromisoformat(text)


def ga4_date(text):
    return dt.datetime.strptime(text, "%Y%m%d").date()


def ref_channel_numbers(term_id):
    """募集回の募集期間について、チャネル別の合計を、標準機能だけで数える。"""
    term = next(r for r in read_csv("course_master.csv") if r["term_id"] == term_id)
    start, end = iso(term["recruitment_start"]), iso(term["recruitment_end"])
    out = {c: dict(sessions=0, form_start=0, submit=0, cost=0, platform_cv=0) for c in ALL_CHANNELS}
    for r in read_csv("ga4_daily.csv"):
        if r["landingPage"] == term["landing_page"] and start <= ga4_date(r["date"]) <= end:
            o = out[r["sessionDefaultChannelGroup"]]
            o["sessions"] += int(r["sessions"])
            o["form_start"] += int(r["keyEvents_form_start"])
            o["submit"] += int(r["keyEvents_application_submit"])
    for r in read_csv("ads_daily.csv"):
        if r["course_id"] == term["course_id"] and start <= iso(r["date"]) <= end:
            channel = "Paid Search" if r["platform"] == "Google広告" else "Paid Social"
            out[channel]["cost"] += int(r["cost_jpy"])
            out[channel]["platform_cv"] += int(r["platform_conversions"])
    return term, start, end, out


def divide(a, b):
    return a / b if b else None


class ScreenNumbersTest(unittest.TestCase):
    """画面(app.py)に出る、チャネル別の表と合計の数字。"""

    @classmethod
    def setUpClass(cls):
        cls.master, cls.ga4, cls.ads, cls.apps = M.load_data()

    def screen_table(self, term_id):
        t = self.master[self.master["term_id"] == term_id].iloc[0]
        g, a = M.select_data(
            self.ga4, self.ads, t["landing_page"], t["course_id"],
            t["recruitment_start"], t["recruitment_end"], ALL_CHANNELS,
        )
        by_channel = M.summarize(g, a, ["channel"])
        return M.with_total(by_channel).set_index("channel")

    def check_term(self, term_id):
        _, _, _, ref = ref_channel_numbers(term_id)
        table = self.screen_table(term_id)
        for channel, r in ref.items():
            row = table.loc[channel]
            # 件数・金額は完全に一致
            self.assertEqual(row["sessions"], r["sessions"], f"{term_id} {channel} sessions")
            self.assertEqual(row["form_start"], r["form_start"], f"{term_id} {channel} form_start")
            self.assertEqual(row["submit"], r["submit"], f"{term_id} {channel} submit")
            self.assertEqual(row["cost"], r["cost"], f"{term_id} {channel} cost")
            self.assertEqual(row["platform_cv"], r["platform_cv"], f"{term_id} {channel} platform_cv")
            # 率は、別の計算と誤差1e-9以内で一致
            for key, num, den in [("cvr1", "form_start", "sessions"), ("cvr2", "submit", "form_start"), ("cvr_all", "submit", "sessions")]:
                expected = divide(r[num], r[den])
                if expected is None:
                    self.assertTrue(pd.isna(row[key]))
                else:
                    self.assertAlmostEqual(row[key], expected, delta=TOLERANCE, msg=f"{term_id} {channel} {key}")
            if channel in M.PAID_CHANNELS:  # CPAは有料チャネルだけ
                self.assertAlmostEqual(row["cpa"], r["cost"] / r["submit"], delta=1e-6)
                self.assertAlmostEqual(row["cpa_ref"], r["cost"] / r["platform_cv"], delta=1e-6)
            else:
                self.assertTrue(pd.isna(row["cpa"]), f"{channel}のCPAは計算しない")

        # 合計の行: チャネルごとの値の平均ではなく、合計した数から計算し直した値
        total = {k: sum(r[k] for r in ref.values()) for k in ("sessions", "form_start", "submit", "cost", "platform_cv")}
        paid_submit = sum(ref[c]["submit"] for c in M.PAID_CHANNELS)
        row = table.loc["合計"]
        self.assertEqual(row["sessions"], total["sessions"])
        self.assertAlmostEqual(row["cvr1"], total["form_start"] / total["sessions"], delta=TOLERANCE)
        self.assertAlmostEqual(row["cpa"], total["cost"] / paid_submit, delta=1e-6)
        mean_of_channel_cvr = table.drop("合計")["cvr1"].mean()
        self.assertNotAlmostEqual(row["cvr1"], mean_of_channel_cvr, places=4, msg="合計は平均で計算してはいけない")

    def test_A_2026A(self):
        self.check_term("A-2026A")

    def test_B_2026A_over_budget_term(self):
        self.check_term("B-2026A")

    def test_D_2026A_ongoing(self):
        self.check_term("D-2026A")

    def test_all_terms_total_sessions(self):
        for term_id in self.master["term_id"]:
            self.check_term(term_id)

    def test_known_values_shown_on_screen(self):
        """画面で確認した値(Excelとの照合に使う値)が、変わっていないこと。"""
        table = self.screen_table("A-2026A")
        self.assertEqual(table.loc["Paid Search", "sessions"], 42833)
        self.assertEqual(table.loc["Paid Search", "form_start"], 10349)
        self.assertEqual(table.loc["Paid Search", "submit"], 2078)
        self.assertEqual(table.loc["Paid Search", "cost"], 3497641)
        self.assertEqual(round(table.loc["合計", "cpa"]), 1672)

    def test_weekly_numbers_add_up_to_total(self):
        """週ごとの数字を足すと、期間全体の数字に一致する(週にまとめる処理で数が増減しない)。"""
        t = self.master[self.master["term_id"] == "A-2026A"].iloc[0]
        g, a = M.select_data(self.ga4, self.ads, t["landing_page"], t["course_id"], t["recruitment_start"], t["recruitment_end"], ALL_CHANNELS)
        weekly = M.summarize(g, a, ["period", "channel"], "週")
        daily = M.summarize(g, a, ["period", "channel"], "日")
        whole = M.summarize(g, a, ["channel"])
        for col in ("sessions", "form_start", "submit", "cost"):
            self.assertEqual(weekly[col].sum(), whole[col].sum(), col)
            self.assertEqual(daily[col].sum(), whole[col].sum(), col)

    def test_dates_are_aligned(self):
        """GA4だけ 20251101 形式の日付を、他と同じ日付に読めている。"""
        raw = read_csv("ga4_daily.csv")
        self.assertEqual(self.ga4["date"].min().date(), min(ga4_date(r["date"]) for r in raw))
        self.assertEqual(self.ga4["date"].max().date(), max(ga4_date(r["date"]) for r in raw))


def ref_goal_progress(term_id, as_of):
    """目標進捗を、標準機能だけで計算する(標準達成率は、過去の募集回の平均カーブを自前で補間)。"""
    master = read_csv("course_master.csv")
    apps = read_csv("applications_daily.csv")

    def daily(tid):
        d = {}
        for r in apps:
            if r["term_id"] == tid:
                d[iso(r["date"])] = d.get(iso(r["date"]), 0) + int(r["applications"])
        return d

    # 終了した募集回の、経過率 → 累計の割合
    curves = []
    for m in master:
        s, e = iso(m["recruitment_start"]), iso(m["recruitment_end"])
        if e >= as_of:
            continue
        d, n = daily(m["term_id"]), (e - s).days + 1
        total = sum(d.values())
        points, cum = [(0.0, 0.0)], 0
        for i in range(n):
            cum += d.get(s + dt.timedelta(days=i), 0)
            points.append(((i + 1) / n, cum / total))
        curves.append(points)

    def curve_at(x):
        values = []
        for points in curves:
            for (x0, y0), (x1, y1) in zip(points, points[1:]):
                if x0 <= x <= x1:
                    values.append(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
                    break
        return sum(values) / len(values)

    m = next(r for r in master if r["term_id"] == term_id)
    s, e, target = iso(m["recruitment_start"]), iso(m["recruitment_end"]), int(m["target_applications"])
    n = (e - s).days + 1
    elapsed = n if as_of > e else (as_of - s).days + 1
    actual = sum(v for day, v in daily(term_id).items() if day <= as_of)
    expected = curve_at(elapsed / n)
    return actual, actual / target, elapsed / n, expected, actual / target - expected


class GoalProgressTest(unittest.TestCase):
    def test_every_term(self):
        master, _, _, apps = M.load_data()
        as_of = apps["date"].max()
        progress = M.goal_progress(master, apps, as_of).set_index("term_id")
        for term_id in master["term_id"]:
            actual, achieve, elapsed_rate, expected, gap = ref_goal_progress(term_id, as_of.date())
            row = progress.loc[term_id]
            self.assertEqual(row["actual"], actual, term_id)
            self.assertAlmostEqual(row["achieve"], achieve, delta=TOLERANCE, msg=term_id)
            self.assertAlmostEqual(row["elapsed_rate"], elapsed_rate, delta=TOLERANCE, msg=term_id)
            # 標準達成率は、画面側が速さのために平均カーブを1%刻みにそろえて計算している。
            # 厳密な計算とのずれは約0.003ptなので、許容誤差は1e-4(0.01pt)とする。
            self.assertAlmostEqual(row["expected"], expected, delta=CURVE_TOLERANCE, msg=term_id)
            self.assertAlmostEqual(row["gap"], gap, delta=CURVE_TOLERANCE, msg=term_id)

    def test_judgement_thresholds(self):
        self.assertEqual(M.judge("募集中", 0.5, -0.1000), "遅れ")
        self.assertEqual(M.judge("募集中", 0.5, -0.0999), "注意")
        self.assertEqual(M.judge("募集中", 0.5, -0.0500), "注意")
        self.assertEqual(M.judge("募集中", 0.5, -0.0499), "順調")
        self.assertEqual(M.judge("終了", 1.00, 0), "達成")
        self.assertEqual(M.judge("終了", 0.99, 0), "未達")

    def test_expected_judgements_on_dummy_data(self):
        master, _, _, apps = M.load_data()
        progress = M.goal_progress(master, apps, apps["date"].max()).set_index("term_id")
        self.assertEqual(progress.loc["D-2026A", "judgement"], "遅れ")
        self.assertEqual(progress.loc["E-2027S", "judgement"], "順調")
        self.assertEqual(progress.loc["D-2026A", "actual"], 3840)
        self.assertEqual(progress.loc["E-2027S", "actual"], 1980)


class ValidationTest(unittest.TestCase):
    """データ更新時のチェックが、わざと入れた問題を見つけること(と、問題がなければ誤報しないこと)。"""

    def setUp(self):
        self.master, self.ga4, self.ads, self.apps = (d.copy() for d in M.load_data())

    def issues(self):
        return M.validate_data(self.master, self.ga4, self.ads, self.apps)

    def contains(self, level, text):
        df = self.issues()
        return bool(((df["重要度"] == level) & df["内容"].str.contains(text, regex=False)).any())

    def test_dummy_data_only_has_known_ad_gap(self):
        df = self.issues()
        self.assertEqual(set(df["重要度"]), {"警告"})
        self.assertEqual(len(df), 3)
        self.assertTrue(df["内容"].str.contains("2026-08-25").all())

    def test_duplicate_rows(self):
        self.apps = pd.concat([self.apps, self.apps.iloc[[5]]])
        self.assertTrue(self.contains("エラー", "重複"))

    def test_negative_values(self):
        self.apps.loc[self.apps.index[3], "applications"] = -1
        self.assertTrue(self.contains("エラー", "マイナス"))

    def test_unknown_term(self):
        extra = pd.DataFrame([{"date": pd.Timestamp("2026-10-31"), "course_id": "C999", "term_id": "Z-0", "applications": 1}])
        self.apps = pd.concat([self.apps, extra])
        self.assertTrue(self.contains("エラー", "Z-0"))

    def test_missing_days(self):
        drop = (self.apps["term_id"] == "D-2026A") & self.apps["date"].between("2026-10-10", "2026-10-12")
        self.apps = self.apps[~drop]
        self.assertTrue(self.contains("警告", "2026-10-10〜2026-10-12"))

    def test_funnel_inconsistency(self):
        self.ga4.loc[self.ga4.index[0], "form_start"] = 10**6
        self.assertTrue(self.contains("警告", "LP到達"))

    def test_last_day_mismatch(self):
        self.ga4 = self.ga4[self.ga4["date"] < "2026-10-31"]
        self.assertTrue(self.contains("警告", "最終日がそろっていません"))


class FileCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for f in DATA.glob("*.csv"):
            shutil.copy(f, self.tmp)
        patcher = mock.patch.object(M, "DATA_DIR", self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_ok(self):
        self.assertEqual(M.check_files(), [])

    def test_missing_file(self):
        (self.tmp / "ads_daily.csv").unlink()
        self.assertTrue(any("ads_daily.csv が data フォルダにありません" in p for p in M.check_files()))

    def test_missing_column(self):
        df = pd.read_csv(self.tmp / "ads_daily.csv").rename(columns={"cost_jpy": "cost"})
        df.to_csv(self.tmp / "ads_daily.csv", index=False)
        self.assertTrue(any("cost_jpy" in p for p in M.check_files()))

    def test_excel_bom_is_accepted(self):
        p = self.tmp / "course_master.csv"
        p.write_bytes(b"\xef\xbb\xbf" + p.read_bytes())
        self.assertEqual(M.check_files(), [])
        self.assertEqual(len(M.load_data()[0]), 7)

    def test_shift_jis_is_reported(self):
        p = self.tmp / "course_master.csv"
        p.write_bytes(p.read_text(encoding="utf-8").encode("cp932"))
        self.assertTrue(any("course_master.csv を読み込めません" in x for x in M.check_files()))


if __name__ == "__main__":
    unittest.main()
