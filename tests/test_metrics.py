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

import master_edit as E  # noqa: E402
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

class PreviousTermComparisonTest(unittest.TestCase):
    """前回の募集回との比較(R-3)。経過日数をそろえた累計を、標準機能だけで数え直して比べる。"""

    @classmethod
    def setUpClass(cls):
        cls.master, cls.ga4, cls.ads, cls.apps = M.load_data()
        cls.as_of = cls.apps["date"].max()

    @staticmethod
    def ref_cumulative(term_id, days):
        """募集開始日から days 日目までの累計申込数(標準機能だけで計算)。"""
        term = next(r for r in read_csv("course_master.csv") if r["term_id"] == term_id)
        start = iso(term["recruitment_start"])
        total = 0
        for r in read_csv("applications_daily.csv"):
            if r["term_id"] == term_id and 0 <= (iso(r["date"]) - start).days < days:
                total += int(r["applications"])
        return total

    def test_previous_term_is_same_course_and_latest(self):
        self.assertEqual(M.previous_term(self.master, "A-2026A")["term_id"], "A-2026S")
        self.assertEqual(M.previous_term(self.master, "B-2026A")["term_id"], "B-2026S")

    def test_no_previous_term(self):
        for term in ["A-2026S", "B-2026S", "C-2026", "D-2026A", "E-2027S"]:
            table, summary = M.compare_with_previous(self.master, self.apps, term, self.as_of)
            self.assertIsNone(table)
            self.assertIsNone(summary)

    def test_numbers_match_independent_count(self):
        for term, prev in [("A-2026A", "A-2026S"), ("B-2026A", "B-2026S")]:
            table, s = M.compare_with_previous(self.master, self.apps, term, self.as_of)
            n = s["elapsed"]
            row = next(r for r in read_csv("course_master.csv") if r["term_id"] == prev)
            prev_days = (iso(row["recruitment_end"]) - iso(row["recruitment_start"])).days + 1
            self.assertEqual(s["cur_at"], self.ref_cumulative(term, n))
            self.assertEqual(s["prev_at"], self.ref_cumulative(prev, min(n, prev_days)))
            self.assertEqual(s["diff"], s["cur_at"] - s["prev_at"])
            self.assertEqual(table.loc[n - 1, "cur"], s["cur_at"])

    def test_aligned_by_elapsed_day_not_by_date(self):
        # 経過日数1日目は、それぞれの募集開始日の申込数どうしを比べている
        table, _ = M.compare_with_previous(self.master, self.apps, "B-2026A", self.as_of)
        self.assertEqual(table.loc[0, "cur"], self.ref_cumulative("B-2026A", 1))
        self.assertEqual(table.loc[0, "prev"], self.ref_cumulative("B-2026S", 1))

class FunnelTest(unittest.TestCase):
    """キーイベント別の分析(R-1)。段階ごとの件数と転換率を、標準機能だけで数え直して比べる。"""

    @classmethod
    def setUpClass(cls):
        cls.master, cls.ga4, cls.ads, cls.apps = M.load_data()

    def select(self, term_id):
        t = self.master[self.master["term_id"] == term_id].iloc[0]
        end = min(t["recruitment_end"], self.ga4["date"].max())
        return M.select_data(
            self.ga4, self.ads, t["landing_page"], t["course_id"],
            t["recruitment_start"], end, ALL_CHANNELS,
        )

    def test_stage_counts_and_rates_match_independent_count(self):
        for term_id in ["A-2026A", "D-2026A"]:
            term, _, _, ref = ref_channel_numbers(term_id)
            end = min(iso(term["recruitment_end"]), self.ga4["date"].max().date())
            if end != iso(term["recruitment_end"]):
                continue  # 募集中の回は、このテストでは期間が違うので除く(ref の終了日が先になる)
            g, a = self.select(term_id)
            total = M.with_total(M.summarize(g, a, ["channel"])).iloc[-1]
            st = M.funnel_stages(total)
            sessions = sum(v["sessions"] for v in ref.values())
            clicks = sum(v["form_start"] for v in ref.values())
            submits = sum(v["submit"] for v in ref.values())
            self.assertEqual(list(st["count"]), [sessions, clicks, submits])
            self.assertAlmostEqual(st.loc[1, "step_rate"], clicks / sessions, delta=TOLERANCE)
            self.assertAlmostEqual(st.loc[2, "step_rate"], submits / clicks, delta=TOLERANCE)
            self.assertAlmostEqual(st.loc[2, "overall_rate"], submits / sessions, delta=TOLERANCE)

    def test_lost_counts(self):
        st = M.funnel_stages({"sessions": 100, "form_start": 30, "submit": 6})
        self.assertEqual(st.loc[1, "lost"], 70)
        self.assertEqual(st.loc[2, "lost"], 24)
        self.assertTrue(st["lost"].isna().iloc[0])

    def test_zero_sessions_does_not_crash(self):
        st = M.funnel_stages({"sessions": 0, "form_start": 0, "submit": 0})
        self.assertTrue(st["step_rate"].isna().all())

    def test_trend_adds_up_to_channel_totals(self):
        g, a = self.select("A-2026A")
        by_channel = M.summarize(g, a, ["channel"]).set_index("channel")
        for freq in ["週", "日"]:
            trend = M.summarize(g, a, ["period", "channel"], freq)
            summed = trend.groupby("channel")[["sessions", "form_start", "submit"]].sum()
            for col in ["sessions", "form_start", "submit"]:
                self.assertTrue((summed[col] == by_channel[col]).all(), (freq, col))

