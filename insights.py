"""インサイトの自動要約(O-2)。

考え方: 数字の計算は、LLMにやらせずに、このファイルのコード(metrics.py と同じ計算)で行う。
        LLMには「計算済みの数字(facts)を、文章にまとめる」ことだけを頼む。
        そのうえで、文章に出てくる数字がすべて facts にあるかを自動でチェックし(verify_summary)、
        食い違いがあれば、LLMの文章は使わずに、コードだけで作った文章(rule_based_summary)に切り替える。
        LLMを使えない環境でも、コードだけで作った要約は必ず表示できる。
"""
import json
import os
import re

import numpy as np
import pandas as pd

import metrics as M

WINDOW_DAYS = 7  # 「直近」と「その前」を比べる日数
MIN_SESSIONS = 300  # 変化を「特筆」するときに必要な、1週間あたりのLP到達数(少ないと値がぶれる)
CVR_CHANGE = 0.20  # 通しCVRが前の週より20%以上変わったら特筆
SESSION_CHANGE = 0.30  # LP到達数が前の週より30%以上変わったら特筆
CPA_CHANGE = 0.20  # CPA(主)が前の週より20%以上変わったら特筆
FOCUS_MIN_SHARE = 0.10  # 注力チャネルの候補にする、LP到達数の割合(これ未満のチャネルは影響が小さい)

DEFAULT_MODEL = "amazon.nova-micro-v1:0"  # Amazon Bedrock
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"  # 環境変数 GEMINI_MODEL で変えられる
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


# ---------- 数字の計算(facts) ----------
def _pct(x):
    return float("nan") if pd.isna(x) else float(x) * 100


def _window(ga4, ads, term, start, end, channels):
    g, a = M.select_data(ga4, ads, term["landing_page"], term["course_id"], start, end, channels)
    by_channel = M.summarize(g, a, ["channel"])
    total = M.with_total(by_channel).iloc[-1]
    return by_channel.set_index("channel"), total


def _round(x, digits=1):
    return None if pd.isna(x) else round(float(x), digits)


def _side(row):
    """1週間分の数字(率はパーセント表示の数字)。"""
    return {
        "sessions": int(row["sessions"]),
        "form_start": int(row["form_start"]),
        "submit": int(row["submit"]),
        "cvr1": _round(_pct(row["cvr1"]), 2),
        "cvr2": _round(_pct(row["cvr2"]), 2),
        "cvr_all": _round(_pct(row["cvr_all"]), 2),
        "cost": int(row["cost"]),
        "cpa": _round(row["cpa"], 0),
    }


