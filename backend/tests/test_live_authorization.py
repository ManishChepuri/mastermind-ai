"""Opt-in real Supabase Auth, PostgREST and RLS integration test with fictional data."""

import os
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.mark.skipif(os.getenv('RUN_SUPABASE_INTEGRATION') != '1', reason='requires task-owned local Supabase')
def test_shared_project_and_revocation(monkeypatch):
    base = os.environ['SUPABASE_URL'].rstrip('/')
    url = urlsplit(base)
    # Never provision users or delete fixtures on a hosted/shared Supabase project.
    assert url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost', '::1')
    public_key = os.environ['SUPABASE_PUBLISHABLE_KEY']
    service_key = os.environ['SUPABASE_SERVICE_ROLE_KEY']
    admin = {'apikey': service_key, 'Authorization': f'Bearer {service_key}'}
    org, shared, private = (str(uuid4()) for _ in range(3))
    users = []
    password = f'Test-{uuid4()}-Aa9!'
    with httpx.Client(base_url=base, timeout=10) as http, TestClient(app) as api:
        def checked(method, path, **kwargs):
            response = http.request(method, path, **kwargs)
            response.raise_for_status()
            return response

        try:
            # Check Auth and PostgREST configuration, not just the SQL grants behind it.
            signup = http.post('/auth/v1/signup', headers={'apikey': public_key}, json={
                'email': f'closed-signup-{uuid4()}@example.test', 'password': password,
            })
            if signup.is_success:
                user = signup.json().get('user') or signup.json()
                if user.get('id'):
                    users.append(user['id'])
            assert signup.status_code in (400, 422) and signup.json().get('error_code') == 'signup_disabled'
            for _ in range(3):
                email = f'mastermind-{uuid4()}@example.test'
                user = checked('POST', '/auth/v1/admin/users', headers=admin,
                               json={'email': email, 'password': password, 'email_confirm': True}).json()
                users.append(user['id'])
                token = checked('POST', '/auth/v1/token?grant_type=password', headers={'apikey': public_key},
                                json={'email': email, 'password': password}).json()['access_token']
                user['token'] = token
                if len(users) == 1:
                    first = user
                elif len(users) == 2:
                    second = user
                else:
                    outsider = user

            checked('POST', '/rest/v1/organizations', headers=admin, json={'id': org, 'name': 'Fictional organization'})
            checked('POST', '/rest/v1/organization_members', headers=admin, json=[
                {'organization_id': org, 'user_id': first['id']},
                {'organization_id': org, 'user_id': second['id']},
            ])
            checked('POST', '/rest/v1/projects', headers=admin, json={
                'id': shared, 'organization_id': org, 'creator_id': first['id'],
                'name': 'Shared project', 'visibility': 'shared',
            })
            # Keep the draft's visibility unset to exercise the database default.
            checked('POST', '/rest/v1/projects', headers=admin, json={
                'id': private, 'organization_id': org, 'creator_id': first['id'],
                'name': 'Private draft',
            })
            checked('POST', '/rest/v1/project_members', headers=admin,
                    json={'organization_id': org, 'project_id': shared, 'user_id': second['id']})

            def headers(user):
                return {'apikey': public_key, 'Authorization': 'Bearer ' + user['token']}

            def ids(user):
                return {item['id'] for item in checked('GET', '/rest/v1/projects', headers=headers(user)).json()}

            assert ids(first) == {shared, private}
            assert ids(second) == {shared}
            assert ids(outsider) == set()
            for request_headers in ({'apikey': public_key}, headers(first)):
                denied = http.get('/rest/v1/jira_deliveries?select=request_id&limit=1', headers={
                    **request_headers, 'Accept-Profile': 'mastermind_private',
                })
                assert denied.status_code == 406 and denied.json().get('code') == 'PGRST106'
            for user, expected in [(first, {shared, private}), (second, {shared}), (outsider, set())]:
                response = api.get('/v1/me/projects', headers=headers(user))
                assert response.status_code == 200
                assert {p['id'] for p in response.json()['projects']} == expected
            assert api.get(f'/v1/projects/{shared}', headers=headers(outsider)).status_code == 404
            assert api.get(f'/v1/projects/{private}', headers=headers(second)).status_code == 404
            assert api.get('/v1/me/projects', headers={'Authorization': 'Bearer invalid'}).status_code == 401
            # Clients cannot add memberships or escalate their own access.
            assert http.post('/rest/v1/project_members', headers=headers(outsider), json={
                'organization_id': org, 'project_id': shared, 'user_id': outsider['id']}).status_code in (401, 403)
            checked('PATCH', f'/rest/v1/organization_members?organization_id=eq.{org}&user_id=eq.{second["id"]}',
                    headers=admin, json={'active': False})
            assert ids(second) == set()
            assert api.get(f'/v1/projects/{shared}', headers=headers(second)).status_code == 404
        finally:
            # Only randomly generated records from this test are removed.
            checked('DELETE', f'/rest/v1/organizations?id=eq.{org}', headers=admin)
            for user_id in users:
                checked('DELETE', f'/auth/v1/admin/users/{user_id}', headers=admin)
