"""画面からアップロードしたCSVを、チェックしてから data フォルダに反映する部分。

流れ: ①今のデータにアップロードしたファイルを重ねた「仮のデータ」を作る
      ②仮のデータをチェックする(今の画面と同じチェック) ③エラーがなければ、
      置き換える前のファイルを data/backup/ に残してから、置き換える。
エラーがあるデータは反映できません。
"""
import datetime as dt
import os
import shutil
import tempfile
from pathlib import Path

import metrics as M

JST = dt.timezone(dt.timedelta(hours=9))


def _folder(data_dir):
    return Path(data_dir) if data_dir else Path(M.DATA_DIR)


def stage(uploads, data_dir=None):
    """アップロード内容(ファイル名 -> 中身のbytes)を、反映せずにチェックだけする。

    返り値: dict(
      unknown:  ファイル名が4つのどれでもないもの(無視する),
      accepted: 使うファイル名,
      problems: ファイルの形式の問題(読み込めない・列が足りない)。あれば issues は None,
      issues:   データのチェック結果(表)。エラーが1件でもあれば反映できない,
      before / after: ファイルごとの行数と最終日(今のデータと、反映後のデータ)
    )
    """
    folder = _folder(data_dir)
    accepted = {n: b for n, b in uploads.items() if n in M.REQUIRED_COLUMNS}
    result = {
        "unknown": sorted(n for n in uploads if n not in M.REQUIRED_COLUMNS),
        "accepted": sorted(accepted), "problems": [], "issues": None, "before": None, "after": None,
    }
    if not accepted:
        return result
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name in M.REQUIRED_COLUMNS:  # 今のデータをコピーし、アップロード分で置き換える
            if (folder / name).exists():
                shutil.copy2(folder / name, tmp / name)
        for name, content in accepted.items():
            (tmp / name).write_bytes(content)
        result["problems"] = M.check_files(tmp)
        if result["problems"]:
            return result
        try:
            data = M.load_data(tmp)
        except Exception as error:  # 日付の形式などの問題
            result["problems"] = [f"CSVの中身を読み込めませんでした(日付の形式などを確認してください): {error}"]
            return result
        result["issues"] = M.validate_data(*data)
        result["after"] = _summary(data)
        try:
            result["before"] = _summary(M.load_data(folder))
        except Exception:
            result["before"] = None
    return result


def _summary(data):
    """ファイルごとの行数と最終日。"""
    master, ga4, ads, apps = data
    return {
        "course_master.csv": (len(master), master["recruitment_end"].max()),
        "ga4_daily.csv": (len(ga4), ga4["date"].max()),
        "ads_daily.csv": (len(ads), ads["date"].max()),
        "applications_daily.csv": (len(apps), apps["date"].max()),
    }


def can_apply(staged):
    """ファイルの問題もデータのエラーもなく、反映するファイルがあるときだけ True。"""
    if not staged["accepted"] or staged["problems"] or staged["issues"] is None:
        return False
    return not (staged["issues"]["重要度"] == "エラー").any()


def apply_upload(uploads, data_dir=None, now=None):
    """チェックを通ったときだけ、バックアップを取ってから data フォルダに反映する。バックアップの場所を返す。"""
    staged = stage(uploads, data_dir)
    if not can_apply(staged):
        raise ValueError("エラーがあるため、反映できません。")
    folder = _folder(data_dir)
    now = now or dt.datetime.now(JST)
    backup = folder / "backup" / f"upload_{now:%Y%m%d_%H%M%S}"
    n = 1
    while backup.exists():
        backup = folder / "backup" / f"upload_{now:%Y%m%d_%H%M%S}_{n}"
        n += 1
    backup.mkdir(parents=True)
    for name in staged["accepted"]:
        if (folder / name).exists():
            shutil.copy2(folder / name, backup / name)
    for name in staged["accepted"]:
        tmp = folder / (name + ".tmp")
        tmp.write_bytes(uploads[name])
        os.replace(tmp, folder / name)
    return backup
