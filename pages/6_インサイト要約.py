import sys
from pathlib import Path

# 1つ上のフォルダにある metrics.py などを読み込めるようにする
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

import insights as I
import metrics as M
import ui

st.set_page_config(page_title="インサイト要約", layout="wide")
st.title("インサイト要約")
st.caption(
    "前の週との比較と目標との比較から、「注力すべきチャネル」と「特筆すべき数値の変化」を文章にまとめます。"
    "数字はすべてコードで計算し、文章に出てくる数字が計算結果と合っているかを自動でチェックします。"
)

master, ga4, ads, apps = ui.load_or_stop()
as_of = apps["date"].max()
prog = M.goal_progress(master, apps, as_of)

# 募集中の講座を先頭に、遅れているものから並べる
ongoing = list(prog[prog["status"] == "募集中"].sort_values("gap")["term_id"])
others = [t for t in prog["term_id"] if t not in ongoing]
label_of = {r["term_id"]: f"{r['course_name']} {r['term_name']}({r['term_id']})" for _, r in master.iterrows()}
term_id = st.selectbox(
    "募集回", ongoing + others,
    format_func=lambda t: label_of[t] + ("(募集中)" if t in ongoing else ""),
)

facts = I.build_facts(master, ga4, ads, apps, term_id, as_of)

# ---------- LLMを使うかどうか ----------
import os

with st.container(border=True):
    st.markdown("**LLMの設定(使わない場合は入力不要です)**")
    typed_key = st.text_input(
        "Gemini の APIキー", type="password", key="gemini_key_input",
        placeholder="ここに貼り付けます(環境変数 GEMINI_API_KEY があれば空のままで使えます)",
    )
    api_key = typed_key.strip() or I.gemini_api_key()
    default_model = os.environ.get("GEMINI_MODEL") or I.DEFAULT_GEMINI_MODEL
    model_list = st.session_state.get("gemini_models")
    if model_list:
        model = st.selectbox("Gemini のモデル", model_list, index=model_list.index(default_model) if default_model in model_list else 0)
    else:
        model = st.text_input("Gemini のモデル", value=default_model, key="gemini_model_input").strip() or default_model
    if api_key and st.button("このキーで使えるモデルを調べる"):
        try:
            st.session_state["gemini_models"] = I.list_gemini_models(api_key)
            st.rerun()
        except Exception as error:
            st.error("モデルの一覧を取得できませんでした。キーが正しいか確認してください。")
            st.code(str(error).replace(api_key, "***"))
    st.caption(
        "入力したキーは、この画面を開いている間だけ、アプリのメモリに置きます。ファイルには保存せず、画面を閉じると消えます。"
        "LLMには、計算済みの集計値(件数・割合など)だけを送ります。個人情報は送りません。"
        "自分のパソコンで動かしているときの使い方です。複数人で使うサーバーに置く場合は、画面での入力ではなく、"
        "秘密情報の保管場所(Secrets Manager など)から渡します(説明資料のO-4)。チャットやGitHubには貼らないでください。"
    )

providers = I.available_providers(api_key=typed_key.strip() or None, model=model)
use_llm, provider = False, None
if providers:
    use_llm = st.checkbox("LLMで文章を整える")
    if use_llm:
        provider = st.selectbox("使うLLM", list(providers))
else:
    st.info(
        "LLMで文章を整える機能は、いまは使えません(APIキーが入力されておらず、AWS用のライブラリ boto3 も入っていないため)。"
        "下の要約は、コードだけで作った文章です。"
    )

key = f"insight_{term_id}_{provider}_{model}"
result = None
if use_llm:
    if st.button("LLMで要約を作る", type="primary"):
        with st.spinner("LLMに要約を頼んでいます..."):
            st.session_state[key] = I.summarize_with_check(facts, use_llm=True, generate=providers[provider])
    result = st.session_state.get(key)
    if result is None:
        st.info("「LLMで要約を作る」を押すと、LLMの文章を作り、数字をチェックします。それまでは、コードで作った要約を表示します。")
if result is None:
    result = I.summarize_with_check(facts, use_llm=False)

# ---------- 要約 ----------
st.subheader(f"{label_of[term_id]} の要約")
st.markdown("\n\n".join(result["text"].split("\n")))
if result["source"] == "llm":
    st.success("LLMが作った文章です。出てくる数字は、すべて計算結果と一致しています。")