def build_facts(master, ga4, ads, apps, term_id, as_of):
    """要約の材料になる数字を、すべてコードで計算して返す(辞書)。"""
    as_of = pd.Timestamp(as_of)
    term = master[master["term_id"] == term_id].iloc[0]
    start, end = term["recruitment_start"], term["recruitment_end"]
    last = min(as_of, end)

    prog = M.goal_progress(master, apps, as_of).set_index("term_id").loc[term_id]
    facts = {
        "term": {
            "term_id": term_id,
            "course_name": term["course_name"],
            "term_name": term["term_name"],
            "as_of": f"{as_of:%Y-%m-%d}",
            "status": prog["status"],
            "window_days": WINDOW_DAYS,
        },
        "goal": {
            "judgement": prog["judgement"],
            "achieve": _round(_pct(prog["achieve"]), 1),
            "expected": _round(_pct(prog["expected"]), 1),
            "gap_pt": _round(_pct(prog["gap"]), 1),
            "actual": int(prog["actual"]),
            "target": int(prog["target"]),
            "remaining_days": int(prog["remaining_days"]),
            "required_per_day": _round(prog["required_per_day"], 0),
            "current_per_day": _round(prog["current_per_day"], 0),
        },
        "week": None,
        "channels": [],
        "focus": [],
        "notable": [],
    }

    cur_start = last - pd.Timedelta(days=WINDOW_DAYS - 1)
    prev_end = cur_start - pd.Timedelta(days=1)
    prev_start = prev_end - pd.Timedelta(days=WINDOW_DAYS - 1)
    if prev_start < start:
        return facts  # 募集開始から日が浅く、前の週と比べられない

    channels = sorted(ga4["channel"].unique())
    cur_by, cur_total = _window(ga4, ads, term, cur_start, last, channels)
    prev_by, prev_total = _window(ga4, ads, term, prev_start, prev_end, channels)

    cur, prev = _side(cur_total), _side(prev_total)
    facts["term"]["window"] = f"{cur_start:%Y-%m-%d}〜{last:%Y-%m-%d}"
    facts["term"]["prev_window"] = f"{prev_start:%Y-%m-%d}〜{prev_end:%Y-%m-%d}"
    facts["week"] = {
        "cur": cur,
        "prev": prev,
        "submit_diff": cur["submit"] - prev["submit"],
        "sessions_change_pct": _round(_change(cur["sessions"], prev["sessions"]), 1),
        "cvr_all_diff_pt": _round(cur["cvr_all"] - prev["cvr_all"], 2) if cur["cvr_all"] is not None and prev["cvr_all"] is not None else None,
    }

    overall_cvr = cur_total["cvr_all"]
    for name in channels:
        c = cur_by.loc[name] if name in cur_by.index else None
        p = prev_by.loc[name] if name in prev_by.index else None
        if c is None:
            continue
        share = c["sessions"] / cur_total["sessions"] if cur_total["sessions"] else 0
        uplift = (
            max(c["sessions"] * (overall_cvr - c["cvr_all"]), 0)
            if pd.notna(c["cvr_all"]) and pd.notna(overall_cvr)
            else 0
        )
        entry = {
            "channel": name,
            "sessions": int(c["sessions"]),
            "sessions_share_pct": _round(share * 100, 1),
            "submit": int(c["submit"]),
            "cvr_all": _round(_pct(c["cvr_all"]), 2),
            "uplift_submit": _round(uplift, 0),
            "prev_sessions": int(p["sessions"]) if p is not None else 0,
            "prev_cvr_all": _round(_pct(p["cvr_all"]), 2) if p is not None else None,
            "cpa": _round(c["cpa"], 0),
            "prev_cpa": _round(p["cpa"], 0) if p is not None else None,
        }
        facts["channels"].append(entry)

    # 注力チャネル: 全体の通しCVRより低く、LP到達が多い(平均並みになれば増える本申込数が大きい)チャネル
    candidates = [
        e for e in facts["channels"]
        if e["sessions_share_pct"] is not None
        and e["sessions_share_pct"] >= FOCUS_MIN_SHARE * 100
        and e["uplift_submit"] and e["uplift_submit"] >= 1
    ]
    candidates.sort(key=lambda e: e["uplift_submit"], reverse=True)
    facts["focus"] = [e["channel"] for e in candidates[:2]]

    # 特筆すべき変化: 前の週から大きく動いた指標(件数が少ないチャネルは、ぶれるので除く)
    notable = []
    for e in facts["channels"]:
        if e["prev_sessions"] < MIN_SESSIONS or e["sessions"] < MIN_SESSIONS:
            continue
        pairs = [
            ("cvr_all", "通しCVR", e["prev_cvr_all"], e["cvr_all"], CVR_CHANGE),
            ("sessions", "LP到達数", e["prev_sessions"], e["sessions"], SESSION_CHANGE),
            ("cpa", "CPA(主)", e["prev_cpa"], e["cpa"], CPA_CHANGE),
        ]
        for key, label, before, after, threshold in pairs:
            if before in (None, 0) or after is None:
                continue
            change = after / before - 1
            if abs(change) >= threshold:
                notable.append(
                    {
                        "channel": e["channel"], "metric": label, "prev": before, "cur": after,
                        "change_pct": _round(change * 100, 1),
                    }
                )
    notable.sort(key=lambda n: abs(n["change_pct"]), reverse=True)
    facts["notable"] = notable[:3]
    return facts


def _change(cur, prev):
    return (cur / prev - 1) * 100 if prev else float("nan")


# ---------- コードだけで作る要約 ----------
def _num(x, digits=0):
    return f"{x:,.{digits}f}"


