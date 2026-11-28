"""LLM(Gemini)が使えるかを、画面を開かずに試すスクリプト(O-2)。

使い方(APIキーは、この端末だけに設定します。ファイルには書きません):
    export GEMINI_API_KEY="あなたのキー"
    python try_llm.py            # 講座D(募集中)で試す
    python try_llm.py E-2027S    # 募集回IDを指定して試す
    python try_llm.py --models   # このキーで使えるモデル名の一覧を出す(モデル名が分からないとき)
モデルを変えるとき:  export GEMINI_MODEL="モデル名"
"""
import os
import sys
import time

import insights as I
import metrics as M

if "--models" in sys.argv:
    if not I.gemini_api_key():
        sys.exit("環境変数 GEMINI_API_KEY が設定されていません。")
    try:
        names = I.list_gemini_models()
    except Exception as error:
        sys.exit("モデルの一覧を取得できませんでした: " + str(error))
    print("このキーで使えるモデル(文章を作れるもの):")
    for name in names:
        print(" ・" + name)
    print("\nモデルを変えるとき:  export GEMINI_MODEL=\"上のモデル名\"")
    sys.exit(0)

args = [a for a in sys.argv[1:] if not a.startswith("--")]
term_id = args[0] if args else "D-2026A"
master, ga4, ads, apps = M.load_data()
facts = I.build_facts(master, ga4, ads, apps, term_id, apps["date"].max())

print("=== コードだけで作った要約 ===")
print(I.rule_based_summary(facts))

if not I.gemini_api_key():
    sys.exit("\n環境変数 GEMINI_API_KEY が設定されていないため、LLMは試しません。")

model = os.environ.get("GEMINI_MODEL") or I.DEFAULT_GEMINI_MODEL
print(f"\n=== Gemini に頼んだ要約(モデル: {model}) ===")
print("Geminiの返事を待っています...(最大で90秒かかります。何も出なくても、そのままお待ちください)", flush=True)
started = time.time()
result = I.summarize_with_check(facts, use_llm=True, generate=I.gemini_summary)
print(f"(待った時間: {time.time() - started:.1f}秒)")
if result["llm_error"]:
    print("\nGeminiを使えませんでした。理由:")
    print(result["llm_error"])
    print("\nモデル名が原因のときは、 python try_llm.py --models で使えるモデルを確認できます。")
    sys.exit(1)
print(result["llm_text"])
print("\n=== 数字のチェック ===")
if result["problems"]:
    print("食い違いがありました(この文章は、画面では使われません):")
    for p in result["problems"]:
        print(" ・" + p)
else:
    print("OK: 文章の数字は、すべて計算結果と一致しています。")
