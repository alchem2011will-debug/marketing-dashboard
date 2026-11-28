"""募集回の設定(course_master.csv)を、画面から安全に書き換えるための部品(R-2)。

安全のための決まり:
  1. 書き込む前に、内容のチェックを必ず行う(通らなければ書き込まない)
  2. 書き込む前に、今のファイルを data/backup/ にコピーしておく
  3. 書き込みは「別ファイルに書いてから入れ替える」ので、途中で止まってもファイルが壊れない
"""
import datetime as dt
import os
import re
import shutil
from pathlib import Path

import pandas as pd

import metrics as M

MASTER = "course_master.csv"
COLUMNS = M.REQUIRED_COLUMNS[MASTER]
DATE_COLUMNS = ["recruitment_start", "recruitment_end", "course_start"]
JST = dt.timezone(dt.timedelta(hours=9))


def _dir(data_dir):
    return Path(data_dir) if data_dir else Path(M.DATA_DIR)


def read_master(data_dir=None):
    """マスタを、書き換えても元の見た目が変わらないよう、すべて文字のまま読む。"""
    path = _dir(data_dir) / MASTER
    return pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)


def validate_master(df):
    """マスタの内容をチェックして、直すべき点を文章のリストで返す(空なら問題なし)。"""
    problems = []
    missing = [c for c in COLUMNS if c not in df.columns]
    if missing:
        return [f"列が足りません: {', '.join(missing)}"]
    if df.empty:
        return ["募集回が1つもありません。"]

    for c in COLUMNS:
        blank = df[df[c].astype(str).str.strip() == ""]
        for _, r in blank.iterrows():
            problems.append(f"募集回 {r['term_id'] or '(ID未入力)'} の「{c}」が空です。")
    if problems:
        return problems

    for term, n in df["term_id"].value_counts().items():
        if n > 1:
            problems.append(f"募集回ID「{term}」が{n}回出てきます。募集回IDは重複できません。")
    for term in df["term_id"]:
        if term != term.strip() or re.search(r"\s", term):
            problems.append(f"募集回ID「{term}」に空白が含まれています。")

    dates = {}
    for c in DATE_COLUMNS:
        dates[c] = pd.to_datetime(df[c], format="%Y-%m-%d", errors="coerce")
        for _, r in df[dates[c].isna()].iterrows():
            problems.append(f"募集回 {r['term_id']} の「{c}」({r[c]})は、2026-01-15 の形式の日付にしてください。")
    ok = ~(dates["recruitment_start"].isna() | dates["recruitment_end"].isna())
    for i in df.index[ok & (dates["recruitment_start"] > dates["recruitment_end"])]:
        problems.append(f"募集回 {df.at[i, 'term_id']} は、募集開始日が募集終了日より後になっています。")

    for _, r in df.iterrows():
        if not re.fullmatch(r"\d+", r["target_applications"].strip()) or int(r["target_applications"]) <= 0:
            problems.append(f"募集回 {r['term_id']} の目標申込数({r['target_applications']})は、1以上の整数にしてください。")
        if not re.fullmatch(r"\d+", r["ad_budget_jpy"].strip()):
            problems.append(f"募集回 {r['term_id']} の広告予算({r['ad_budget_jpy']})は、0以上の整数にしてください。")
        if not r["landing_page"].startswith("/"):
            problems.append(f"募集回 {r['term_id']} のLPのパス({r['landing_page']})は、/course-a/ のように / で始めてください。")

    # 講座IDごとに、名前とLPが1つに決まっていること。別の講座が同じLPを使わないこと
    for course, part in df.groupby("course_id"):
        if part["course_name"].nunique() > 1:
            problems.append(f"講座ID「{course}」に、複数の講座名があります。")
        if part["landing_page"].nunique() > 1:
            problems.append(f"講座ID「{course}」に、複数のLPのパスがあります。")
    for lp, part in df.groupby("landing_page"):
        if part["course_id"].nunique() > 1:
            problems.append(f"LPのパス「{lp}」を、複数の講座が使っています。")

    # 同じ講座の募集期間が重ならないこと(前回の募集回の判定がずれるため)
    work = df.assign(start_d=dates["recruitment_start"], end_d=dates["recruitment_end"]).dropna(subset=["start_d", "end_d"])
    for course, part in work.groupby("course_id"):
        part = part.sort_values("start_d")
        rows = list(part.itertuples())
        for before, after in zip(rows, rows[1:]):
            if after.start_d <= before.end_d:
                problems.append(
                    f"講座ID「{course}」の募集回 {before.term_id} と {after.term_id} の募集期間が重なっています。"
                )
    return problems


