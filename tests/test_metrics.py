"""数値の正しさの自動テスト(M-5)。

画面と同じ数値を、pandasを使わない別の方法(Pythonの標準機能だけで、CSVを1行ずつ足し算)で
計算し直して、metrics.py の結果と一致するかを確かめる。

実行:  python -m unittest discover -s tests -v
"""
import csv
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import data_update as U  # noqa: E402
import insights as I  # noqa: E402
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

class InsightsTest(unittest.TestCase):
    """インサイトの自動要約(O-2)。数字の計算と、要約の数字のチェックが正しく働くこと。"""

    @classmethod
    def setUpClass(cls):
        cls.master, cls.ga4, cls.ads, cls.apps = M.load_data()
        cls.as_of = cls.apps["date"].max()
        cls.facts = I.build_facts(cls.master, cls.ga4, cls.ads, cls.apps, "D-2026A", cls.as_of)

    def ref_week(self, term_id, start, end):
        """期間の合計(LP到達・フォーム開始・本申込・有料チャネルの本申込・広告費)を標準機能だけで数える。"""
        term = next(r for r in read_csv("course_master.csv") if r["term_id"] == term_id)
        out = dict(sessions=0, form_start=0, submit=0, paid_submit=0, cost=0)
        for r in read_csv("ga4_daily.csv"):
            if r["landingPage"] == term["landing_page"] and start <= ga4_date(r["date"]) <= end:
                out["sessions"] += int(r["sessions"])
                out["form_start"] += int(r["keyEvents_form_start"])
                out["submit"] += int(r["keyEvents_application_submit"])
                if r["sessionDefaultChannelGroup"] in ("Paid Search", "Paid Social"):
                    out["paid_submit"] += int(r["keyEvents_application_submit"])
        for r in read_csv("ads_daily.csv"):
            if r["course_id"] == term["course_id"] and start <= iso(r["date"]) <= end:
                out["cost"] += int(r["cost_jpy"])
        return out

    def test_week_numbers_match_independent_count(self):
        last = self.as_of.date()
        cur = self.ref_week("D-2026A", last - dt.timedelta(days=6), last)
        prev = self.ref_week("D-2026A", last - dt.timedelta(days=13), last - dt.timedelta(days=7))
        w = self.facts["week"]
        for key in ["sessions", "form_start", "submit", "cost"]:
            self.assertEqual(w["cur"][key], cur[key], key)
            self.assertEqual(w["prev"][key], prev[key], key)
        self.assertEqual(w["submit_diff"], cur["submit"] - prev["submit"])
        self.assertAlmostEqual(w["cur"]["cvr_all"], round(cur["submit"] / cur["sessions"] * 100, 2), delta=1e-9)
        self.assertAlmostEqual(w["cur"]["cpa"], round(cur["cost"] / cur["paid_submit"]), delta=1e-9)

    def test_goal_numbers_match_screen(self):
        prog = M.goal_progress(self.master, self.apps, self.as_of).set_index("term_id").loc["D-2026A"]
        g = self.facts["goal"]
        self.assertEqual(g["actual"], prog["actual"])
        self.assertAlmostEqual(g["achieve"], round(prog["achieve"] * 100, 1), delta=1e-9)
        self.assertEqual(g["judgement"], prog["judgement"])

    def test_rule_based_summary_passes_the_check_for_every_term(self):
        for term in self.master["term_id"]:
            facts = I.build_facts(self.master, self.ga4, self.ads, self.apps, term, self.as_of)
            self.assertEqual(I.verify_summary(I.rule_based_summary(facts), facts), [], term)

    def test_check_catches_wrong_numbers_and_unknown_channels(self):
        text = I.rule_based_summary(self.facts)
        achieve = f"{self.facts['goal']['achieve']:.1f}%"
        self.assertTrue(I.verify_summary(text.replace(achieve, "47.2%"), self.facts))
        self.assertTrue(I.verify_summary(text + " 来週は約500件増える見込みです。", self.facts))
        self.assertTrue(I.verify_summary("Referral が好調です。", {**self.facts, "channels": self.facts["channels"][:1]}))

    def test_dates_and_wording_are_not_treated_as_numbers(self):
        text = "2026年10月31日(10/31)時点で、1日あたり約172件、(1)の点です。"
        self.assertEqual(I.verify_summary(text, self.facts), [])

    def test_llm_text_with_correct_numbers_is_used(self):
        good = I.rule_based_summary(self.facts) + "\nよい流れです。"
        result = I.summarize_with_check(self.facts, use_llm=True, client=FakeBedrock(good))
        self.assertEqual(result["source"], "llm")
        self.assertEqual(result["problems"], [])

    def test_llm_text_with_wrong_number_falls_back_to_rule_based(self):
        bad = I.rule_based_summary(self.facts).replace("368件", "386件")
        result = I.summarize_with_check(self.facts, use_llm=True, client=FakeBedrock(bad))
        self.assertEqual(result["source"], "rule")
        self.assertTrue(result["problems"])
        self.assertEqual(result["text"], I.rule_based_summary(self.facts))

    def test_llm_error_falls_back_to_rule_based(self):
        result = I.summarize_with_check(self.facts, use_llm=True, client=FakeBedrock(error=RuntimeError("no credentials")))
        self.assertEqual(result["source"], "rule")
        self.assertIn("no credentials", result["llm_error"])

    def test_no_llm_call_when_not_requested(self):
        client = FakeBedrock("x")
        I.summarize_with_check(self.facts, use_llm=False, client=client)
        self.assertEqual(client.calls, 0)

    def test_prompt_contains_only_calculated_facts(self):
        prompt = I.build_prompt(self.facts)
        self.assertIn("講座D", prompt)
        self.assertIn("計算し直さない", prompt)
        for secret in ["AWS_SECRET", "aws_access_key", "password"]:
            self.assertNotIn(secret.lower(), prompt.lower())

    def test_real_llm_written_samples(self):
        """LLM(Claude)が、facts だけを材料に書いた文章の見本で、チェックを確かめる。

        good: 数字がすべて合っている文章は、問題なしと判定される
        wrong_number: 数字をわざと間違えた文章は、すべての間違いが見つかる
        invented: 計算結果にない数字や、原因・予測の言い回しが入った文章は、問題ありと判定される
        """
        folder = ROOT / "tests" / "llm_samples"
        read = lambda name: (folder / f"D-2026A_{name}.txt").read_text(encoding="utf-8")
        self.assertEqual(I.verify_summary(read("good"), self.facts), [])
        wrong = I.verify_summary(read("wrong_number"), self.facts)
        for token in ["47.2", "13.8", "1,400", "386"]:
            self.assertTrue(any(token in p for p in wrong), token)
        invented = I.verify_summary(read("invented"), self.facts)
        self.assertTrue(any("500" in p for p in invented))
        self.assertTrue(any("見込み" in p for p in invented))

    def test_known_limit_swapped_numbers_are_not_detected(self):
        """既知の限界: 計算結果にある別の数字と取り違えた文章は、検出できない(資料にも書いてある)。"""
        swapped = "達成率は61.0%で、標準は42.7%です。"
        self.assertEqual(I.verify_summary(swapped, self.facts), [])

    def test_gemini_request_and_response_without_real_network(self):
        sent = {}

        def fake_post(url, headers, body):
            sent.update(url=url, headers=headers, body=body)
            return {"candidates": [{"content": {"parts": [{"text": "考え中", "thought": True}, {"text": "要約です。"}]}, "finishReason": "STOP"}]}

        text = I.gemini_summary(self.facts, api_key="TEST-KEY-123", model="gemini-test", post=fake_post)
        self.assertEqual(text, "要約です。")  # 思考のメモは含めない
        self.assertIn("models/gemini-test:generateContent", sent["url"])
        self.assertEqual(sent["headers"], {"x-goog-api-key": "TEST-KEY-123"})
        self.assertIn("講座D", sent["body"]["contents"][0]["parts"][0]["text"])
        self.assertNotIn("TEST-KEY-123", sent["url"] + json.dumps(sent["body"], ensure_ascii=False))  # キーは本文・URLに入れない
        self.assertNotIn("generationConfig", sent["body"])  # temperature などは送らない

    def test_gemini_without_key_or_empty_answer_raises(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                I.gemini_summary(self.facts, post=lambda *a: {})
        with self.assertRaises(RuntimeError):
            I.gemini_summary(self.facts, api_key="k", post=lambda *a: {"candidates": []})
        with self.assertRaises(RuntimeError):
            I.gemini_summary(self.facts, api_key="k", post=lambda *a: {"candidates": [{"content": {"parts": []}}]})

    def test_gemini_text_goes_through_the_number_check(self):
        bad = I.rule_based_summary(self.facts).replace("368件", "386件")
        generate = lambda f: I.gemini_summary(f, api_key="k", post=lambda *a: {"candidates": [{"content": {"parts": [{"text": bad}]}}]})
        result = I.summarize_with_check(self.facts, use_llm=True, generate=generate)
        self.assertEqual(result["source"], "rule")
        self.assertTrue(result["problems"])

    def test_providers_follow_environment(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn("Google Gemini", I.available_providers())
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}, clear=True):
            self.assertIn("Google Gemini", I.available_providers())

    def test_real_gemini_output_passes_and_disclaimer_is_not_speculation(self):
        """実際にGemini(gemini-3.5-flash-lite)が返した文章。「原因はデータからは分かりません」は推測ではないので、問題にしない。"""
        text = (ROOT / "tests" / "llm_samples" / "D-2026A_gemini_real.txt").read_text(encoding="utf-8")
        self.assertEqual(I.verify_summary(text, self.facts), [])
        self.assertTrue(I.verify_summary("原因はキャンペーンです。", self.facts))
        self.assertEqual(I.verify_summary("原因はデータからは分かりません。", self.facts), [])

    def test_prompt_has_glossary_and_japanese_headings(self):
        """英語の項目名が文章に出ないよう、項目の意味と見出しをプロンプトで指示している。"""
        prompt = I.build_prompt(self.facts)
        for word in ["goal.gap_pt = ペース差", "focus = 注力すべきチャネル", "【目標に対する状況】", "【注力すべきチャネル】", "【特筆すべき変化】", "ジャッジメント"]:
            self.assertIn(word, prompt)
        self.assertIn("D-2026A", prompt)  # 数値データも含まれている

    def test_not_enough_days_for_week_comparison(self):
        facts = I.build_facts(self.master, self.ga4, self.ads, self.apps, "E-2027S", pd.Timestamp("2026-10-05"))
        self.assertIsNone(facts["week"])
        self.assertIn("前の週との比較はまだできません", I.rule_based_summary(facts))


