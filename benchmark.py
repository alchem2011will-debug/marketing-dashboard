"""表示の速さ・データ量への耐性を測るスクリプト(M-5)。

使い方:
    python benchmark.py            # 今のデータ(ダミーデータ)で測る
    python benchmark.py 10         # 講座数を10倍にして測る
    python benchmark.py 10 3       # 講座数を10倍、期間を3倍(3年分)にして測る

測る内容:
  A. 計算の部分(metrics.py): 読み込み・チェック・絞り込み1回分の集計・目標進捗の計算
  B. 画面(Streamlitの画面を、ブラウザなしで実際に動かした時間)
     ブラウザの表示や通信の時間は含みません(サーバー側で画面を作るのにかかる時間です)。
     「初回表示(キャッシュなし)」= CSVを更新した直後に最初に開いたとき(データの読み込みとチェックを含む)
     「表示(キャッシュあり)」   = 2回目以降(読み込んだデータを覚えているとき)
結果は「中央値」と「75パーセンタイル(10回のうち遅いほうから3番目)」で表示します。
"""
import logging
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

import metrics as M

REPEAT = 10

# Streamlitの画面なしで動かしたときに出る、害のない警告を表示しない
for _name in list(logging.root.manager.loggerDict) + ["streamlit"]:
    if _name.startswith("streamlit"):
        logging.getLogger(_name).setLevel(logging.ERROR)


def make_scaled_data(src, dst, course_factor, year_factor):
    """ダミーデータを複製して、講座数を course_factor 倍、期間を year_factor 倍に増やす。"""
    dst.mkdir(parents=True, exist_ok=True)
    master = pd.read_csv(src / "course_master.csv", encoding="utf-8-sig")
    ga4 = pd.read_csv(src / "ga4_daily.csv", encoding="utf-8-sig")
    ads = pd.read_csv(src / "ads_daily.csv", encoding="utf-8-sig")
    apps = pd.read_csv(src / "applications_daily.csv", encoding="utf-8-sig")
    ga4["date"] = pd.to_datetime(ga4["date"].astype(str), format="%Y%m%d")

    parts = {"master": [], "ga4": [], "ads": [], "apps": []}
    for c in range(course_factor):
        for y in range(year_factor):
            tag = "" if (c == 0 and y == 0) else f"_x{c}y{y}"
            shift = pd.Timedelta(days=364 * y)  # 52週ぶん(曜日をそろえる)
            m = master.copy()
            m["course_id"] += tag
            m["term_id"] += tag
            m["landing_page"] = m["landing_page"].str.rstrip("/") + tag + "/"
            for col in ["recruitment_start", "recruitment_end", "course_start"]:
                m[col] = (pd.to_datetime(m[col]) + shift).dt.strftime("%Y-%m-%d")
            g = ga4.copy()
            g["landingPage"] = g["landingPage"].str.rstrip("/") + tag + "/"
            g["date"] = (g["date"] + shift).dt.strftime("%Y%m%d")
            a = ads.copy()
            a["course_id"] += tag
            a["term_id"] += tag
            a["campaign_name"] += tag
            a["date"] = (pd.to_datetime(a["date"]) + shift).dt.strftime("%Y-%m-%d")
            p = apps.copy()
            p["course_id"] += tag
            p["term_id"] += tag
            p["date"] = (pd.to_datetime(p["date"]) + shift).dt.strftime("%Y-%m-%d")
            for k, v in zip(parts, [m, g, a, p]):
                parts[k].append(v)
    names = {"master": "course_master.csv", "ga4": "ga4_daily.csv", "ads": "ads_daily.csv", "apps": "applications_daily.csv"}
    for k, frames in parts.items():
        pd.concat(frames).to_csv(dst / names[k], index=False, encoding="utf-8")


def timeit(fn, repeat=REPEAT):
    """fn を repeat 回実行して、かかった秒数のリストを返す。"""
    out = []
    for _ in range(repeat):
        t = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t)
    return out


def summary(times):
    s = pd.Series(times)
    return s.median(), s.quantile(0.75)


def report(rows, title):
    print(f"\n## {title}")
    print(f"{'項目':<46}{'中央値(秒)':>12}{'75%値(秒)':>12}")
    for name, times in rows:
        med, p75 = summary(times)
        print(f"{name:<46}{med:>12.3f}{p75:>12.3f}")


