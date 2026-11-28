# PJT02 マーケ数値管理App 開発・検証用ダミーデータ

AIエンジニアリング実践講座 2026 最終課題「PJT02 マーケ数値管理App」の開発・検証に使うダミーデータです。
講座名・数値はすべて架空のもので、実際の講座・実績とは関係ありません。

## 概要

| 項目 | 内容 |
|---|---|
| 対象講座 | 講座A〜講座E（5講座・7つの募集回） |
| 期間 | 2025年11月1日〜2026年10月31日（日次） |
| 「現在」とみなす日 | 2026年10月31日（このデータの最終日） |
| 募集中の回 | 講座D（D-2026A）、講座E（E-2027S）は、2026年10月31日時点で募集期間中です |

## ファイル一覧

| ファイル | 発注書での区分 | 内容 | 粒度 |
|---|---|---|---|
| `ga4_daily.csv` | ①流入・キーイベント（GA4形式） | LPごと・流入チャネルごとのセッション数とキーイベント数 | 日 × LP × チャネル |
| `ads_daily.csv` | ②広告の実績 | 広告媒体・キャンペーンごとの表示回数・クリック数・費用 | 日 × 媒体 × キャンペーン |
| `applications_daily.csv` | ③申込の実績 | 申込システムに記録された本申込数（実数） | 日 × 募集回 |
| `course_master.csv` | ④講座目標マスタ | 講座・募集回ごとの募集期間・目標申込数・広告予算 | 募集回 |

すべて UTF-8（BOMなし）、カンマ区切り、1行目がヘッダーです。

## 各ファイルの項目

### course_master.csv（講座目標マスタ）

| 列名 | 型 | 説明 |
|---|---|---|
| course_id | 文字列 | 講座ID（C001〜C005） |
| course_name | 文字列 | 講座名（講座A〜講座E） |
| landing_page | 文字列 | 講座LPのパス。`ga4_daily.csv` の `landingPage` と対応 |
| term_id | 文字列 | 募集回ID（例：A-2026A）。1つの講座に複数の募集回がある場合があります |
| term_name | 文字列 | 募集回の名称 |
| recruitment_start | 日付（YYYY-MM-DD） | 募集開始日 |
| recruitment_end | 日付（YYYY-MM-DD） | 募集終了日（この日まで申込を受け付けます） |
| course_start | 日付（YYYY-MM-DD） | 開講日 |
| target_applications | 整数 | 目標申込数 |
| ad_budget_jpy | 整数 | 募集回全体の広告予算（円） |

### ga4_daily.csv（流入・キーイベント／GA4形式）

GA4 Data API のディメンション・指標名に合わせた列名にしています。

| 列名 | 型 | 説明 |
|---|---|---|
| date | 日付（**YYYYMMDD**） | 日付。GA4 の形式のため、他のファイルと書式が異なります |
| landingPage | 文字列 | ランディングページのパス |
| sessionDefaultChannelGroup | 文字列 | 流入チャネル（Organic Search／Paid Search／Organic Social／Paid Social／Direct／Referral／Unassigned） |
| sessions | 整数 | セッション数（＝キーイベント「LP到達」とみなします） |
| totalUsers | 整数 | ユーザー数 |
| newUsers | 整数 | 新規ユーザー数 |
| engagedSessions | 整数 | エンゲージメントのあったセッション数 |
| keyEvents_form_start | 整数 | キーイベント「申込フォームへの遷移」の回数 |
| keyEvents_application_submit | 整数 | キーイベント「本申込（申込完了）」の回数 |

- セッションが0件の日・チャネルの行は含まれません。
- 募集期間外は申込フォームが閉じているため、`keyEvents_form_start` と `keyEvents_application_submit` は0です。

### ads_daily.csv（広告の実績）

| 列名 | 型 | 説明 |
|---|---|---|
| date | 日付（YYYY-MM-DD） | 日付 |
| platform | 文字列 | 広告媒体（Google広告／Meta広告／X広告） |
| campaign_name | 文字列 | キャンペーン名（`募集回ID_種別`） |
| course_id | 文字列 | 講座ID |
| term_id | 文字列 | 募集回ID |
| impressions | 整数 | 表示回数 |
| clicks | 整数 | クリック数 |
| cost_jpy | 整数 | 費用（円） |
| platform_conversions | 整数 | 広告媒体が報告したコンバージョン数 |

- 広告は募集期間中のみ出稿しています。
- Google広告は GA4 の Paid Search、Meta広告・X広告は Paid Social に対応します。

### applications_daily.csv（申込の実績）

| 列名 | 型 | 説明 |
|---|---|---|
| date | 日付（YYYY-MM-DD） | 申込日 |
| course_id | 文字列 | 講座ID |
| term_id | 文字列 | 募集回ID |
| applications | 整数 | 本申込数（申込システムに記録された実数） |

## データを扱ううえでの注意（実データでも起こること）

- **GA4 の本申込数は、申込システムの実数より少なく出ます。** Cookie への同意状況や計測漏れにより、GA4 では一部の申込が計測されません。目標進捗には `applications_daily.csv` の実数を、チャネル別の分析には GA4 の数値を使うなど、使い分けとその理由を説明資料に記載してください。
- **広告媒体のコンバージョン数（platform_conversions）は、GA4 の数値と一致しません。** 媒体ごとに計測・アトリビューションの方法が異なるためです。CPA にどちらを使うかを決め、画面や資料に明示してください。
- **ファイルによって日付の書式が異なります**（GA4 のみ YYYYMMDD）。
- 実際のデータと同じように、データには欠けや急な変化が含まれている場合があります。取り込み時の検証や、異常の検知にも活用してください。
