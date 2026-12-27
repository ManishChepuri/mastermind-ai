"""Daily admission and nightly recovery against dedicated local Supabase and synthetic providers."""
import asyncio
import os
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.jira_worker import JiraQueue, deliver_once
from app.main import app
from app.pilot_maintenance import reset_pilot
from test_jira import SyntheticJira
from test_live_jira_pilot import sql
from test_live_team_requests import provision_workspace

pytestmark = pytest.mark.skipif(os.getenv('RUN_PUBLIC_PILOT_INTEGRATION') != '1',
                                reason='requires dedicated local Supabase and psql')


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.setenv('MASTERMIND_LIVE_RETRIEVAL_PROVIDER', 'extractive')
    with provision_workspace() as f:
        f['seed'] = str(uuid4())
        f['checked']('POST', '/rest/v1/project_documents', json={
            'id': f['seed'], 'project_id': f['project'], 'title': 'Fictional environment note',
            'content': 'Keep test and production separated for fictional transactions.',
        })
        sql('''insert into mastermind_private.public_pilot (organization_id, seed_document_id) values (:'org', :'seed');
            insert into mastermind_private.pilot_personas (organization_id, persona, user_id) values
            (:'org','alex',:'alex'), (:'org','jordan',:'jordan'), (:'org','priya',:'priya');''',
            org=f['org'], seed=f['seed'], **{role: f['users'][role] for role in ('alex', 'jordan', 'priya')})
        try:
            yield f
        finally:
            sql('''delete from mastermind_private.pilot_daily_usage;
                   delete from mastermind_private.public_pilot where organization_id = :'org';''', org=f['org'])


def rpc(f, role, name, **args):
    headers = {'apikey': f['key'], **f['sessions'][role]}
    return f['db'].post(f'/rest/v1/rpc/{name}', headers=headers, json=args)


def bind(f, role, visitor):
    return rpc(f, role, 'register_pilot_session', p_persona=role, p_visitor=str(visitor))


def ask(api, f, role='alex', *, key=None, question=None):
    return api.post('/v1/ask', headers={**f['sessions'][role], 'Idempotency-Key': str(key or uuid4())},
                    json={'project_id': f['project'], 'question': question or f'Fictional missing guidance {uuid4()}?'})


def test_questions_and_uploads_are_capped_across_personas_and_direct_data_api(pilot):
    f = pilot
    visitor = uuid4()
    assert bind(f, 'alex', visitor).json() is True
    assert bind(f, 'priya', visitor).json() is True
    assert bind(f, 'alex', uuid4()).json() is False
    assert rpc(f, 'outsider', 'register_pilot_session', p_persona='alex', p_visitor=str(visitor)).json() is False
    with TestClient(app) as api:
        key, question = uuid4(), 'Why use test and production environments?'
        original = ask(api, f, key=key, question=question)
        assert original.status_code == 200
        for role in ('alex', 'priya', 'alex', 'priya', 'priya'):
            assert ask(api, f, role=role).status_code == 200
        denied = ask(api, f, role='priya')
        assert denied.status_code == 429 and denied.json()['error']['code'] == 'pilot_daily_limit'
        assert ask(api, f, key=key, question=question).json()['id'] == original.json()['id']
        assert ask(api, f, role='outsider').status_code == 404

        # The global bucket also applies to a fresh browser and to non-public test accounts.
        sql("""update mastermind_private.pilot_daily_usage set used = 30
               where kind = 'question' and bucket = '00000000-0000-0000-0000-000000000000';""")
        login = f['db'].post('/auth/v1/token?grant_type=password', headers={'apikey': f['key']}, json=f['logins']['alex'])
        assert login.status_code == 200
        f['sessions']['alex'] = {'Authorization': f"Bearer {login.json()['access_token']}"}
        assert bind(f, 'alex', uuid4()).json() is True
        assert ask(api, f).status_code == 429

        def upload(n):
            return f['db'].post('/rest/v1/project_documents', headers={'apikey': f['key'], **f['sessions']['alex']},
                json={'project_id': f['project'], 'title': f'Fictional note {n}', 'content': f'Fictional detail {n}.'})

        assert upload(1).status_code == 201
        assert upload(2).status_code == 201
        assert upload(3).status_code == 429
        sql("""update mastermind_private.pilot_daily_usage set used = 8
               where kind = 'upload' and bucket = '00000000-0000-0000-0000-000000000000';""")
        login = f['db'].post('/auth/v1/token?grant_type=password', headers={'apikey': f['key']}, json=f['logins']['alex'])
        assert login.status_code == 200
        f['sessions']['alex'] = {'Authorization': f"Bearer {login.json()['access_token']}"}
        assert bind(f, 'alex', uuid4()).json() is True
        assert upload(4).status_code == 429