def change_target(df, term_id, target, budget):
    """既存の募集回の目標申込数と広告予算を変えた表を返す(元の表は変えない)。"""
    out = df.copy()
    mask = out["term_id"] == term_id
    if not mask.any():
        raise KeyError(term_id)
    out.loc[mask, "target_applications"] = str(int(target))
    out.loc[mask, "ad_budget_jpy"] = str(int(budget))
    return out


def add_term(df, row):
    """新しい募集回(1行)を足した表を返す(元の表は変えない)。row は列名→値の辞書。"""
    new = {c: str(row.get(c, "")).strip() for c in COLUMNS}
    return pd.concat([df, pd.DataFrame([new])], ignore_index=True)


def _backup_dir(data_dir):
    return _dir(data_dir) / "backup"


def _backup_name(now):
    return f"course_master_{now:%Y%m%d_%H%M%S}"


def _make_backup(data_dir, now):
    folder = _backup_dir(data_dir)
    folder.mkdir(exist_ok=True)
    name = _backup_name(now)
    path, n = folder / f"{name}.csv", 1
    while path.exists():  # 同じ秒に2回保存しても上書きしない
        path = folder / f"{name}_{n}.csv"
        n += 1
    shutil.copy2(_dir(data_dir) / MASTER, path)
    return path


def write_master(df, data_dir=None, now=None):
    """チェックを通った内容だけを、バックアップを取ってから書き込む。バックアップのパスを返す。"""
    problems = validate_master(df)
    if problems:
        raise ValueError("\n".join(problems))
    folder = _dir(data_dir)
    target = folder / MASTER
    now = now or dt.datetime.now(JST)
    backup = _make_backup(folder, now)

    original = target.read_bytes()
    bom = original.startswith(b"\xef\xbb\xbf")
    newline = "\r\n" if b"\r\n" in original else "\n"
    text = df[COLUMNS].to_csv(index=False, lineterminator=newline)
    tmp = folder / (MASTER + ".tmp")
    tmp.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    os.replace(tmp, target)
    return backup


def list_backups(data_dir=None):
    """バックアップの一覧(新しいものが先頭)。"""
    folder = _backup_dir(_dir(data_dir))
    if not folder.exists():
        return []
    return sorted(folder.glob("course_master_*.csv"), reverse=True)


def restore_backup(path, data_dir=None, now=None):
    """バックアップから元に戻す。戻す前の状態も、新しいバックアップとして残す。"""
    folder = _dir(data_dir)
    df = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    problems = validate_master(df)
    if problems:
        raise ValueError("このバックアップは内容に問題があるため、戻せません。\n" + "\n".join(problems))
    return write_master(df, folder, now)


def diff_rows(old, new):
    """変更前と変更後の違いを、(募集回, 項目, 変更前, 変更後)の辞書のリストで返す。"""
    out = []
    old_by = old.set_index("term_id")
    new_by = new.set_index("term_id")
    for term in new_by.index:
        if term not in old_by.index:
            out.append({"募集回": term, "項目": "(新しい募集回)", "変更前": "—", "変更後": "追加"})
            continue
        for c in COLUMNS:
            if c == "term_id":
                continue
            a, b = old_by.at[term, c], new_by.at[term, c]
            if a != b:
                out.append({"募集回": term, "項目": c, "変更前": a, "変更後": b})
    for term in old_by.index:
        if term not in new_by.index:
            out.append({"募集回": term, "項目": "(募集回)", "変更前": "あり", "変更後": "削除"})
    return out
