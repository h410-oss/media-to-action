# media-to-action

非構造データから決定事項・課題・アクション候補を抽出し、人の確認・編集を経て GitHub Issues または Markdown に出力する非同期パイプラインです。Phase 1 は FastAPI、Celery、Redis、SQLAlchemy、SQLite、Groq、Streamlit で構成します。

## 解決する課題

会議録、説明会、動画、音声、PDF、字幕などに散らばった情報を、根拠付きの確認可能なタスクへ変換します。AIの出力をそのまま登録せず、レビュー画面で選択・修正してから外部へ出力します。

## アーキテクチャ

```mermaid
flowchart LR
  U[Streamlit UI] -->|upload / text| A[FastAPI]
  A --> D[(SQLite / PostgreSQL)]
  A --> Q[(Redis broker)]
  Q --> W[Celery worker]
  W --> I[Ingestion and normalization]
  I --> M[ffmpeg / PyMuPDF / Transcriber]
  M --> N[NormalizedDocument]
  N --> L[Groq structured extraction]
  L --> D
  U <-->|poll / review / edit| A
  A --> Q
  Q --> W
  W --> G[GitHub Issue provider]
  W --> D
  U -->|download| X[Markdown export]
```

## ジョブ状態

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> NORMALIZING
  NORMALIZING --> ANALYZING
  ANALYZING --> WAITING_REVIEW
  WAITING_REVIEW --> DISPATCHING: 人が確認して承認
  DISPATCHING --> COMPLETED: 全選択項目の出力に成功
  DISPATCHING --> PARTIAL_FAILED: 一部の出力に失敗
  DISPATCHING --> FAILED: 全出力に失敗
  QUEUED --> FAILED
  NORMALIZING --> FAILED
  ANALYZING --> FAILED
  PARTIAL_FAILED --> DISPATCHING: 失敗項目のみ再実行
  FAILED --> DISPATCHING: 失敗項目のみ再実行
```

## 設計

- 入力は NormalizedDocument（SHA-256 の doc_id、source type、mode、raw text、時刻・話者付き segments、metadata）に統一します。
- BaseTranscriber により Groq Whisper とオプションの faster-whisper を切り替えます。動画・音声は ffmpeg で mono/16 kHz の WAV に変換し、8分単位で分割してタイムスタンプを補正します。
- 会議と説明会で異なる Pydantic 出力モデル・プロンプトを使用し、Groq JSON Schema strict mode と Pydantic 検証を適用します。
- 抽出結果は会議・説明会に応じた見出し付き Markdown ノートにまとめます。決定事項、質疑応答、課題、要点、特徴などはノートに残し、GitHub Issue は TODO / ネクストアクションだけを初期選択します。出力文は入力資料の言語にそろえます。
- SQLite は DATABASE_URL で切替可能な SQLAlchemy 構成です。ジョブと出力項目にユニークな冪等性キーを保持します。GitHub Issue 本文にキーを含め、ネットワーク結果が曖昧な再試行でも既存 Issue を先に検索します。
- 状態遷移は許可表で検証します。外部 API のレート制限・一時障害は指数バックオフで再試行し、最終失敗項目だけ再投入できます。
- BaseDestinationProvider が出力先の拡張境界です。Phase 1 は GitHub Issues と Markdown を実装し、Phase 2 の Notion は同じ境界に provider を追加できます。`DESTINATION_PROVIDER_CLASS` で provider を切替可能です。抽出層には BaseAnalysisValidator の Phase 1 identity 実装を置き、`ANALYSIS_VALIDATOR_CLASS` で Phase 2 検証器を差し込めます。
- 人の承認後だけ Issue を起票します。チェックを外した項目は SKIPPED として記録します。

## Docker Compose で起動

Docker と Docker Compose を用意した後、環境変数ファイルを作成します。

    cp .env.example .env

.env に GROQ_API_KEY、GITHUB_TOKEN、GITHUB_REPOSITORY=owner/name を設定します。GitHub token には対象リポジトリの Issues の読み書き権限が必要です。担当者欄には GitHub login を入力すると assignee に設定されます。

    docker compose up --build

- Streamlit: http://localhost:8501
- FastAPI: http://localhost:8000
- OpenAPI: http://localhost:8000/docs
- Health: http://localhost:8000/health

Redis、API、worker、frontend が起動し、SQLite とアップロード済みメディアは Docker volume に保存されます。

## ローカル実行

Python 3.12 と ffmpeg/ffprobe、Redis を用意します。.env の Redis URL を redis://localhost:6379/0 と redis://localhost:6379/1、DATABASE_URL を sqlite:///./media_to_action.db、MEDIA_STORAGE_DIR を ./data/uploads、MEDIA_TEMP_DIR を ./data/tmp に変更してから実行します。

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt
    uvicorn backend.app.main:app --reload
    celery -A backend.app.workers.celery_app:celery_app worker --loglevel=INFO
    streamlit run frontend/app.py

Windows PowerShell では仮想環境を .venv\Scripts\Activate.ps1 で有効化します。

ローカル文字起こしを使う場合は pip install -r requirements-local-whisper.txt を実行し、TRANSCRIBER_BACKEND=faster-whisper に設定します。モデル初回実行時に Hugging Face からモデルが取得されます。

## 主な環境変数

| 変数 | 用途 | 既定値 |
| --- | --- | --- |
| DATABASE_URL | SQLAlchemy 接続先 | sqlite:///./media_to_action.db |
| CELERY_BROKER_URL / CELERY_RESULT_BACKEND | Redis broker/result backend | redis://localhost:6379/0, /1 |
| GROQ_API_KEY | Whisper と LLM API | 未設定 |
| GROQ_WHISPER_MODEL | 音声文字起こしモデル | whisper-large-v3-turbo |
| GROQ_LLM_MODEL | JSON Schema 抽出モデル | openai/gpt-oss-120b |
| TRANSCRIBER_BACKEND | groq または faster-whisper | groq |
| GITHUB_TOKEN | GitHub REST API token | 未設定 |
| GITHUB_REPOSITORY | Issue 起票先 owner/name | 未設定 |
| DESTINATION_PROVIDER_CLASS | 出力 provider の Python class path | GitHubIssueProvider |
| ANALYSIS_VALIDATOR_CLASS | 抽出検証器の Python class path | IdentityAnalysisValidator |
| MAX_UPLOAD_BYTES | アップロード上限 | 524288000 |

## API

- POST /jobs/text: テキストと mode (meeting / briefing) を投入
- POST /jobs/upload: ファイルと mode を投入
- GET /jobs / GET /jobs/{id}: ジョブと進捗を取得
- PATCH /jobs/{id}/items/{item_id}: レビュー中の項目を編集・選択
- POST /jobs/{id}/review/approve: 選択した項目を非同期起票
- POST /jobs/{id}/retry-failed: 失敗項目だけを再実行
- GET /jobs/{id}/markdown: 整形済み Markdown をダウンロード
- GET /health: APIプロセスから見た DB・Redis の疎通を確認

## テスト

    pytest -q

Groq、GitHub、Redisを使う処理はモックし、取り込み、冪等性、状態遷移、プロバイダーの挙動をローカルで検証します。

## Phase 2 ロードマップ

- 検証エージェントAIを抽出後・レビュー前の任意ステップとして追加し、重複候補や根拠不足を注釈します。
- BaseDestinationProvider の実装として NotionProvider を追加します。
- PostgreSQL とオブジェクトストレージを運用規模に合わせて選択します。