class ResetSearch:
    profile = 'a' * 64

    def __init__(self, org, source, *derived_sources):
        self.org = UUID(org)
        self.seed = UUID(source)
        self.key = f'{source}-{"b" * 64}-{self.profile}-0'
        self.entries = {self.key, *(f'{item}-{"b" * 64}-{self.profile}-0' for item in derived_sources)}
        self.rebuilt = False

    async def _search(self, _provider, action, data):
        if action == 'search':
            assert data['filter'] == f"organization_id eq '{self.org}'" and data['select'] == 'id'
            return {'value': [{'id': k} for k in self.entries]}
        assert action == 'index' and data == {'value': [{'@search.action': 'delete', 'id': key} for key in sorted(self.entries)]}
        deletes = [{'key': key, 'status': True} for key in self.entries]
        self.entries.clear()
        return {'value': deletes}

    async def index_source(self, _provider, source):
        assert source.id == self.seed and source.organization_id == self.org and not self.entries
        self.entries.add(self.key)
        self.rebuilt = True


def test_reset_archives_lost_jira_response_without_recreating_and_restores_seed(pilot):
    f = pilot
    assert bind(f, 'alex', uuid4()).json() is True
    sql("""insert into mastermind_private.jira_destinations (organization_id, team_id, kind, mode, origin, project_key, issue_type_id)
      values (:'org', :'team', 'question', 'synthetic', 'https://jira.example.invalid', 'PILOT', '10001');""",
        org=f['org'], team=f['receiver'])
    with TestClient(app) as api:
        def handoff(n):
            text = f'Which fictional owner handles unsupported validation {n}?'
            entry = ask(api, f, question=text)
            assert entry.status_code == 200
            result = api.post('/v1/requests', headers=f['sessions']['alex'], json={
                'question_id': entry.json()['id'], 'route_id': f['route'], 'shared_question': text,
            })
            assert result.status_code == 200
            return result.json()['id']

        first, second = handoff(1), handoff(2)
        first_endpoint = f'/v1/requests/{first}'
        reply = api.post(first_endpoint, headers=f['sessions']['jordan'], json={
            'action': 'reply', 'body': 'Fictional guidance: use a test workspace.'})
        assert reply.status_code == 200
        approval = api.post(first_endpoint, headers=f['sessions']['jordan'], json={'action': 'approve', 'version': 1})
        assert approval.status_code == 200
        approved = sql("select source_id from public.team_reply_approvals where request_id = :'rid';", rid=first)
        assert UUID(approved)
        response = api.post('/v1/documents/ingest', headers=f['sessions']['alex'], json={
            'project_id': f['project'], 'title': 'Disposable fictional upload', 'content': 'A temporary synthetic detail.'})
        assert response.status_code == 201
        assert rpc(f, 'alex', 'pilot_reset_step', p_org=f['org'], p_lease=str(uuid4()), p_step='claim').status_code in (401, 403, 404)
        assert rpc(f, 'alex', 'pilot_reset_pending', p_org=f['org']).status_code in (401, 403, 404)
        assert rpc(f, 'alex', 'pilot_next_work_seconds', p_org=f['org'], p_profile=None, p_mode=None, p_origin=None,
                   p_project=None).status_code in (401, 403, 404)

        async def exercise():
            jira_backend = SyntheticJira()
            jira_backend.create_failure = 'lost_response'
            azure = ResetSearch(f['org'], f['seed'], approved, response.json()['id'])
            async with (httpx.AsyncClient(trust_env=False, timeout=8) as db,
                        httpx.AsyncClient(transport=jira_backend.transport(), auth=('fixture', 'fictional')) as jira_http):
                queue = JiraQueue(db, os.environ['SUPABASE_URL'], os.environ['SUPABASE_SERVICE_ROLE_KEY'])
                jira = jira_backend.adapter(jira_http, project_key='PILOT')
                org = UUID(f['org'])
                wrong = jira_backend.adapter(jira_http, project_key='OTHER')
                assert await deliver_once(queue, wrong, pilot_organization=org) is None
                assert str(await deliver_once(queue, jira, pilot_organization=org)) == first
                assert str(await deliver_once(queue, jira, pilot_organization=org)) == second
                assert jira_backend.creates == 1
                assert sql('select problem from mastermind_private.jira_deliveries where request_id = :\'id\';',
                           id=second) == 'rate_limited'
                sources = await queue.rpc('read_pilot_knowledge_index_jobs', p_org=str(org), p_profile=azure.profile, p_limit=4)
                assert {row['id'] for row in sources} == {f['seed'], response.json()['id'], approved}
                assert await queue.rpc('read_pilot_knowledge_index_jobs', p_org=str(uuid4()), p_profile=azure.profile,
                                       p_limit=2) == []
                schedule = {'p_profile': azure.profile, 'p_mode': jira.mode, 'p_origin': jira.origin, 'p_project': 'PILOT'}
                # Unindexed sources are due now; another organization has nothing waiting.
                assert await queue.rpc('pilot_next_work_seconds', p_org=f['org'], **schedule) == 0
                assert await queue.rpc('pilot_next_work_seconds', p_org=str(uuid4()), **schedule) is None
                for row in sources:
                    assert await queue.rpc('record_knowledge_index_job', p_source=row['id'], p_revision=row['revision'],
                                           p_profile=azure.profile, p_ready=False) is True
                # Failed index attempts wait an hour, so the earliest work is the first delivery's Jira retry or
                # status check, which the delivery schedule puts at most 15 minutes out; the quota-failed one never returns.
                assert 0 < await queue.rpc('pilot_next_work_seconds', p_org=f['org'], **schedule) <= 900
                assert await queue.rpc('pilot_next_work_seconds', p_org=f['org'], **{**schedule, 'p_mode': None}) > 3500
                # Fast-forward just the fixture's drain clock; the actual worker still takes/reacquires its lease.
                assert await queue.rpc('pilot_reset_pending', p_org=f['org']) is False
                assert await queue.rpc('pilot_reset_pending', p_org=str(uuid4())) is None
                initial = str(uuid4())
                assert (await queue.rpc('pilot_reset_step', p_org=f['org'], p_lease=initial, p_step='claim'))['wait'] > 0
                # An interrupted reset stays pending until a worker finishes it.
                assert await queue.rpc('pilot_reset_pending', p_org=f['org']) is True
                assert ask(api, f).json()['error']['code'] == 'pilot_reset'
                assert (await queue.rpc('pilot_reset_step', p_org=f['org'], p_lease=str(uuid4()), p_step='claim'))['phase'] == 'busy'
                await queue.rpc('pilot_reset_step', p_org=f['org'], p_lease=initial, p_step='release')
                sql("""update mastermind_private.public_pilot set reset_started_at = clock_timestamp() - interval '70 seconds'
                        where organization_id = :'org';""", org=f['org'])
                result = await reset_pilot(queue, None, azure, UUID(f['org']), jira)
                assert result == {'phase': 'done', 'search_entries_removed': 3, 'jira_labeled': 1, 'jira_pending': 0}
                assert await queue.rpc('pilot_reset_pending', p_org=f['org']) is False
                assert azure.rebuilt and jira_backend.creates == 1
                assert 'mastermind-pilot-reset' in jira_backend.issues[f'mastermind-{first}']['fields']['labels']
                assert (await reset_pilot(queue, None, azure, UUID(f['org']), jira))['phase'] == 'done'

        asyncio.run(exercise())
        result = api.get(f"/v1/projects/{f['project']}/knowledge", headers=f['sessions']['alex'])
        assert result.status_code == 200 and [row['id'] for row in result.json()] == [f['seed']]
        assert api.get(f'/v1/requests/{first}', headers=f['sessions']['alex']).status_code == 404
        assert api.get(f"/v1/projects/{f['project']}/questions", headers=f['sessions']['alex']).json() == {'questions': []}
        assert sql("""select used from mastermind_private.pilot_daily_usage
                      where bucket = '00000000-0000-0000-0000-000000000000' and kind = 'jira';""") == '1'