class ForecastTest(unittest.TestCase):
    """O-3 着地予測。"""

    @classmethod
    def setUpClass(cls):
        cls.master, cls.ga4, cls.ads, cls.apps = M.load_data()[:4]
        cls.as_of = cls.apps["date"].max()

    def test_forecast_formula(self):
        grid = [0.0, 0.5, 1.0]
        curve = [0.0, 0.4, 1.0]
        self.assertAlmostEqual(M.forecast_from_progress(2000, 0.5, grid, curve), 5000)
        self.assertIsNone(M.forecast_from_progress(0, 0.0, grid, curve))

    def test_only_ongoing_terms_are_forecast(self):
        self.assertIsNone(M.forecast_final(self.master, self.apps, "A-2026S", self.as_of))
        f = M.forecast_final(self.master, self.apps, "D-2026A", self.as_of)
        self.assertIsNotNone(f)
        self.assertGreater(f["forecast"], f["actual"])
        self.assertAlmostEqual(f["forecast_rate"], f["forecast"] / f["target"])

    def test_exclude_removes_own_term_from_curve(self):
        _, c_all = M.standard_curve(self.master, self.apps, self.as_of)
        _, c_ex = M.standard_curve(self.master, self.apps, self.as_of, exclude="A-2026S")
        self.assertFalse((c_all == c_ex).all())

    def test_backtest_shape_and_accuracy(self):
        bt = M.backtest_forecast(self.master, self.apps, self.as_of)
        self.assertEqual(set(bt["term_id"]), {"A-2026S", "A-2026A", "B-2026S", "B-2026A", "C-2026"})
        self.assertEqual(len(bt), 5 * 4)
        s = M.backtest_summary(bt)
        self.assertTrue((s["mean_abs"] < 0.05).all())
        self.assertTrue((s["mean_abs"] < s["recent7_mean_abs"]).all())
        self.assertLess(s.loc[0.9, "max_abs"], 0.05)


