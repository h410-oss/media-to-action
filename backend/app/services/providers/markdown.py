import json
from datetime import datetime, timezone

from backend.app.models.job import ActionItem, Job
from backend.app.services.providers.base import BaseDestinationProvider, DestinationResult


_MEETING_SECTIONS = (
    ("決定事項", {"decision"}),
    ("質疑応答", {"qa", "question"}),
    ("課題・未解決事項", {"issue"}),
    ("TODO / アクション", {"action"}),
)
_BRIEFING_SECTIONS = (
    ("要点", {"key_point"}),
    ("特徴・強み", {"strength"}),
    ("質疑応答", {"qa", "question"}),
    ("ネクストアクション", {"next_action"}),
)
_KIND_LABELS = {
    "decision": "決定事項",
    "issue": "課題",
    "action": "TODO",
    "key_point": "要点",
    "strength": "特徴・強み",
    "qa": "質疑応答",
    "question": "質疑応答",
    "next_action": "ネクストアクション",
}


class MarkdownExportProvider(BaseDestinationProvider):
    """Render a readable, sectioned note while preserving the reviewed items."""

    def render(self, job: Job, items: list[ActionItem] | None = None) -> str:
        note_items = list(items if items is not None else job.items)
        try:
            analysis = json.loads(job.analysis_json or "{}")
        except json.JSONDecodeError:
            analysis = {}

        mode = "会議" if job.mode == "meeting" else "説明会・セミナー"
        sections = _MEETING_SECTIONS if job.mode == "meeting" else _BRIEFING_SECTIONS
        lines = [
            f"# {job.filename or f'{mode}ノート'}",
            "",
            f"- モード: {mode}",
            f"- 入力種別: {job.source_type}",
            f"- 作成日時: {(job.created_at or datetime.now(timezone.utc)).isoformat()}",
            "",
        ]

        summary = (analysis.get("summary") or "").strip()
        if summary:
            lines.extend(["## 概要", "", summary, ""])

        for heading, kinds in sections:
            section_items = [item for item in note_items if item.kind in kinds]
            if not section_items:
                continue
            lines.extend([f"## {heading}", ""])
            for item in section_items:
                lines.extend([f"### {item.title}", "", item.detail, ""])
                if item.kind in {"issue", "action", "next_action"}:
                    lines.append(f"- 担当者: {item.owner or '未定'}")
                    lines.append(f"- 期限: {item.due_date or '未設定'}")
                    lines.append(f"- ラベル: {', '.join(json.loads(item.labels_json)) or 'なし'}")
                if item.issue_url:
                    lines.append(f"- GitHub Issue: [#{item.issue_number}]({item.issue_url})")
                lines.extend(["", "**根拠**"])
                lines.extend(f"> {quote_line}" for quote_line in item.evidence_quote.splitlines())
                lines.append(
                    f"> 時刻: {item.evidence_timestamp:.2f}秒"
                    if item.evidence_timestamp is not None
                    else "> 時刻: 情報なし"
                )
                lines.append("")

        return "\n".join(lines).rstrip() + "\n"

    def publish(self, job: Job, items: list[ActionItem]) -> list[DestinationResult]:
        return [DestinationResult(content=self.render(job, items))]

