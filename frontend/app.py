import os
from datetime import datetime
import httpx
import streamlit as st
from streamlit_autorefresh import st_autorefresh


API_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
TERMINAL = {"COMPLETED", "PARTIAL_FAILED", "FAILED"}
PROGRESS_BY_STATUS = {
    "QUEUED": 0.05,
    "NORMALIZING": 0.25,
    "ANALYZING": 0.60,
    "WAITING_REVIEW": 0.80,
    "DISPATCHING": 0.90,
    "COMPLETED": 1.0,
    "PARTIAL_FAILED": 1.0,
    "FAILED": 1.0,
}
KIND_LABELS = {
    "decision": "決定事項",
    "issue": "課題",
    "action": "アクション",
    "key_point": "重要ポイント",
    "strength": "特徴・強み",
    "question": "疑問点",
    "qa": "質疑応答",
    "next_action": "ネクストアクション",
}


def owner_is_unspecified(value: str | None) -> bool:
    return not value or value.strip().casefold() in {"unknown", "unassigned", "tbd", "未定", "不明", "担当者未定"}


def due_date_is_ambiguous(value: str | None) -> bool:
    if not value:
        return True
    normalized = value.strip().replace("Z", "+00:00")
    try:
        datetime.fromisoformat(normalized)
        return False
    except ValueError:
        return True

st.set_page_config(page_title="media-to-action", page_icon="🎬", layout="wide")
st.title("media-to-action")
st.caption("動画・音声・文書から抽出した項目を確認し、GitHub Issue または Markdown に出力します。")


def api(method: str, path: str, **kwargs):
    with httpx.Client(base_url=API_URL, timeout=60) as client:
        response = client.request(method, path, **kwargs)
    response.raise_for_status()
    return response


def show_api_error(exc: Exception) -> None:
    detail = exc.response.text if isinstance(exc, httpx.HTTPStatusError) else str(exc)
    st.error(f"APIに接続できませんでした: {detail}")


with st.sidebar:
    st.header("ジョブ投入")
    mode = st.selectbox("分析モード", ["meeting", "briefing"], format_func=lambda value: "会議" if value == "meeting" else "説明会・セミナー")
    uploaded = st.file_uploader("ファイル", type=["mp4", "mov", "webm", "mp3", "wav", "m4a", "txt", "md", "pdf", "vtt", "srt"])
    if st.button("ファイルを解析", disabled=uploaded is None, use_container_width=True):
        try:
            response = api("POST", "/jobs/upload", data={"mode": mode}, files={"file": (uploaded.name, uploaded.getvalue(), uploaded.type or "application/octet-stream")})
            st.session_state["selected_job"] = response.json()["id"]
            st.success("ジョブを投入しました")
        except Exception as exc:
            show_api_error(exc)

    text_input = st.text_area("またはテキストを貼り付け", height=160, placeholder="会議メモ、文字起こし、説明会メモなど")
    if st.button("テキストを解析", disabled=not text_input.strip(), use_container_width=True):
        try:
            response = api("POST", "/jobs/text", json={"text": text_input, "mode": mode})
            st.session_state["selected_job"] = response.json()["id"]
            st.success("ジョブを投入しました")
        except Exception as exc:
            show_api_error(exc)

try:
    jobs = api("GET", "/jobs", params={"limit": 50}).json()
except Exception as exc:
    st.info("APIを起動してから再読み込みしてください。")
    show_api_error(exc)
    st.stop()

if not jobs:
    st.info("ジョブはまだありません。左側からファイルまたはテキストを投入してください。")
    st.stop()

job_options = {job["id"]: f"{job.get('filename') or job['doc_id'][:12]} · {job['status']}" for job in jobs}
default_job = st.session_state.get("selected_job")
if default_job not in job_options:
    default_job = jobs[0]["id"]
selected_id = st.selectbox("ジョブ", list(job_options), index=list(job_options).index(default_job), format_func=lambda value: job_options[value])
st.session_state["selected_job"] = selected_id

try:
    job = api("GET", f"/jobs/{selected_id}").json()
except Exception as exc:
    show_api_error(exc)
    st.stop()

if job["status"] not in TERMINAL and job["status"] != "WAITING_REVIEW":
    st_autorefresh(interval=2000, key=f"job-poll-{selected_id}")

st.subheader(job.get("filename") or "テキスト入力")
left, right = st.columns([2, 3])
left.metric("状態", job["status"])
right.progress(PROGRESS_BY_STATUS.get(job["status"], 0.0), text=job["progress"])
if job.get("error_message"):
    st.warning(job["error_message"])

if job["status"] == "QUEUED" and job.get("error_message"):
    if st.button("キューに再投入"):
        try:
            api("POST", f"/jobs/{selected_id}/enqueue")
            st.rerun()
        except Exception as exc:
            show_api_error(exc)