class MasterEditTest(unittest.TestCase):
    """設定の書き換え(R-2)。チェック・バックアップ・元に戻す、が正しく働くこと。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        shutil.copytree(DATA, self.tmp / "data")
        self.dir = self.tmp / "data"
        self.path = self.dir / "course_master.csv"
        self.df = E.read_master(self.dir)
        self.when = dt.datetime(2026, 11, 29, 10, 0, 0)

    def test_current_master_has_no_problems(self):
        self.assertEqual(E.validate_master(self.df), [])

    def test_change_target_writes_only_that_row_and_makes_backup(self):
        before = self.path.read_text(encoding="utf-8")
        new = E.change_target(self.df, "D-2026A", 9500, 6500000)
        backup = E.write_master(new, self.dir, self.when)
        after = self.path.read_text(encoding="utf-8")
        self.assertEqual(backup.read_text(encoding="utf-8"), before)  # バックアップは変更前のまま
        changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0][0].startswith("C004,講座D,/course-d/,D-2026A"))
        self.assertTrue(changed[0][1].endswith(",9500,6500000"))
        self.assertEqual(len(before.splitlines()), len(after.splitlines()))

    def test_changed_target_is_used_by_the_app_calculation(self):
        E.write_master(E.change_target(self.df, "D-2026A", 18000, 6000000), self.dir, self.when)
        with mock.patch.object(M, "DATA_DIR", self.dir):
            master, _, _, apps = M.load_data()
        prog = M.goal_progress(master, apps, apps["date"].max()).set_index("term_id")
        self.assertEqual(prog.loc["D-2026A", "target"], 18000)
        self.assertAlmostEqual(prog.loc["D-2026A", "achieve"], 3840 / 18000, delta=TOLERANCE)

    def test_bad_values_are_rejected_and_file_is_untouched(self):
        before = self.path.read_bytes()
        bad = {
            "target 0": E.change_target(self.df, "D-2026A", 0, 6000000),
            "duplicate id": E.add_term(self.df, {**self.df.iloc[5].to_dict()}),
            "bad date": self.df.assign(recruitment_end=self.df["recruitment_end"].where(self.df["term_id"] != "D-2026A", "2026/11/30")),
            "end before start": self.df.assign(recruitment_end=self.df["recruitment_end"].where(self.df["term_id"] != "D-2026A", "2026-08-01")),
        }
        for name, frame in bad.items():
            with self.subTest(name):
                self.assertTrue(E.validate_master(frame))
                with self.assertRaises(ValueError):
                    E.write_master(frame, self.dir, self.when)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(E.list_backups(self.dir), [])  # 書き込まなかったので、バックアップも作らない

    def test_overlapping_terms_of_same_course_are_rejected(self):
        row = dict(self.df[self.df["term_id"] == "D-2026A"].iloc[0])
        row.update(term_id="D-2027S", term_name="2027 Spring", recruitment_start="2026-11-01",
                   recruitment_end="2027-01-31", course_start="2027-03-01")
        problems = E.validate_master(E.add_term(self.df, row))
        self.assertTrue(any("重なっています" in p for p in problems))

    def test_add_term_to_existing_course_and_new_course(self):
        row = dict(self.df[self.df["term_id"] == "A-2026A"].iloc[0])
        row.update(term_id="A-2027S", term_name="2027 Spring", recruitment_start="2027-01-15",
                   recruitment_end="2027-03-31", course_start="2027-04-20",
                   target_applications="9500", ad_budget_jpy="6500000")
        new = E.add_term(self.df, row)
        E.write_master(new, self.dir, self.when)
        self.assertEqual(len(E.read_master(self.dir)), len(self.df) + 1)
        self.assertEqual(M.__dict__["pd"].read_csv(self.path).iloc[-1]["term_id"], "A-2027S")

        course = dict(course_id="C006", course_name="講座F", landing_page="/course-f/", term_id="F-2027S",
                      term_name="2027 Spring", recruitment_start="2027-02-01", recruitment_end="2027-04-10",
                      course_start="2027-04-27", target_applications="4000", ad_budget_jpy="2000000")
        self.assertEqual(E.validate_master(E.add_term(self.df, course)), [])
        # LPのパスが他の講座と同じなら、エラー
        clash = {**course, "landing_page": "/course-a/"}
        self.assertTrue(any("複数の講座が使っています" in p for p in E.validate_master(E.add_term(self.df, clash))))

    def test_restore_returns_to_previous_content_and_keeps_a_backup(self):
        original = self.path.read_bytes()
        backup = E.write_master(E.change_target(self.df, "D-2026A", 9500, 6000000), self.dir, self.when)
        self.assertNotEqual(self.path.read_bytes(), original)
        E.restore_backup(backup, self.dir, self.when)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(len(E.list_backups(self.dir)), 2)  # 戻す前の状態も残る

    def test_two_saves_in_the_same_second_do_not_overwrite_backup(self):
        E.write_master(E.change_target(self.df, "D-2026A", 9100, 6000000), self.dir, self.when)
        E.write_master(E.change_target(self.df, "D-2026A", 9200, 6000000), self.dir, self.when)
        self.assertEqual(len(set(E.list_backups(self.dir))), 2)

    def test_diff_rows(self):
        new = E.change_target(self.df, "D-2026A", 9500, 6000000)
        self.assertEqual(
            E.diff_rows(self.df, new),
            [{"募集回": "D-2026A", "項目": "target_applications", "変更前": "9000", "変更後": "9500"}],
        )
        self.assertEqual(E.diff_rows(self.df, self.df), [])

if __name__ == "__main__":
    unittest.main()