def rule_based_summary(facts):
    """facts の数字だけを使って、決まった言い回しで要約を作る(LLMなし)。"""
    t, g = facts["term"], facts["goal"]
    lines = []
    head = f"{t['course_name']} {t['term_name']}({t['as_of']}時点)"
    if t["status"] == "募集中":
        direction = "遅れて" if g["gap_pt"] < 0 else "進んで"
        lines.append(
            f"{head}は、達成率{_num(g['achieve'], 1)}%で、過去の募集回の標準({_num(g['expected'], 1)}%)より"
            f"{_num(abs(g['gap_pt']), 1)}ポイント{direction}おり、判定は「{g['judgement']}」です。"
            f"締切まであと{g['remaining_days']}日で、目標に届くには1日あたり約{_num(g['required_per_day'])}件が必要です"
            f"(これまでは1日あたり約{_num(g['current_per_day'])}件)。"
        )
    else:
        lines.append(f"{head}は、達成率{_num(g['achieve'], 1)}%(判定: {g['judgement']})です。")

    w = facts["week"]
    if w is None:
        lines.append("募集開始から日が浅いため、前の週との比較はまだできません。")
        return "\n".join(lines)

    verb = "増え" if w["submit_diff"] >= 0 else "減り"
    lines.append(
        f"直近{t['window_days']}日({t['window']})の本申込(GA4)は{_num(w['cur']['submit'])}件で、"
        f"その前の{t['window_days']}日より{_num(abs(w['submit_diff']))}件{verb}ました。"
        f"LP到達数は前の週比{w['sessions_change_pct']:+.1f}%、通しCVRは{_num(w['cur']['cvr_all'], 2)}%"
        f"(前の週は{_num(w['prev']['cvr_all'], 2)}%)でした。"
    )

    by_name = {e["channel"]: e for e in facts["channels"]}
    if facts["focus"]:
        parts = []
        for name in facts["focus"]:
            e = by_name[name]
            parts.append(
                f"{name}(LP到達の{_num(e['sessions_share_pct'], 1)}%、通しCVR {_num(e['cvr_all'], 2)}%)は、"
                f"全体の通しCVR({_num(w['cur']['cvr_all'], 2)}%)並みになれば、本申込が約{_num(e['uplift_submit'])}件増える計算です"
            )
        lines.append("注力すべきチャネル: " + "。".join(parts) + "。")
    else:
        lines.append("注力すべきチャネル: 全体の通しCVRを大きく下回る、影響の大きいチャネルはありません。")

    if facts["notable"]:
        items = [
            f"{n['channel']}の{n['metric']}は{_num(n['prev'], 2 if n['metric'] == '通しCVR' else 0)}"
            f"→{_num(n['cur'], 2 if n['metric'] == '通しCVR' else 0)}"
            f"(前の週比{n['change_pct']:+.1f}%)"
            for n in facts["notable"]
        ]
        lines.append("特筆すべき変化: " + "、".join(items) + "。")
    else:
        lines.append("特筆すべき変化: 前の週から大きく動いた指標はありません。")
    return "\n".join(lines)


# ---------- 要約の数字のチェック ----------
DATE_PATTERNS = [
    r"\d{4}-\d{1,2}-\d{1,2}",
    r"\d{4}年\d{1,2}月\d{1,2}日",
    r"\d{1,2}月\d{1,2}日",
    r"\d{1,2}/\d{1,2}",
]
# 数字ではなく言い回しの一部なので、調べない(「1日あたり」「(1)」「3点」など)
WORDING_PATTERNS = [r"1日あたり", r"[(（]\d[)）]", r"\d点", r"\d[つ件]のうち", r"第\d"]
# データにない「推測・予測」を書いたときに出やすい言い回し(見つかったら、LLMの文章は使わない)
SPECULATION_WORDS = ["見込み", "予測", "予想", "原因", "とみられ", "と思われ", "と考えられ", "おそらく", "でしょう", "のおかげ", "によるもの"]
# 「分かりません」など、推測をしていないと断っている文の目印
DISCLAIMER_WORDS = ["分かりません", "わかりません", "分からない", "不明", "判断できません", "読み取れません", "言えません"]
NUMBER = re.compile(r"[+\-−]?\d[\d,]*(?:\.\d+)?")


def _collect_numbers(obj, out):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float, np.integer, np.floating)):
        if not pd.isna(obj):
            out.append(abs(float(obj)))  # 符号は言葉(増えた・減った)で表すため、大きさで比べる
    elif isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, out)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_numbers(v, out)
    elif isinstance(obj, str):
        for token in NUMBER.findall(obj):  # 期間の文字列などに含まれる数字も、材料として許す
            out.append(abs(float(token.replace(",", "").replace("−", "-"))))


