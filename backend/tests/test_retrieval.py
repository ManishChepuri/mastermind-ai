"""Local passage selection and request contract checks; no external service required."""

from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app
from app.retrieval import extractive_pick, passages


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