def bench_functions():
    """A. metrics.py の計算にかかる時間。"""
    master, ga4, ads, apps = M.load_data()
    course = master["course_name"].iloc[0]
    lp = master.loc[master["course_name"] == course, "landing_page"].iloc[0]
    cid = master.loc[master["course_name"] == course, "course_id"].iloc[0]
    as_of = apps["date"].max()

    def one_filter():
        g = ga4[(ga4["landing_page"] == lp) & (ga4["date"] >= "2025-01-01")]
        a = ads[(ads["course_id"] == cid) & (ads["date"] >= "2025-01-01")]
        M.with_total(M.summarize(g, a, ["channel"]))
        M.summarize(g, a, ["period", "channel"], "週")

    rows = [
        ("CSVの読み込み(4ファイル)", timeit(M.load_data, 5)),
        ("データのチェック", timeit(lambda: M.validate_data(master, ga4, ads, apps), 5)),
        ("絞り込み1回分の集計(表+グラフ)", timeit(one_filter)),
        ("目標進捗の計算", timeit(lambda: M.goal_progress(master, apps, as_of))),
    ]
    report(rows, "A. 計算(metrics.py)")
    print(f"データ量: GA4 {len(ga4):,}行 / 広告 {len(ads):,}行 / 申込 {len(apps):,}行 / 講座(募集回) {len(master)}件")


def bench_screens():
    """B. 画面を実際に動かした時間(ブラウザなし)。"""
    try:
        from streamlit.testing.v1 import AppTest
    except Exception as error:
        print(f"\n## B. 画面: Streamlitのテスト機能が使えないため省略しました({error})")
        return

    import streamlit as st

    def run_page(path, cold=False):
        """cold=True: 覚えたデータ(キャッシュ)を消してから表示する = CSVを更新した直後の最初の表示。"""
        def fn():
            if cold:
                st.cache_data.clear()
            at = AppTest.from_file(path, default_timeout=120).run()
            if at.exception:
                raise RuntimeError(f"{path}: {at.exception[0].value}")
        return fn

    def change_course(at):
        box = at.sidebar.selectbox[0]
        options = list(box.options)
        box.select(options[-1]).run()
        if at.exception:
            raise RuntimeError(at.exception[0].value)

    def change_metric(at):
        box = at.sidebar.selectbox[2]
        box.select(list(box.options)[-2]).run()

    rows = []
    # pagesフォルダのファイルは、名前を決め打ちせずに探す(Macで置いたファイル名の文字コードの違いを避けるため)
    pages = [("app", "app.py")] + [(p.stem, str(p)) for p in sorted(Path("pages").glob("*.py"))]
    for label, path in pages:
        try:
            rows.append((f"{label}: 初回表示(キャッシュなし)", timeit(run_page(path, cold=True), 5)))
            run_page(path)()  # 1回表示して、データを覚えさせる
            rows.append((f"{label}: 表示(キャッシュあり)", timeit(run_page(path), 5)))
        except Exception as error:
            print(f"  ({label}の計測に失敗: {error})")
    # 絞り込み切り替えだけの時間(データはキャッシュ済み)
    for label, action in [("講座を切り替え", change_course), ("グラフの指標を切り替え", change_metric)]:
        times = []
        for _ in range(5):
            try:
                at = AppTest.from_file("app.py", default_timeout=120).run()  # 直前に表示済みなのでキャッシュあり
                t = time.perf_counter()
                action(at)
                times.append(time.perf_counter() - t)
            except Exception as error:
                print(f"  ({label}の計測に失敗: {error})")
                break
        if times:
            rows.append((f"app: {label}(切り替えのみ)", times))
    report(rows, "B. 画面(サーバー側で画面を作る時間。ブラウザの描画・通信は含まない)")


def print_environment():
    """測った環境(結果は環境によって変わるため、資料に書く)。"""
    try:
        import streamlit

        streamlit_version = streamlit.__version__
    except Exception:
        streamlit_version = "なし"
    print(
        f"測定環境: Python {platform.python_version()} / pandas {pd.__version__} / "
        f"Streamlit {streamlit_version} / CPU {os.cpu_count()}コア / {platform.system()}"
    )


if __name__ == "__main__":
    print_environment()
    course_factor = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    year_factor = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    tmp = None
    if course_factor > 1 or year_factor > 1:
        tmp = Path(tempfile.mkdtemp())
        make_scaled_data(M.DATA_DIR, tmp, course_factor, year_factor)
        M.DATA_DIR = tmp  # このスクリプトの間だけ、増やしたデータを使う
        print(f"データを増やしました: 講座数 ×{course_factor}、期間 ×{year_factor}")
    try:
        bench_functions()
        bench_screens()
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
