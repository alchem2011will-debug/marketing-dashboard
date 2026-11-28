import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py などを読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import master_edit as E
import metrics as M
import ui

st.set_page_config(page_title="設定管理", layout="wide")
st.title("設定管理(目標値の変更・募集回の追加)")
st.caption(
    "コードやCSVを直接いじらずに、目標申込数・広告予算の変更と、新しい募集回・講座の追加ができます。"
    "保存する前に必ず内容をチェックし、変更前のファイルは data/backup/ に自動で残します。"
)

master, ga4, ads, apps = ui.load_or_stop()
as_of = apps["date"].max()
raw = E.read_master()

if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))

LABELS_JA = {
    "course_id": "講座ID", "course_name": "講座名", "landing_page": "LPのパス", "term_id": "募集回ID",
    "term_name": "募集回の名前", "recruitment_start": "募集開始日", "recruitment_end": "募集終了日",
    "course_start": "講座開始日", "target_applications": "目標申込数", "ad_budget_jpy": "広告予算(円)",
}
label_of = {r["term_id"]: f"{r['course_name']} {r['term_name']}({r['term_id']})" for _, r in raw.iterrows()}


def show_diff(old, new):
    rows = E.diff_rows(old, new)
    table = pd.DataFrame(rows)
    table["項目"] = table["項目"].map(lambda x: LABELS_JA.get(x, x))
    st.dataframe(table, hide_index=True)


def save_pending(kind, message):
    """「確認」のあとに出す、保存/やめるのボタン。"""
    pending = st.session_state.get("pending")
    if not pending or pending["kind"] != kind:
        return
    st.markdown("#### 変更内容の確認")
    show_diff(raw, pending["df"])
    if pending.get("extra"):
        st.info(pending["extra"])
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("この内容で保存する", type="primary", key=f"save_{kind}"):
        try:
            backup = E.write_master(pending["df"])
        except ValueError as error:
            st.error("保存できませんでした。\n\n" + str(error))
            return
        st.session_state.pop("pending", None)
        st.session_state["flash"] = f"{message} 変更前の内容は data/backup/{backup.name} に残してあります。"
        st.rerun()
    if c2.button("やめる", key=f"cancel_{kind}"):
        st.session_state.pop("pending", None)
        st.rerun()


tab_target, tab_add, tab_backup = st.tabs(["目標値・予算の変更", "募集回の追加", "バックアップと元に戻す"])

# ---------- 目標値・広告予算の変更 ----------
with tab_target:
    term_id = st.selectbox("募集回", list(raw["term_id"]), format_func=label_of.get, key="t1_term")
    row = raw[raw["term_id"] == term_id].iloc[0]
    c1, c2 = st.columns(2)
    target = c1.number_input(
        "目標申込数(件)", min_value=1, value=int(row["target_applications"]), step=100, key=f"t1_target_{term_id}"
    )
    budget = c2.number_input(
        "広告予算(円)", min_value=0, value=int(row["ad_budget_jpy"]), step=100000, key=f"t1_budget_{term_id}"
    )
    if st.button("変更内容を確認する", key="t1_check"):
        new = E.change_target(raw, term_id, target, budget)
        problems = E.validate_master(new)
        if not E.diff_rows(raw, new):
            st.session_state.pop("pending", None)
            st.info("変更がありません。")
        elif problems:
            st.error("この内容では保存できません。")
            for p in problems:
                st.write("・" + p)
        else:
            # 目標を変えると判定がどう変わるかを、保存前に見せる
            changed_master = master.copy()
            changed_master.loc[changed_master["term_id"] == term_id, "target_applications"] = int(target)
            before = M.goal_progress(master, apps, as_of).set_index("term_id").loc[term_id]
            after = M.goal_progress(changed_master, apps, as_of).set_index("term_id").loc[term_id]
            extra = (
                f"{label_of[term_id]} の判定: {before['judgement']}(達成率 {before['achieve']:.1%}、"
                f"ペース差 {before['gap'] * 100:+.1f}pt) → {after['judgement']}(達成率 {after['achieve']:.1%}、"
                f"ペース差 {after['gap'] * 100:+.1f}pt)。{as_of:%Y-%m-%d} 時点のデータで計算しています。"
            )
            st.session_state["pending"] = {"kind": "target", "df": new, "extra": extra, "term_id": term_id}
    pending = st.session_state.get("pending")
    if pending and pending["kind"] == "target" and pending.get("term_id") != term_id:
        st.session_state.pop("pending", None)  # 別の募集回を選び直したら、確認中の内容は破棄する
    save_pending("target", f"{label_of[term_id]} の目標・予算を保存しました。")

