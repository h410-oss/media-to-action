import hashlib
import json
import httpx

from backend.app.core.config import get_settings
from backend.app.models.job import ActionItem, Job
from backend.app.services.providers.base import BaseDestinationProvider, DestinationResult, ProviderError, TransientProviderError


class GitHubIssueProvider(BaseDestinationProvider):
    def __init__(self, client: httpx.Client | None = None) -> None:
        self.settings = get_settings()
        self.client = client or httpx.Client(timeout=30.0)

    def _headers(self) -> dict[str, str]:
        if not self.settings.github_token:
            raise ProviderError("GITHUB_TOKEN is required to create GitHub Issues")
        return {
            "Authorization": f"Bearer {self.settings.github_token.get_secret_value()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _repository(self) -> str:
        repository = self.settings.github_repository.strip().strip("/")
        if repository.count("/") != 1:
            raise ProviderError("GITHUB_REPOSITORY must be set as owner/name")
        return repository

    @staticmethod
    def _marker(item: ActionItem) -> str:
        return f"media-to-action-idempotency:{item.idempotency_key}"

    @staticmethod
    def _body(item: ActionItem, job: Job) -> str:
        labels = ", ".join(json.loads(item.labels_json)) or "なし"
        owner = item.owner or "未定"
        due = item.due_date or "未設定"
        timestamp = f"{item.evidence_timestamp:.2f}秒" if item.evidence_timestamp is not None else "時刻情報なし"
        return (
            f"## 内容\n{item.detail}\n\n"
            f"- 種別: {item.kind}\n- 担当者: {owner}\n- 期限: {due}\n- ラベル: {labels}\n\n"
            f"## 根拠\n> {item.evidence_quote}\n\n"
            f"- 時刻: {timestamp}\n- 元データ: `{job.filename or job.doc_id}`\n\n"
            f"<!-- {GitHubIssueProvider._marker(item)} -->"
        )

    def _ensure_labels(self, repository: str, headers: dict[str, str], requested: list[str]) -> list[str]:
        names = list(dict.fromkeys([*self.settings.github_labels, *requested]))
        if not names:
            return []
        response = self.client.get(
            f"{self.settings.github_api_url.rstrip('/')}/repos/{repository}/labels",
            headers=headers,
            params={"per_page": 100},
        )
        self._raise_for_status(response)
        existing = {label["name"].casefold(): label["name"] for label in response.json()}
        applied: list[str] = []
        for name in names:
            if len(name) > 50:
                continue
            actual = existing.get(name.casefold())
            if actual:
                applied.append(actual)
                continue
            color = hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:6]
            created = self.client.post(
                f"{self.settings.github_api_url.rstrip('/')}/repos/{repository}/labels",
                headers=headers,
                json={"name": name, "color": color, "description": "Created by media-to-action"},
            )
            try:
                self._raise_for_status(created)
                applied.append(created.json().get("name", name))
            except TransientProviderError:
                raise
            except ProviderError:
                # Label administration may be unavailable even when issue creation is allowed.
                continue
        return applied

    def publish(self, job: Job, items: list[ActionItem]) -> list[DestinationResult]:
        return [self._publish_item(item, job) for item in items]

    def _publish_item(self, item: ActionItem, job: Job) -> DestinationResult:
        repository = self._repository()
        headers = self._headers()
        marker = self._marker(item)
        try:
            existing = self.client.get(
                f"{self.settings.github_api_url.rstrip('/')}/search/issues",
                headers=headers,
                # GitHub's Search Issues endpoint requires an explicit issue/PR qualifier.
                params={"q": f'repo:{repository} is:issue in:body "{marker}"'},
            )
            self._raise_for_status(existing)
            matches = existing.json().get("items", [])
            for match in matches:
                if marker in match.get("body", ""):
                    return DestinationResult(item_id=item.id, url=match["html_url"], number=match["number"])

            labels = self._ensure_labels(repository, headers, json.loads(item.labels_json))
            issue_payload = {
                "title": item.title,
                "body": self._body(item, job),
                "labels": labels,
                "assignees": [item.owner.strip().lstrip("@")] if item.owner and item.owner.strip() else [],
            }
            response = self.client.post(
                f"{self.settings.github_api_url.rstrip('/')}/repos/{repository}/issues",
                headers=headers,
                json=issue_payload,
            )
            if response.status_code == 422 and issue_payload["assignees"]:
                # The reviewer may provide a display name rather than an existing GitHub login.
                issue_payload["assignees"] = []
                response = self.client.post(
                    f"{self.settings.github_api_url.rstrip('/')}/repos/{repository}/issues",
                    headers=headers,
                    json=issue_payload,
                )
            self._raise_for_status(response)
            issue = response.json()
            return DestinationResult(item_id=item.id, url=issue["html_url"], number=issue["number"])
        except httpx.TimeoutException as exc:
            raise TransientProviderError(f"GitHub request timed out: {exc}") from exc
        except httpx.RequestError as exc:
            raise TransientProviderError(f"GitHub request failed: {exc}") from exc

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientProviderError(f"GitHub returned HTTP {response.status_code}: {response.text[:500]}")
        if response.status_code == 403 and "rate limit" in response.text.lower():
            raise TransientProviderError(f"GitHub rate limit reached: {response.text[:500]}")
        if response.is_error:
            raise ProviderError(f"GitHub returned HTTP {response.status_code}: {response.text[:500]}")

