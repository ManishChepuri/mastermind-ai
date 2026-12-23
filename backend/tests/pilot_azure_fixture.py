"""Bounded test-only Azure HTTP transport; it is not a live model or cloud ranking proof."""

import json
import math
import re

import httpx

SEARCH = "https://search.example.invalid"
OPENAI = "https://openai.example.invalid"
CONFIG = {
    "MASTERMIND_LIVE_RETRIEVAL_PROVIDER": "azure",
    "AZURE_SEARCH_ENDPOINT": SEARCH,
    "AZURE_SEARCH_API_KEY": "fixture-query-only",
    "AZURE_SEARCH_INDEX_KEY": "fixture-write-only",
    "AZURE_SEARCH_INDEX": "fixture-index",
    "AZURE_OPENAI_ENDPOINT": OPENAI,
    "AZURE_OPENAI_API_KEY": "fixture-only",
    "AZURE_OPENAI_DEPLOYMENT": "fixture-chat",
    "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "fixture-embedding",
    "AZURE_OPENAI_EMBEDDING_VERSION": "fixture-concept-v1",
    "AZURE_OPENAI_EMBEDDING_DIMENSIONS": "12",
}

CONCEPTS = [
    r"\b(?:test|staging|nonproduction|nonprod|preproduction)\b",
    r"\b(?:production|prod|live)\b",
    r"\b(?:vm|virtual machine|compute instance|workload)\b",
    r"\b(?:restricted|protected|classified)\b",
    r"\b(?:transaction(?:s| data)?|dataset|records)\b",
    r"\b(?:approval\w*|approve\w*|access|identity|authoriz\w*|sign.off)\b",
    r"\b(?:environments?|tiers?|release path)\b",
    r"\b(?:private network|network isolation|private connectivity)\b",
    r"\b(?:audit|logging|logs)\b",
    r"\b(?:encrypt\w*|retention)\b",
    r"\b(?:inventory|coldroom|beacon|sensor)\b",
]

ENVIRONMENT = "Keep test and production environments separate so teams can validate releases without risking live traffic or data."
INITIAL_SOURCE = "Transaction classification distinguishes restricted data from public records. Use a private network for restricted workloads."
REPLY = ("Use a managed identity scoped to the restricted transaction dataset. Obtain approval from Data Governance and Security "
         "Architecture, connect over a private network, and log access.")


def concept_vector(text):
    return [0.1, *(float(bool(re.search(pattern, text.lower()))) for pattern in CONCEPTS)]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True)) / (math.hypot(*a) * math.hypot(*b))


class PilotAzure:
    def __init__(self):
        self.records = {}
        self.search_requests = []
        self.model_requests = []
        self.embedding_requests = []
        self.fail_provider = False
        self.bad_quote = False
        self.extra_hit = None
        self.on_search = None
        self.on_model = None
        self.async_client = httpx.AsyncClient

    def clients(self, base):
        def deny(request):
            raise AssertionError(f"Unexpected provider destination: {request.url.host}")

        def factory(**kwargs):
            return self.async_client(**kwargs, transport=httpx.MockTransport(deny), mounts={
                str(base): httpx.AsyncHTTPTransport(), SEARCH: httpx.MockTransport(self.search),
                OPENAI: httpx.MockTransport(self.openai),
            })
        return factory

    def openai(self, request):
        assert request.method == "POST" and request.url.params["api-version"] == "2024-10-21"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        data = json.loads(request.content)
        if request.url.path == "/openai/deployments/fixture-embedding/embeddings":
            assert data["dimensions"] == 12 and 1 <= len(data["input"]) <= 8
            self.embedding_requests.append(data["input"])
            return httpx.Response(200, json={"data": [dict(index=i, embedding=concept_vector(text))
                                                      for i, text in enumerate(data["input"])]})
        assert request.url.path == "/openai/deployments/fixture-chat/chat/completions"
        assert "tools" not in data and data["response_format"] == {"type": "json_object"}
        prompt = json.loads(data["messages"][1]["content"])
        self.model_requests.append(prompt)
        if self.on_model:
            self.on_model()
        if self.fail_provider:
            return httpx.Response(503)
        vector = concept_vector(prompt["question"])
        topic, selected, decision = None, [], "clarify"
        for part in prompt["passages"]:
            excerpt = part["text"]
            if ((vector[1] and vector[2] and ENVIRONMENT in excerpt)
                or (vector[3] and vector[5] and vector[6] and part["authority"] == "approved_answer")
                or (vector[11] and "Beacon Sync" in excerpt)):
                text = (ENVIRONMENT if ENVIRONMENT in excerpt else excerpt.splitlines()[-1])
                selected = [{"passage": part["passage"], "quote": "Made-up evidence" if self.bad_quote else text}]
                decision = "answer"
                break
        if not selected and vector[3] and vector[5] and vector[6]:
            decision = "gap"
            if "restricted_data" in prompt["topics"]:
                topic = "restricted_data"
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps({"decision": decision, "citations": selected, "topic": topic})}}]})

    def search(self, request):
        assert request.method == "POST" and request.url.params["api-version"] == "2024-07-01"
        assert "authorization" not in request.headers and "cookie" not in request.headers
        data = json.loads(request.content)
        if request.url.path == "/indexes/fixture-index/docs/index":
            assert request.headers["api-key"] == "fixture-write-only"
            assert 1 <= len(data["value"]) <= 8
            for row in data["value"]:
                assert row["@search.action"] == "upload"
                self.records[row["id"]] = row
            return httpx.Response(200, json={"value": [dict(key=row["id"], status=True) for row in data["value"]]})
        assert request.url.path == "/indexes/fixture-index/docs/search"
        project, org, profile, keys = re.fullmatch(
            r"project_id eq '([a-f0-9-]+)' and organization_id eq '([a-f0-9-]+)' and profile eq '([a-f0-9]+)' "
            r"and search\.in\(source_key, '([a-f0-9,-]+)', ','\)", data["filter"],
        ).groups()
        assert data["select"] == "id"
        eligible = [row for row in self.records.values() if row["project_id"] == project and row["organization_id"] == org
                    and row["profile"] == profile and row["source_key"] in keys.split(",")]
        hybrid = data["search"] != "*"
        if hybrid:
            assert request.headers["api-key"] == "fixture-query-only"
            assert data["vectorFilterMode"] == "preFilter" and data["searchFields"] == "text"
            assert len(data["vectorQueries"]) == 1 and data["vectorQueries"][0]["fields"] == "vector"
            self.search_requests.append(data)
            words = set(re.findall(r"\w+", data["search"].lower()))
            vector = data["vectorQueries"][0]["vector"]
            eligible.sort(key=lambda row: cosine(row["vector"], vector) + 0.015 * len(words & set(re.findall(r"\w+", row["text"].lower()))), reverse=True)
            if self.on_search:
                self.on_search()
        results = [{"id": row["id"], "text": "untrusted index content must never enter the model"} for row in eligible[:data["top"]]]
        if hybrid and self.extra_hit:
            results.insert(0, {"id": self.extra_hit, "text": REPLY})
        return httpx.Response(200, json={"value": results})