if job["status"] == "WAITING_REVIEW":
    st.subheader("確認・編集")
    st.caption("全項目は見出し付きノートにまとまります。GitHub Issue はTODOを初期選択しています。起票項目を確認し、必要に応じて編集してください。")
    for item in job["items"]:
        title = f"{KIND_LABELS.get(item['kind'], item['kind'])}: {item['title']}"
        with st.expander(title, expanded=True):
            if owner_is_unspecified(item.get("owner")) and item["kind"] in {"action", "issue"}:
                st.warning("担当者が未定です")
            if due_date_is_ambiguous(item.get("due_date")) and item["kind"] in {"action", "issue", "next_action"}:
                st.warning("期限が未設定または具体日付に特定できません")
            time_label = f"{item['evidence_timestamp']:.2f}秒" if item.get("evidence_timestamp") is not None else "時刻情報なし"
            st.markdown(f"**根拠 · {time_label}**\n\n> {item['evidence_quote']}")
            with st.form(f"review-{item['id']}"):
                selected = st.checkbox("GitHub Issueに登録する", value=item["selected"])
                title_value = st.text_input("タイトル", value=item["title"])
                detail_value = st.text_area("詳細", value=item["detail"], height=100)
                owner_value = st.text_input("担当者（GitHub login）", value=item.get("owner") or "", placeholder="未定 / octocat")
                due_value = st.text_input("期限", value=item.get("due_date") or "", placeholder="未設定")
                labels_value = st.text_input("ラベル（カンマ区切り）", value=", ".join(item.get("labels", [])))
                save = st.form_submit_button("変更を保存")
            if save:
                labels = [label.strip() for label in labels_value.split(",") if label.strip()]
                try:
                    api("PATCH", f"/jobs/{selected_id}/items/{item['id']}", json={
                        "selected": selected,
                        "title": title_value,
                        "detail": detail_value,
                        "owner": owner_value or None,
                        "due_date": due_value or None,
                        "labels": labels,
                    })
                    st.success("保存しました")
                    st.rerun()
                except Exception as exc:
                    show_api_error(exc)

    chosen_count = sum(1 for item in job["items"] if item["selected"])
    with st.expander("Dry-run · 登録プレビュー", expanded=True):
        st.write(f"選択中: **{chosen_count}件**")
        for item in job["items"]:
            if item["selected"]:
                st.markdown(f"- **{item['title']}** · {KIND_LABELS.get(item['kind'], item['kind'])}")
                st.caption(item["detail"])
                st.caption(
                    f"担当者: {item.get('owner') or '未定'} · 期限: {item.get('due_date') or '未設定'} · "
                    f"ラベル: {', '.join(item.get('labels', [])) or 'なし'}"
                )
    if st.button("確認してGitHub Issuesへ一括起票", type="primary", disabled=chosen_count == 0):
        try:
            api("POST", f"/jobs/{selected_id}/review/approve")
            st.rerun()
        except Exception as exc:
            show_api_error(exc)

    try:
        markdown_response = api("GET", f"/jobs/{selected_id}/markdown")
        with st.expander("ノートプレビュー", expanded=False):
            st.markdown(markdown_response.text)
        st.download_button("ノートをMarkdownでダウンロード", data=markdown_response.content, file_name=f"{selected_id}-notes.md", mime="text/markdown")
    except httpx.HTTPStatusError:
        pass

if job["status"] == "DISPATCHING" and job.get("error_message"):
    if st.button("起票キューに再投入"):
        try:
            api("POST", f"/jobs/{selected_id}/review/approve")
            st.rerun()
        except Exception as exc:
            show_api_error(exc)

if job["status"] in TERMINAL:
    st.subheader("出力結果")
    for item in job["items"]:
        status_text = "✅ 作成済み" if item["status"] == "CREATED" else "⏭ 対象外" if item["status"] == "SKIPPED" else "❌ 失敗" if item["status"] == "FAILED" else item["status"]
        st.markdown(f"**{item['title']}** · {status_text}")
        if item.get("issue_url"):
            st.markdown(f"[GitHub Issue #{item.get('issue_number')}]({item['issue_url']})")
        if item.get("error_message"):
            st.error(item["error_message"])
    if job["status"] in {"FAILED", "PARTIAL_FAILED"} and any(item["status"] == "FAILED" and item["selected"] for item in job["items"]):
        if st.button("失敗した項目だけ再実行", type="primary"):
            try:
                api("POST", f"/jobs/{selected_id}/retry-failed")
                st.rerun()
            except Exception as exc:
                show_api_error(exc)
    try:
        markdown_response = api("GET", f"/jobs/{selected_id}/markdown")
        with st.expander("ノートプレビュー", expanded=False):
            st.markdown(markdown_response.text)
        st.download_button("ノートをMarkdownでダウンロード", data=markdown_response.content, file_name=f"{selected_id}-notes.md", mime="text/markdown")
    except httpx.HTTPStatusError:
        pass