class DataUpdateTest(unittest.TestCase):
    """画面からのCSVアップロード(チェックしてから反映)。本物のdataは書き換えない。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / "data"
        shutil.copytree(M.DATA_DIR, self.dir, ignore=shutil.ignore_patterns("backup"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.apps_text = (self.dir / "applications_daily.csv").read_text(encoding="utf-8-sig")

    def test_valid_upload_can_be_applied_with_backup(self):
        lines = self.apps_text.strip().splitlines()
        last = lines[-1].split(",")
        new_day = (pd.Timestamp(last[0]) + pd.Timedelta(days=1)).strftime("%Y-%m-%d")
        new = "\n".join(lines + [",".join([new_day] + last[1:])]) + "\n"
        uploads = {"applications_daily.csv": new.encode("utf-8")}
        staged = U.stage(uploads, self.dir)
        self.assertEqual(staged["problems"], [])
        self.assertEqual(staged["after"]["applications_daily.csv"][0], staged["before"]["applications_daily.csv"][0] + 1)
        backup = U.apply_upload(uploads, self.dir, now=dt.datetime(2026, 11, 29, 12, 0, 0))
        self.assertEqual((backup / "applications_daily.csv").read_text(encoding="utf-8-sig"), self.apps_text)
        self.assertEqual((self.dir / "applications_daily.csv").read_bytes(), uploads["applications_daily.csv"])

    def test_duplicate_rows_are_blocked_and_nothing_changes(self):
        lines = self.apps_text.strip().splitlines()
        bad = ("\n".join(lines + [lines[-1]]) + "\n").encode("utf-8")
        staged = U.stage({"applications_daily.csv": bad}, self.dir)
        self.assertFalse(U.can_apply(staged))
        with self.assertRaises(ValueError):
            U.apply_upload({"applications_daily.csv": bad}, self.dir)
        self.assertEqual((self.dir / "applications_daily.csv").read_text(encoding="utf-8-sig"), self.apps_text)
        self.assertFalse((self.dir / "backup").exists())

    def test_missing_column_and_unknown_names(self):
        staged = U.stage({"applications_daily.csv": b"date,term_id\n2026-01-01,A-2026S\n", "memo.csv": b"x"}, self.dir)
        self.assertTrue(any("applications" in p for p in staged["problems"]))
        self.assertEqual(staged["unknown"], ["memo.csv"])
        self.assertFalse(U.can_apply(staged))

    def test_no_known_files(self):
        staged = U.stage({"other.csv": b"a"}, self.dir)
        self.assertEqual(staged["accepted"], [])
        self.assertFalse(U.can_apply(staged))

    def test_typed_api_key_and_model_are_used_for_gemini(self):
        seen = {}

        def fake_post(url, headers, body):
            seen.update(url=url, key=headers["x-goog-api-key"])
            return {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}

        providers = I.available_providers(api_key="typed-key", model="gemini-test")
        with mock.patch.object(I, "_http_post", fake_post), mock.patch.object(I, "build_prompt", lambda f: "p"):
            self.assertEqual(providers["Google Gemini"]({}), "ok")
        self.assertEqual(seen["key"], "typed-key")
        self.assertIn("gemini-test", seen["url"])


class FakeBedrock:
    """Amazon Bedrock の代わりをする、テスト用の部品(本物には接続しない)。"""

    def __init__(self, text="", error=None):
        self.text, self.error, self.calls = text, error, 0

    def converse(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return {"output": {"message": {"content": [{"text": self.text}]}}}

if __name__ == "__main__":
    unittest.main()
