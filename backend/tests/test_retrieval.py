"""Local passage selection and request contract checks; no external service required."""

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app import retrieval
from app.retrieval import AzureRetrieval, Decision, Evidence, KnowledgeSource, Passage, extractive_pick, passages


def test_passages_match_canonical_content_offsets():
    content = "Fictional 🛰 setup\r\n\r\n  Restart the sensor using Sync.\n"
    found = passages(content)
    assert [p.excerpt for p in found] == ["Fictional 🛰 setup", "Restart the sensor using Sync."]
    assert all(content[p.start:p.end] == p.excerpt for p in found)
    assert extractive_pick("How do I restart the sensor?", found) == 1
    assert extractive_pick("Does the sensor need electricity?", found) is None
    assert extractive_pick("How?", found) is None
    assert extractive_pick("Restart the sensor", []) is None


def test_environment_question_matches_its_explanation_without_the_word_why():
    evidence = passages("We need separate test and production environments so engineers can validate changes before release.")
    assert extractive_pick("Why do we need test and production environments?", evidence) == 0
    assert extractive_pick("Why?", evidence) is None


def test_invalid_document_does_not_echo_input_and_ask_requires_identity():
    with TestClient(app) as client:
        document = {"project_id": str(uuid4()), "title": " ", "content": "synthetic private marker"}
        failure = client.post("/v1/documents/ingest", json=document)
        assert failure.status_code == 422
        assert failure.json()["error"]["code"] == "invalid_request"
        assert failure.headers["cache-control"] == "no-store" and document["content"] not in failure.text
        ask = client.post("/v1/ask", json={"project_id": document["project_id"], "question": "What is the procedure?"})
        assert ask.status_code == 401
        assert ask.json()["error"]["code"] == "unauthorized"


def test_stray_or_unlisted_topics_never_fail_a_decision():
    content = "Use separate test and production environments."
    source = KnowledgeSource(id=uuid4(), project_id=uuid4(), organization_id=uuid4(), title="Environments",
                             content=content, kind="policy", owner="Fraud Engineering", source_format="text",
                             published_at=datetime.now(UTC), version=1, revision="a" * 64, index_status="ready")
    evidence = [Evidence(source, Passage(0, len(content), content))]
    quote = {"passage": 0, "quote": "separate test and production environments"}
    answer = Decision.model_validate({"decision": "answer", "citations": [quote], "topic": "restricted_data"})
    [match] = answer.verified(evidence, ["restricted_data"])
    assert content[match.passage.start:match.passage.end] == quote["quote"]
    for decision in ("clarify", "conflict", "access"):
        assert Decision.model_validate({"decision": decision, "citations": [], "topic": "unlisted"}).verified(evidence, []) == []
    for topic, topics in (("restricted_data", ["restricted_data"]), ("unlisted", []), (None, [])):
        assert Decision.model_validate({"decision": "gap", "citations": [], "topic": topic}).verified(evidence, topics) == []
    with pytest.raises(ValueError, match="citations"):
        Decision.model_validate({"decision": "gap", "citations": [quote], "topic": None}).verified(evidence, [])


class LaggingSearch(AzureRetrieval):
    """Acknowledges an upload at once but shows it to queries only after a few lookups, like Azure AI Search."""

    def __init__(self, hidden_lookups: int):
        super().__init__("https://search.example", "key", "index", "https://openai.example", "key", "chat", "embed", "1", 3)
        self.hidden_lookups, self.lookups, self.uploaded = hidden_lookups, 0, []

    async def embed(self, _client, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]

    async def _search(self, _client, action, body):
        if action == "index":
            self.uploaded = [row["id"] for row in body["value"]]
            return {"value": [{"key": key, "status": True} for key in self.uploaded]}
        self.lookups += 1
        visible = self.lookups > self.hidden_lookups
        return {"value": [{"id": key} for key in self.uploaded] if visible else []}


def test_indexing_waits_briefly_for_uploads_to_become_searchable(monkeypatch):
    monkeypatch.setattr(retrieval, "VISIBILITY_RETRIES", (0, 0, 0))
    source = KnowledgeSource(id=uuid4(), project_id=uuid4(), organization_id=uuid4(), title="Approved reply",
                             content="Use a private network for restricted workloads.", kind="approved_answer",
                             owner="Security Architecture", source_format="text", published_at=datetime.now(UTC),
                             version=1, revision="a" * 64)
    lagging = LaggingSearch(hidden_lookups=2)
    asyncio.run(lagging.index_source(None, source))
    assert lagging.lookups == 3
    never = LaggingSearch(hidden_lookups=3)
    with pytest.raises(ValueError, match="not yet searchable"):
        asyncio.run(never.index_source(None, source))
    assert never.lookups == 3