else:
    st.caption("コードだけで作った文章です(数字は計算結果そのものです)。")

if result["llm_error"]:
    st.warning(
        "LLMを使えなかったため、コードで作った要約を表示しています。"
        "APIキーやモデルの設定、通信できる環境かを確認してください。"
    )
    st.code(result["llm_error"].replace(api_key, "***") if api_key else result["llm_error"])
if result["problems"]:
    st.warning("LLMの文章に、計算結果と合わない数字があったため、LLMの文章は使わず、コードで作った要約を表示しています。")
    for p in result["problems"]:
        st.write("・" + p)
    with st.expander("使わなかったLLMの文章"):
        st.write(result["llm_text"])

# ---------- 根拠の数字 ----------
with st.expander("根拠の数字(要約に使った計算結果)"):
    g = facts["goal"]
    st.markdown(
        f"**目標に対して**: 達成率 {g['achieve']}% / 標準達成率 {g['expected']}% / ペース差 {g['gap_pt']}pt / "
        f"判定 {g['judgement']} / 実績 {g['actual']:,}件 ÷ 目標 {g['target']:,}件"
    )
    if facts["week"] is None:
        st.write("募集開始から日が浅いため、前の週との比較はありません。")
    else:
        t, w = facts["term"], facts["week"]
        st.markdown(f"**直近{t['window_days']}日**: {t['window']}　**その前の{t['window_days']}日**: {t['prev_window']}")
        names = {
            "sessions": "LP到達数", "form_start": "フォーム遷移数", "submit": "本申込数(GA4)",
            "cvr1": "CVR①(%)", "cvr2": "CVR②(%)", "cvr_all": "通しCVR(%)", "cost": "広告費(円)", "cpa": "CPA(主)(円)",
        }
        st.dataframe(
            pd.DataFrame({"指標": list(names.values()), "直近": [w["cur"][k] for k in names], "その前": [w["prev"][k] for k in names]}),
            hide_index=True,
        )
        channels = pd.DataFrame(facts["channels"]).rename(
            columns={
                "channel": "チャネル", "sessions": "LP到達数", "sessions_share_pct": "LP到達の割合(%)", "submit": "本申込数",
                "cvr_all": "通しCVR(%)", "uplift_submit": "全体並みになれば増える本申込", "prev_sessions": "前の週のLP到達数",
                "prev_cvr_all": "前の週の通しCVR(%)", "cpa": "CPA(主)", "prev_cpa": "前の週のCPA(主)",
            }
        )
        st.dataframe(channels, hide_index=True)

with st.expander("要約の作り方・チェックの方法・限界"):
    st.markdown(
        f"""
**作り方**
- 数字の計算は、LLMを使わずにコードで行います(画面の他の数字と同じ計算です)。
- **注力すべきチャネル**: LP到達が全体の{I.FOCUS_MIN_SHARE:.0%}以上あり、通しCVRが全体より低いチャネルのうち、
  「全体の通しCVR並みになれば増える本申込数」が大きい上位2つです。
- **特筆すべき変化**: 前の週から、通しCVRが{I.CVR_CHANGE:.0%}以上、LP到達数が{I.SESSION_CHANGE:.0%}以上、
  CPA(主)が{I.CPA_CHANGE:.0%}以上変わったもの(上位3つ)。週のLP到達が{I.MIN_SESSIONS}件未満のチャネルは、ぶれるので除きます。
- LLMを使う場合も、頼むのは「計算済みの数字を文章にまとめること」だけで、数字を計算し直したり、原因を推測したりしないよう指示しています。

**数字のチェック**
- 文章に出てくる数字を取り出し、計算結果のどれとも一致しないものがあれば、LLMの文章は使わず、コードで作った要約に切り替えます。
- 日付と、「1日あたり」のような言い回しの数字は、チェックの対象外です。
- 「見込み」「原因」など、データにない推測や予測を書いたときに出やすい言い回しがあっても、LLMの文章は使いません。

**限界**
- チェックできるのは「計算結果にない数字が使われていないか」です。計算結果にある別の数字と取り違えた場合
  (例: 達成率と標準達成率の入れ替え)は、検出できません。推測の言い回しの検出も、決まった言葉を探しているだけなので、すべては見つけられません。
- そのため、要約は判断の材料の整理として使い、判断の前に「根拠の数字」を確認してください。
"""
    )
