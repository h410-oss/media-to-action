import json

import httpx
from pydantic import SecretStr

from backend.app.core.config import Settings
from backend.app.models.job import ActionItem, ItemStatus, Job, JobStatus
from backend.app.services.providers.github import GitHubIssueProvider
from backend.app.services.providers.markdown import MarkdownExportProvider


def test_github_provider_searches_idempotency_marker_before_creating(monkeypatch):
    settings = Settings(github_token=SecretStr("token"), github_repository="acme/media", github_default_labels="")
    monkeypatch.setattr("backend.app.services.providers.github.get_settings", lambda: settings)
    calls = []

    def handler(request: httpx.Request):
        calls.append(request)
        if request.url.path.endswith("/search/issues"):
            return httpx.Response(200, json={"items": []})
        if request.method == "GET" and request.url.path.endswith("/labels"):
            return httpx.Response(200, json=[])
        if request.method == "POST" and request.url.path.endswith("/labels"):
            return httpx.Response(201, json={"name": "release"})
        return httpx.Response(201, json={"html_url": "https://github.com/acme/media/issues/17", "number": 17})

    item = ActionItem(
        id="item-1", job_id="job-1", idempotency_key="abc123", kind="action", title="Prepare release",
        detail="Write and share the release notes.", owner="Aki", due_date="Friday", labels_json='["release"]',
        evidence_quote="I will prepare the release notes.", evidence_timestamp=12.5, selected=True, status=ItemStatus.PENDING,
    )
    job = Job(id="job-1", idempotency_key="job-key", doc_id="doc", mode="meeting", source_type="text", filename="notes.txt", status=JobStatus.DISPATCHING, progress="Publishing")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    result = GitHubIssueProvider(client=client).publish(job, [item])[0]
    assert result.url.endswith("/issues/17")
    search_query = next(call.url.params["q"] for call in calls if call.url.path.endswith("/search/issues"))
    assert "is:issue" in search_query
    assert len(calls) == 4
    assert json.loads(calls[3].content)["title"] == "Prepare release"
    assert json.loads(calls[3].content)["labels"] == ["release"]


def test_github_provider_returns_existing_issue_for_marker(monkeypatch):
    settings = Settings(github_token=SecretStr("token"), github_repository="acme/media")
    monkeypatch.setattr("backend.app.services.providers.github.get_settings", lambda: settings)

    def handler(request: httpx.Request):
        if request.url.path.endswith("/search/issues"):
            return httpx.Response(200, json={"items": [{"body": "<!-- media-to-action-idempotency:stable -->", "html_url": "https://github.com/acme/media/issues/3", "number": 3}]})
        raise AssertionError("duplicate issue creation should be skipped")

    item = ActionItem(id="item", job_id="job", idempotency_key="stable", kind="action", title="T", detail="D", labels_json="[]", evidence_quote="Q", selected=True, status=ItemStatus.PENDING)
    job = Job(id="job", idempotency_key="jk", doc_id="d", mode="meeting", source_type="text", status=JobStatus.DISPATCHING, progress="Publishing")
    result = GitHubIssueProvider(client=httpx.Client(transport=httpx.MockTransport(handler))).publish(job, [item])[0]
    assert result.number == 3


def test_markdown_export_includes_evidence_and_issue_url():
    item = ActionItem(
        id="item", job_id="job", idempotency_key="key", kind="action", title="Draft release notes",
        detail="Prepare the notes.", labels_json='["release"]', evidence_quote="I will draft them.",
        evidence_timestamp=21.2, selected=True, status=ItemStatus.CREATED, issue_url="https://example.test/issue/1", issue_number=1,
    )
    job = Job(id="job", idempotency_key="jk", doc_id="d", mode="meeting", source_type="text", status=JobStatus.COMPLETED, progress="done", items=[item])
    markdown = MarkdownExportProvider().render(job)
    assert "I will draft them." in markdown
    assert "21.20秒" in markdown
    assert "https://example.test/issue/1" in markdown