def verify_summary(text, facts):
    """要約に出てくる数字が、すべて facts の数字と一致するか調べる。食い違う数字のリストを返す(空なら問題なし)。

    - 日付(10月31日 や 2026-10-31)は、数字としては調べない(期間は facts にあるため)
    - 小数の桁数は、文章の書き方に合わせて四捨五入の範囲で一致していればよい
    - 符号(+ -)は無視して、大きさを比べる(「減りました」のように言葉で表すため)
    - 要約に出てくるチャネル名は、facts にあるものだけ許す
    - 「見込み」「原因」など、推測や予測を書いたときに出やすい言い回しがあれば、問題として知らせる
    """
    allowed = []
    _collect_numbers(facts, allowed)
    problems = []

    cleaned = text
    for pattern in DATE_PATTERNS + WORDING_PATTERNS:
        cleaned = re.sub(pattern, " ", cleaned)
    for token in NUMBER.findall(cleaned):
        value = abs(float(token.replace(",", "").replace("−", "-")))
        decimals = len(token.split(".")[1]) if "." in token else 0
        tolerance = 0.5 * 10 ** (-decimals) + 1e-9
        if not any(abs(value - a) <= tolerance for a in allowed):
            problems.append(f"数字「{token}」が、計算結果にありません。")

    # 「原因はデータからは分かりません」のように、推測しないと書いている文は、問題にしない
    claims = [sentence for sentence in re.split(r"[。\n]", text) if not any(w in sentence for w in DISCLAIMER_WORDS)]
    for word in SPECULATION_WORDS:
        if any(word in sentence for sentence in claims):
            problems.append(f"データにない推測や予測を書いたと思われる言い回し「{word}」が含まれています。")

    known = {e["channel"] for e in facts["channels"]}
    for name in ["Direct", "Organic Search", "Organic Social", "Paid Search", "Paid Social", "Referral", "Unassigned"]:
        if name in text and known and name not in known:
            problems.append(f"チャネル「{name}」が、この募集回のデータにありません。")
    return problems


# ---------- LLM(Amazon Bedrock)で文章を整える ----------
PROMPT_GLOSSARY = """数値データの項目の意味(文章には、右側の日本語で書く。英語の項目名は書かない):
- goal.judgement = 判定(遅れ・注意・順調など。「ジャッジメント」とは書かない)
- goal.achieve = 達成率(%)
- goal.expected = 標準達成率(%)(過去の募集回の平均なら、この時点で届いているはずの割合)
- goal.gap_pt = ペース差(ポイント)(達成率 − 標準達成率。マイナスは標準より遅れていること)
- goal.actual = 申込の実績(件)、goal.target = 目標(件)
- goal.remaining_days = 締切までの日数、goal.required_per_day = 目標に届くための1日あたりの必要な申込数(件)、goal.current_per_day = これまでの1日あたりの申込数(件)
- focus = 注力すべきチャネル、notable = 特筆すべき変化
- cvr_all = 通しCVR(%)(LP到達に対する本申込の割合)、cpa = CPA(主)(円)
- uplift_submit = 通しCVRが全体並みになった場合に増える本申込数(件)
- prev_ が付く項目 = その前の週の値、sessions = LP到達数(件)、submit = 本申込数(件)
"""

PROMPT_FORMAT = """出力の形(この3段落を、この順に、見出しの言葉もそのままで書く。「(1)」などの番号や括弧つきの英語は書かない):
【目標に対する状況】判定、達成率、標準達成率、ペース差、実績と目標、締切までの日数、必要なペースと現在のペースを、2〜3文で。
【注力すべきチャネル】focus にあるチャネルを、チャネル名のあとに通しCVRと、全体並みになった場合に増える本申込数を添えて、1〜2文で。空なら「該当なし」。
【特筆すべき変化】notable にある変化を、前の週と今週の値を並べて、1〜3文で。空なら「該当なし」。
"""


def build_prompt(facts):
    return (
        "あなたはマーケティング担当者向けに、講座募集の数値を要約するアシスタントです。\n"
        "次の「数値データ(JSON)」だけを根拠に、日本語で300字程度の要約を書いてください。\n\n"
        "守ること:\n"
        "- 数字は、数値データにあるものだけを、そのままの値で使う(計算し直さない、丸め直さない、万や千などの単位に変えない)。\n"
        "- 数値データにない数字・原因・予測は書かない。理由は推測せず、「データからは分からない」とする。\n"
        "- チャネル名は、数値データにあるものを、そのままの英語表記で書く。それ以外の英語や、カタカナへの言い換え"
        "(「ジャッジメント」「ターゲット」「ギャップ」など)は使わない。\n"
        "- 数字には、件・%・円・日・ポイントなどの単位をつける。\n"
        "- 担当者がそのまま読む文章として、「です・ます」調の自然な日本語で書く。\n\n"
        + PROMPT_GLOSSARY
        + "\n"
        + PROMPT_FORMAT
        + "\n数値データ(JSON):\n"
        + json.dumps(facts, ensure_ascii=False, indent=1)
    )


def bedrock_available():
    """boto3(AWSを使うためのライブラリ)が入っているか。"""
    try:
        import boto3  # noqa: F401
        return True
    except ImportError:
        return False


def make_bedrock_client():
    import boto3

    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1"
    return boto3.client("bedrock-runtime", region_name=region)


