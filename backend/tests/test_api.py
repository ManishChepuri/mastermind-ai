"""Contract tests with simulated Supabase responses, not authorization proof."""

import httpx
from fastapi.testclient import TestClient

from app.main import app


def test_missing_token_and_health():
    with TestClient(app) as client:
        assert client.get('/v1/health').json() == {'status': 'ok'}
        response = client.get('/v1/me/projects')
        assert response.status_code == 401
        assert response.json()['error']['code'] == 'unauthorized'


def test_auth_and_rls_requests_are_chained(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'https://example.invalid')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'public-key')
    observed = []
    real_client = httpx.AsyncClient

    def handler(request):
        observed.append(request)
        assert request.headers['authorization'] == 'Bearer signed-token'
        if request.url.path == '/auth/v1/user':
            return httpx.Response(200, json={'id': '11111111-1111-4111-8111-111111111111'})
        return httpx.Response(200, json=[])

    def client_factory(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(httpx, 'AsyncClient', client_factory)
    with TestClient(app) as client:
        result = client.get('/v1/me/projects', headers={'Authorization': 'Bearer signed-token'})
        assert result.status_code == 200
        assert result.json() == {'projects': []}
        assert [request.url.path for request in observed] == ['/auth/v1/user', '/rest/v1/projects']
        result = client.get('/v1/projects/11111111-1111-4111-8111-111111111111', headers={'Authorization': 'Bearer signed-token'})
        assert result.status_code == 404


def test_invalid_identity_does_not_query_projects(monkeypatch):
    monkeypatch.setenv('SUPABASE_URL', 'https://example.invalid')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'public-key')
    real_client = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(401)

    monkeypatch.setattr(httpx, 'AsyncClient', lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs))
    with TestClient(app) as client:
        result = client.get('/v1/me/projects', headers={'Authorization': 'Bearer expired'})
        assert result.status_code == 401
        assert calls == ['/auth/v1/user']
