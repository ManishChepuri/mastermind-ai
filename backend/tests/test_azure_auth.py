"""Keep retrieval and operator credentials separate without changing index identity."""

import asyncio

import httpx
import pytest
from azure.core.credentials import AccessToken
from azure.core.exceptions import ClientAuthenticationError

from app.retrieval import AzureRetrieval


@pytest.fixture
def entra_env(monkeypatch):
    for name, value in {
        "MASTERMIND_AZURE_AUTH": "entra",
        "AZURE_SUBSCRIPTION_ID": "b7f707fd-ee49-41d8-9b7c-107c4961006d",
        "AZURE_SEARCH_ENDPOINT": "https://index-fixture.search.windows.net",
        "AZURE_SEARCH_INDEX": "test-index",
        "AZURE_OPENAI_ENDPOINT": "https://model-fixture.openai.azure.com",
        "AZURE_OPENAI_DEPLOYMENT": "chat",
        "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "embedding",
        "AZURE_OPENAI_EMBEDDING_VERSION": "1",
        "AZURE_OPENAI_EMBEDDING_DIMENSIONS": "2",
        "IDENTITY_ENDPOINT": "http://127.0.0.1:40342/metadata/identity/oauth2/token",
        "IDENTITY_HEADER": "fixture-header",
    }.items():
        monkeypatch.setenv(name, value)


def test_scoped_entra_modes_use_distinct_credentials_and_audiences(entra_env, monkeypatch):
    lifecycle = []

    class Credential:
        def __init__(self, kind):
            self.kind = kind

        async def __aenter__(self):
            lifecycle.append((self.kind, "open"))
            return self

        async def __aexit__(self, *_):
            lifecycle.append((self.kind, "close"))

        async def get_token(self, scope):
            service = {"https://search.azure.com/.default": "search",
                       "https://cognitiveservices.azure.com/.default": "model"}[scope]
            return AccessToken(f"{self.kind}-{service}", 999)

    def worker_credential(*, subscription, process_timeout):
        assert subscription == "b7f707fd-ee49-41d8-9b7c-107c4961006d"
        assert process_timeout > 0
        return Credential("operator")

    monkeypatch.setattr("app.retrieval.AzureCliCredential", worker_credential)
    monkeypatch.setattr("app.retrieval.ManagedIdentityCredential", lambda **_: Credential("runtime"))

    query = AzureRetrieval.from_environment()
    worker = AzureRetrieval.from_environment(indexing=True)
    assert query.profile == worker.profile
    assert query.deployment == "chat" and not worker.deployment

    async def check(config, identity, search_action):
        calls = []

        def respond(request):
            assert "api-key" not in request.headers
            if request.url.host == "model-fixture.openai.azure.com":
                assert request.headers["Authorization"] == f"Bearer {identity}-model"
                assert request.url.path == "/openai/deployments/embedding/embeddings"
                calls.append("model")
                return httpx.Response(200, json={"data": [{"index": 0, "embedding": [0, 1]}]})
            assert request.url.host == "index-fixture.search.windows.net"
            assert request.headers["Authorization"] == f"Bearer {identity}-search"
            assert request.url.path == f"/indexes/test-index/docs/{search_action}"
            calls.append("search")
            return httpx.Response(200, json={"value": []})

        async with (httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client,
                    config.authorized() as authenticated):
            assert await authenticated.embed(client, ["fictional query"]) == [[0, 1]]
            assert await authenticated._search(client, search_action, {}) == {"value": []}
        assert calls == ["model", "search"]

    asyncio.run(check(query, "runtime", "search"))
    asyncio.run(check(worker, "operator", "index"))
    assert lifecycle == [("runtime", "open"), ("runtime", "close"), ("operator", "open"), ("operator", "close")]


@pytest.mark.parametrize(("setting", "origin"), [
    ("AZURE_SEARCH_ENDPOINT", "https://fixture.search.windows.net.invalid"),
    ("AZURE_SEARCH_ENDPOINT", "https://fixture.search.windows.net:8443"),
    ("AZURE_OPENAI_ENDPOINT", "https://fixture.invalid"),
])
def test_entra_tokens_require_azure_https_origins(entra_env, monkeypatch, setting, origin):
    monkeypatch.setenv(setting, origin)
    with pytest.raises(ValueError, match="requires public Azure service origins"):
        AzureRetrieval.from_environment()


def test_managed_identity_requires_the_container_app_endpoint(entra_env, monkeypatch):
    monkeypatch.delenv("IDENTITY_HEADER")

    async def check():
        with pytest.raises(ValueError, match="managed identity is unavailable"):
            async with AzureRetrieval.from_environment().authorized():
                pytest.fail("Managed identity must not fall back to a different environment")

    asyncio.run(check())


def test_entra_does_not_fall_back_to_keys_or_expose_auth_details(entra_env, monkeypatch):
    class FailingCredential:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            pass

        async def get_token(self, _):
            raise ClientAuthenticationError("private error details")

    monkeypatch.setenv("AZURE_OPENAI_API_KEY", "must-not-be-used")
    monkeypatch.setattr("app.retrieval.ManagedIdentityCredential", lambda **_: FailingCredential())

    async def check():
        def no_provider_request(_):
            pytest.fail("Request sent without an Entra token")

        async with (httpx.AsyncClient(transport=httpx.MockTransport(no_provider_request)) as client,
                    AzureRetrieval.from_environment().authorized() as azure):
            with pytest.raises(ValueError, match=r"^Azure credential unavailable$") as error:
                await azure.embed(client, ["fictional query"])
            assert error.value.__suppress_context__

    asyncio.run(check())