def llm_summary(facts, client=None, model_id=None):
    """LLMに、facts を文章にまとめてもらう。client を渡すと、テストで本物のLLMの代わりを使える。

    認証情報(アクセスキーなど)は、コードにも設定ファイルにも書かない。
    AWSの標準の方法(環境変数、またはAWSの設定)から読み込まれる。
    """
    client = client or make_bedrock_client()
    model_id = model_id or os.environ.get("BEDROCK_MODEL_ID") or DEFAULT_MODEL
    response = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": build_prompt(facts)}]}],
        inferenceConfig={"maxTokens": 800, "temperature": 0.2},
    )
    return response["output"]["message"]["content"][0]["text"].strip()


# ---------- LLM(Google Gemini API)で文章を整える ----------
def gemini_api_key():
    """環境変数からAPIキーを読む。キーはコードにも設定ファイルにも書かない。"""
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")


def _http_post(url, headers, body):
    """HTTPでJSONを送って、返ってきたJSONを返す(標準ライブラリだけ。テストでは差し替える)。"""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers={**headers, "Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Gemini API がエラーを返しました(HTTP {error.code}): {detail}") from None


def list_gemini_models(api_key=None, get=None):
    """このAPIキーで使える、文章を作れるGeminiのモデル名の一覧を返す(モデル名が分からないときの確認用)。"""
    import urllib.error
    import urllib.request

    api_key = api_key or gemini_api_key()
    if not api_key:
        raise RuntimeError("環境変数 GEMINI_API_KEY が設定されていません。")
    url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200"
    if get:
        data = get(url, {"x-goog-api-key": api_key})
    else:
        request = urllib.request.Request(url, headers={"x-goog-api-key": api_key})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"Gemini API がエラーを返しました(HTTP {error.code}): {error.read().decode('utf-8', errors='replace')[:300]}") from None
    names = []
    for m in data.get("models", []):
        if "generateContent" in m.get("supportedGenerationMethods", []) and "gemini" in m.get("name", ""):
            names.append(m["name"].removeprefix("models/"))
    return sorted(names)


def gemini_summary(facts, api_key=None, model=None, post=None):
    """Gemini API に、facts を文章にまとめてもらう。post を渡すと、テストで通信の代わりを使える。

    temperature などは送らない(Gemini 3 系では、指定せずに既定値で使うことが推奨されているため)。
    """
    api_key = api_key or gemini_api_key()
    if not api_key:
        raise RuntimeError("環境変数 GEMINI_API_KEY が設定されていません。")
    model = model or os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
    body = {"contents": [{"parts": [{"text": build_prompt(facts)}]}]}
    response = (post or _http_post)(GEMINI_URL.format(model=model), {"x-goog-api-key": api_key}, body)
    candidates = response.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini から文章が返りませんでした: {json.dumps(response.get('promptFeedback', response), ensure_ascii=False)[:300]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    text = "".join(part.get("text", "") for part in parts if not part.get("thought")).strip()
    if not text:
        raise RuntimeError(f"Gemini の返答が空でした(finishReason: {candidates[0].get('finishReason')})。")
    return text


def available_providers(api_key=None, model=None):
    """いま使えるLLMの名前と、facts から文章を作る関数の辞書(使えないものは含めない)。

    api_key / model は、画面で入力された値を渡すために使う(省略すると環境変数から読む)。
    """
    import functools

    providers = {}
    key = api_key or gemini_api_key()
    if key:
        providers["Google Gemini"] = functools.partial(gemini_summary, api_key=key, model=model)
    if bedrock_available():
        providers["Amazon Bedrock"] = llm_summary
    return providers


def summarize_with_check(facts, use_llm=False, client=None, generate=None):
    """要約を作って、数字をチェックして返す。

    返り値: dict(text=表示する文章, source="llm"|"rule", problems=LLMの文章で見つかった食い違い,
                 llm_error=LLMを使えなかった理由)
    generate: facts から文章を作る関数(Gemini など)。省略すると、Amazon Bedrock(client)を使う。
    LLMの文章に食い違いがある、またはLLMを使えないときは、コードだけで作った文章に切り替える。
    """
    rule = rule_based_summary(facts)
    result = {"text": rule, "source": "rule", "problems": [], "llm_error": None, "llm_text": None}
    if not use_llm:
        return result
    try:
        text = generate(facts) if generate else llm_summary(facts, client=client)
    except Exception as error:  # 認証・通信・モデルの設定などの問題
        result["llm_error"] = f"{type(error).__name__}: {error}"
        return result
    result["llm_text"] = text
    problems = verify_summary(text, facts)
    if problems:
        result["problems"] = problems
        return result
    result.update(text=text, source="llm")
    return result