# ---------- 募集回の追加 ----------
with tab_add:
    mode = st.radio("追加するもの", ["既存の講座に、新しい募集回を追加", "新しい講座を追加"], horizontal=True)
    with st.form("add_form"):
        if mode.startswith("既存"):
            courses = raw.drop_duplicates("course_id")
            course_id_pick = st.selectbox(
                "講座", list(courses["course_id"]),
                format_func=lambda cid: f"{courses.set_index('course_id').at[cid, 'course_name']}({cid})",
            )
            base = courses.set_index("course_id").loc[course_id_pick]
            course_id, course_name, landing_page = course_id_pick, base["course_name"], base["landing_page"]
            st.caption(f"LPのパス: {landing_page}")
        else:
            a1, a2, a3 = st.columns(3)
            course_id = a1.text_input("講座ID(例: C006)").strip()
            course_name = a2.text_input("講座名(例: 講座F)").strip()
            landing_page = a3.text_input("LPのパス(例: /course-f/)").strip()
        b1, b2 = st.columns(2)
        term_id_new = b1.text_input("募集回ID(例: F-2027S)").strip()
        term_name = b2.text_input("募集回の名前(例: 2027 Spring)").strip()
        d1, d2, d3 = st.columns(3)
        start = d1.date_input("募集開始日", value=as_of.date())
        end = d2.date_input("募集終了日", value=as_of.date())
        course_start = d3.date_input("講座開始日", value=as_of.date())
        e1, e2 = st.columns(2)
        new_target = e1.number_input("目標申込数(件)", min_value=1, value=5000, step=100)
        new_budget = e2.number_input("広告予算(円)", min_value=0, value=3000000, step=100000)
        submitted = st.form_submit_button("追加内容を確認する")

    if submitted:
        new_row = {
            "course_id": course_id, "course_name": course_name, "landing_page": landing_page,
            "term_id": term_id_new, "term_name": term_name,
            "recruitment_start": f"{start:%Y-%m-%d}", "recruitment_end": f"{end:%Y-%m-%d}",
            "course_start": f"{course_start:%Y-%m-%d}",
            "target_applications": str(int(new_target)), "ad_budget_jpy": str(int(new_budget)),
        }
        new = E.add_term(raw, new_row)
        problems = E.validate_master(new)
        if problems:
            st.session_state.pop("pending", None)
            st.error("この内容では追加できません。")
            for p in problems:
                st.write("・" + p)
        else:
            st.session_state["pending"] = {
                "kind": "add", "df": new,
                "extra": (
                    "追加した募集回のGA4・広告・申込のデータは、まだ入っていません。"
                    "data フォルダのCSVにデータを追加するまで、画面の数値は0や空になります。"
                ),
            }
    save_pending("add", "募集回を追加しました。")

# ---------- バックアップと元に戻す ----------
with tab_backup:
    backups = E.list_backups()
    if not backups:
        st.info("バックアップはまだありません。保存するたびに、変更前の内容が自動で残ります。")
    else:
        st.caption("保存のたびに、変更前の course_master.csv を残しています(新しいものが上)。")
        pick = st.selectbox("元に戻すバックアップ", backups, format_func=lambda p: p.name)
        old = pd.read_csv(pick, dtype=str, encoding="utf-8-sig", keep_default_na=False)
        changes = E.diff_rows(raw, old)
        if not changes:
            st.info("このバックアップは、今の内容と同じです。")
        else:
            st.markdown("**このバックアップに戻すと、次のように変わります**")
            show_diff(raw, old)
            if st.button("このバックアップに戻す", key="restore"):
                try:
                    E.restore_backup(pick)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.session_state["flash"] = (
                        f"{pick.name} の内容に戻しました。戻す前の内容も、新しいバックアップとして残してあります。"
                    )
                    st.rerun()
