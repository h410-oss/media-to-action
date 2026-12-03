import json
from datetime import datetime, timezone

from backend.app.models.job import ActionItem, Job
from backend.app.services.providers.base import BaseDestinationProvider, DestinationResult


class MarkdownExportProvider(BaseDestinationProvider):
    """Render a reviewed job as Markdown without coupling export to a storage destination."""

    def render(self, job: Job, items: list[ActionItem] | None = None) -> str:
        selected = [item for item in (items if items is not None else job.items) if item.selected]
        lines = [
            f"# {job.filename or 'Media to Action review'}",
            "",
            f"- モード: {job.mode}",
            f"- 入力種別: {job.source_type}",
            f"- ドキュメントID: `{job.doc_id}`",
            f"- 作成日時: {(job.created_at or datetime.now(timezone.utc)).isoformat()}",
            "",
        ]
        for item in selected:
            lines.extend(
                [
                    f"## {item.title}",
                    "",
                    f"- 種別: {item.kind}",
                    f"- 担当者: {item.owner or '未定'}",
                    f"- 期限: {item.due_date or '未設定'}",
                    f"- ラベル: {', '.join(json.loads(item.labels_json)) or 'なし'}",
                    f"- 状態: {item.status.value}",
                ]
            )
            if item.issue_url:
                lines.append(f"- GitHub Issue: {item.issue_url}")
            lines.extend(
                [
                    "",
                    item.detail,
                    "",
                    "> 根拠: " + item.evidence_quote,
                    (
                        f"> 時刻: {item.evidence_timestamp:.2f}秒"
                        if item.evidence_timestamp is not None
                        else "> 時刻: 情報なし"
                    ),
                    "",
                ]
            )
        return "\n".join(lines).rstrip() + "\n"

    def publish(self, job: Job, items: list[ActionItem]) -> list[DestinationResult]:
        return [DestinationResult(content=self.render(job, items))]
