'use client';

import type { Session } from '@supabase/supabase-js';
import { ArrowRight, BadgeCheck, FileText, FolderKanban, Inbox, LockKeyhole, RefreshCw, Send } from 'lucide-react';
import { Fragment, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import {
  createLiveClient, describeLiveError, LiveRequestError, openCitedPassage,
  settleProjects, type LiveAnswer, type LiveCitation, type LiveClient, type LiveProject, type LiveProjectsState,
  type LiveRequestOptions, type LiveRequestTab,
} from '@/lib/live-client';
import { pilotPersonas, pilotRoles, pilotSessionMarker, publicPilotEnabled, type PilotIdentity, type PilotRole } from '@/lib/pilot-entry';
import { idleRefreshMs, pilotWakeSeconds, waitForLiveApi, wakeNoticeDelayMs, type WakeStatus } from '@/lib/pilot-wake';
import LiveInfrastructure from './LiveInfrastructure';
import { LiveProjectActivityView } from './LiveJira';
import LiveKnowledge, { sourceKinds } from './LiveKnowledge';
import { LiveHandoff, LiveInbox, LiveProjectRequests, LiveRequestDetail } from './LiveTeamRequests';
import ProjectPicker from './ProjectPicker';

type BrandProps = { brand: ReactNode };

function Brand({ brand }: BrandProps) {
  return <div className="brand">{brand}<span>MasterMind<span className="brand-sub">Team intelligence</span></span></div>;
}

function Entry({ brand, children }: BrandProps & { children: ReactNode }) {
  return <main className="live-entry"><div className="live-entry-brand"><Brand brand={brand} /></div>{children}</main>;
}

type LiveApiWake = { status: WakeStatus; elapsed: number; retry: () => void };

// Starts on the sign-in page, so the API is usually awake by the time someone picks a role.
function useLiveApiWake(client: LiveClient | null): LiveApiWake {
  const [state, setState] = useState<{ status: WakeStatus; elapsed: number }>({ status: 'checking', elapsed: 0 });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!client) return;
    const controller = new AbortController();
    const started = Date.now();
    const seconds = () => Math.floor((Date.now() - started) / 1000);
    const timer = window.setInterval(() => setState({
      status: Date.now() - started >= wakeNoticeDelayMs ? 'waking' : 'checking', elapsed: seconds() }), 500);
    void waitForLiveApi(client.health, controller.signal).then(awake => {
      window.clearInterval(timer);
      if (!controller.signal.aborted) setState({ status: awake ? 'ready' : 'unavailable', elapsed: seconds() });
    });
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [client, attempt]);
  return { ...state, retry: () => { setState({ status: 'checking', elapsed: 0 }); setAttempt(value => value + 1); } };
}

const instantDemo = 'https://mastermind-demo-pi.vercel.app/';

function WakeNotice({ wake }: { wake: LiveApiWake }) {
  if (wake.status === 'unavailable') return <section className="panel live-wake" aria-labelledby="live-wake-title">
    <h1 id="live-wake-title">The live pilot didn’t start</h1>
    <p role="alert">It usually wakes up in about {pilotWakeSeconds} seconds. Try again, or explore the <a href={instantDemo}>instant demo</a> instead.</p>
    <button type="button" className="button primary" onClick={wake.retry}>Try again</button>
  </section>;
  if (wake.status !== 'waking') return <p role="status">Connecting to the live pilot…</p>;
  const shown = Math.min(wake.elapsed, pilotWakeSeconds);
  return <section className="panel live-wake" aria-labelledby="live-wake-title">
    <h1 id="live-wake-title">Waking up the live pilot</h1>
    <p>It sleeps when no one is using it, so the first visit takes about {pilotWakeSeconds} seconds. Your workspace opens on its own.</p>
    <div className="live-wake-meter" role="progressbar" aria-label="Waking up the live pilot" aria-valuemin={0}
      aria-valuemax={pilotWakeSeconds} aria-valuenow={shown} aria-valuetext={`${wake.elapsed} of about ${pilotWakeSeconds} seconds`}>
      <span style={{ width: `${Math.min(95, (wake.elapsed / pilotWakeSeconds) * 100)}%` }} />
    </div>
    <p className="quiet-note">{wake.elapsed < pilotWakeSeconds ? `${wake.elapsed} s` : 'Almost there. A slow start can take up to a minute.'}</p>
  </section>;
}

function SignIn({ client, brand, onVisitor, wake }: BrandProps & { client: LiveClient; onVisitor: (visitor: PilotIdentity) => void; wake: LiveApiWake }) {
  const [busy, setBusy] = useState<PilotRole | 'account' | null>(null);
  const [problem, setProblem] = useState<{ area: 'pilot' | 'account'; text: string } | null>(null);
  const pending = useRef(false);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current) return;
    const fields = new FormData(event.currentTarget);
    pending.current = true;
    setBusy('account');
    setProblem(null);
    try {
      const { error } = await client.auth.signInWithPassword({
        email: String(fields.get('email') ?? '').trim(), password: String(fields.get('password') ?? ''),
      });
      if (error) setProblem({ area: 'account', text: error.status === 429 ? 'Too many attempts. Wait and try again.' :
        error.status === 400 ? 'The email or password did not match. Try again.' : 'Sign-in is unavailable. Try again.' });
    } catch {
      setProblem({ area: 'account', text: 'Sign-in is unavailable. Try again.' });
    } finally {
      pending.current = false;
      setBusy(null);
    }
  }

  async function tryAs(role: PilotRole) {
    if (pending.current) return;
    pending.current = true;
    setBusy(role);
    setProblem(null);
    try {
      const visitor = await client.tryAs(role);
      if (!visitor || visitor.role !== role) throw new Error('Pilot sign-in did not return the selected role');
      onVisitor(visitor);
    } catch (error) {
      setProblem({ area: 'pilot', text: error instanceof LiveRequestError && error.status === 429 ?
        'Too many sign-in attempts. Wait a minute and try again.' : 'The connected pilot is unavailable. Try again shortly.' });
    } finally {
      pending.current = false;
      setBusy(null);
    }
  }

  return <Entry brand={brand}>
    <section className="panel live-sign-in" aria-labelledby="sign-in-title">
      <h1 id="sign-in-title">Sign in to your workspace</h1>
      <p>Ask questions in your projects and follow replies in the team inbox.</p>
      {publicPilotEnabled && <section className="live-pilot-entry" aria-labelledby="pilot-entry-title">
        <h2 id="pilot-entry-title">Explore the connected pilot</h2>
        <p>Activity is shared and resets nightly. Use fictional data only.</p>
        <div className="live-pilot-roles">
          {pilotRoles.map(role => <button key={role} type="button" className="button secondary live-pilot-role"
            onClick={() => void tryAs(role)} disabled={busy !== null}>
            <span>{busy === role ? `Opening ${pilotPersonas[role].name}…` : `Try as ${pilotPersonas[role].name}`}</span>
            <small>{pilotPersonas[role].focus}</small>
            <ArrowRight size={16} aria-hidden="true" />
          </button>)}
        </div>
        {wake.status === 'waking' && <p className="live-wake-inline" role="status">
          <span aria-hidden="true" />Waking up the live pilot, about {pilotWakeSeconds} seconds. You can choose a role now.</p>}
        {wake.status === 'unavailable' && <p className="live-wake-inline unavailable" role="status">
          The live pilot isn’t responding yet.{' '}<button type="button" className="text-button" onClick={wake.retry}>Check again</button></p>}
        {problem?.area === 'pilot' && <p className="live-error" role="alert">{problem.text}</p>}
        {busy && busy !== 'account' && <span className="sr-only" role="status">Opening the fictional workspace</span>}
      </section>}
      <form className="live-form" onSubmit={signIn}>
        <label htmlFor="live-email">Email</label>
        <input id="live-email" name="email" type="email" autoComplete="username" required disabled={busy !== null} />
        <label htmlFor="live-password">Password</label>
        <input id="live-password" name="password" type="password" autoComplete="current-password" required disabled={busy !== null} />
        {problem?.area === 'account' && <p className="live-error" role="alert">{problem.text}</p>}
        <button type="submit" className="button primary" disabled={busy !== null}>{busy === 'account' ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </section>
  </Entry>;
}

function useLiveProjects(client: LiveClient, token: string) {
  const [state, setState] = useState<LiveProjectsState | null>(null);
  const [revision, setRevision] = useState(0);
  const refresh = () => setRevision(value => value + 1);

  useEffect(() => {
    const controller = new AbortController();
    void client.listProjects(token, controller.signal).then(projects => {
      if (!controller.signal.aborted) setState(previous => settleProjects(previous, { projects }));
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setState(previous => settleProjects(previous, { error }));
    });
    return () => controller.abort();
  }, [client, token, revision]);

  useEffect(() => {
    const revalidate = () => setRevision(value => value + 1);
    let lastActive = Date.now();
    const active = () => { lastActive = Date.now(); };
    const activity = ['pointerdown', 'keydown', 'scroll'] as const;
    // Background refreshes stop for hidden or unattended tabs, so an open tab never keeps the API awake.
    const poll = () => { if (document.visibilityState === 'visible' && Date.now() - lastActive < idleRefreshMs) revalidate(); };
    window.addEventListener('focus', revalidate);
    for (const name of activity) window.addEventListener(name, active, { passive: true });
    const timer = window.setInterval(poll, 30000);
    return () => {
      window.removeEventListener('focus', revalidate);
      for (const name of activity) window.removeEventListener(name, active);
      window.clearInterval(timer);
    };
  }, []);

  return { state, refresh, revision };
}

type SourceState = { status: 'loading' } | { status: 'ready'; span: ReturnType<typeof openCitedPassage> };
type OpenSource = { questionId: string; citation: LiveCitation } & SourceState;

function stillCited(source: OpenSource, entries: LiveAnswer[]) {
  return entries.some(entry => entry.id === source.questionId && entry.citations.some(c =>
    c.source_id === source.citation.source_id && c.start === source.citation.start && c.end === source.citation.end
    && c.title === source.citation.title && c.excerpt === source.citation.excerpt));
}

const outcomes: Record<LiveAnswer['outcome'], string> = {
  answer: 'Cited answer', gap: 'No matching evidence', source_unavailable: 'Source unavailable', clarify: 'More detail needed',
  conflict: 'Conflicting guidance', access: 'Unable to safely share', outside_scope: 'Owner outside project scope', routed: 'Team request sent',
};

function Questions({ client, token, project, revision, onAccessChanged, onOpenRequest }: {
  client: LiveClient; token: string; project: LiveProject; revision: number; onAccessChanged: () => void; onOpenRequest: (id: string) => void;
}) {
  const [question, setQuestion] = useState('');
  const [allowHandoff, setAllowHandoff] = useState(false);
  const [options, setOptions] = useState<LiveRequestOptions | null>(null);
  const [optionError, setOptionError] = useState(false);
  const [history, setHistory] = useState<LiveAnswer[] | null>(null);
  const [historyError, setHistoryError] = useState('');
  const [source, setSource] = useState<OpenSource | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [submissionStatus, setSubmissionStatus] = useState('');
  const attempt = useRef<{ text: string; key: string; allowHandoff: boolean } | null>(null);
  const askRequest = useRef<AbortController | null>(null);
  const sourceRequest = useRef<AbortController | null>(null);
  const historyRequest = useRef<AbortController | null>(null);
  const sourceTrigger = useRef<HTMLButtonElement | null>(null);
  useEffect(() => () => { askRequest.current?.abort(); sourceRequest.current?.abort(); }, []);

  useEffect(() => {
    const controller = new AbortController();
    historyRequest.current = controller;
    void client.questions(project.id, token, controller.signal).then(entries => {
      if (controller.signal.aborted) return;
      setHistory(entries);
      setSource(open => open && stillCited(open, entries) ? open : null);
      setHistoryError('');
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return;
      sourceRequest.current?.abort();
      setHistory([]);
      setSource(null);
      setHistoryError(describeLiveError(failure));
    });
    return () => controller.abort();
  }, [client, project.id, token, revision]);

  useEffect(() => {
    if (project.visibility !== 'shared') return;
    const controller = new AbortController();
    void client.requestOptions(project.id, token, controller.signal).then(result => {
      if (!controller.signal.aborted) { setOptions(result); setOptionError(false); }
    }).catch(() => {
      if (!controller.signal.aborted) { setOptions(null); setOptionError(true); }
    });
    return () => controller.abort();
  }, [client, project.id, project.visibility, token, revision]);

  const openSource = source && history && stillCited(source, history) ? source : null;

  function closeSource() {
    sourceRequest.current?.abort();
    setSource(null);
    sourceTrigger.current?.focus();
  }

  function failed(failure: unknown) {
    setError(describeLiveError(failure));
    if (failure instanceof LiveRequestError && [401, 403, 404].includes(failure.status)) {
      historyRequest.current?.abort();
      setHistory([]);
      setSource(null);
      onAccessChanged();
    }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = question.trim();
    if (!text || askRequest.current) return;
    if (attempt.current?.text !== text || attempt.current.allowHandoff !== allowHandoff) {
      attempt.current = { text, allowHandoff, key: crypto.randomUUID() };
    }
    const controller = new AbortController();
    askRequest.current = controller;
    setBusy(true);
    setError('');
    setSubmissionStatus('');
    try {
      const result = await client.ask(project.id, text, allowHandoff, attempt.current.key, token, controller.signal);
      if (controller.signal.aborted) return;
      historyRequest.current?.abort();
      setHistory(entries => [result, ...(entries ?? []).filter(entry => entry.id !== result.id)].slice(0, 50));
      setHistoryError('');
      setQuestion('');
      setAllowHandoff(false);
      setSubmissionStatus('Question saved to history.');
      attempt.current = null;
      onAccessChanged();
    } catch (failure) {
      if (!controller.signal.aborted) failed(failure);
    } finally {
      askRequest.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function showSource(questionId: string, citation: LiveCitation) {
    sourceRequest.current?.abort();
    const controller = new AbortController();
    sourceRequest.current = controller;
    setError('');
    setSource({ status: 'loading', questionId, citation });
    try {
      const document = await client.source(citation.source_id, token, controller.signal);
      const span = openCitedPassage(citation, document, project.id);
      if (!controller.signal.aborted) setSource({ status: 'ready', questionId, citation, span });
    } catch (failure) {
      if (!controller.signal.aborted) { setSource(null); failed(failure); }
    }
  }

  return <>
    <div className="page-heading live-heading">
      <div><h1>{project.name}</h1><p>Find answers in this project’s permitted sources.</p></div>
      <span className="tag neutral"><LockKeyhole size={13} aria-hidden="true" />{project.visibility === 'shared' ? 'Shared project' : 'Private project'}</span>
    </div>
    <section className="panel live-question" aria-labelledby="live-ask-title">
      <h2 id="live-ask-title">Ask a project question</h2>
      <form className="live-form" onSubmit={ask}>
        <label htmlFor="live-question">Question</label>
        <textarea id="live-question" maxLength={2000} rows={3} required value={question} disabled={busy}
          aria-describedby={project.visibility === 'shared' ? 'live-question-sharing' : undefined}
          onChange={event => setQuestion(event.target.value)} placeholder="What do you need to know?" />
        {project.visibility === 'shared' && <div className="live-consent">
          <label><input type="checkbox" checked={allowHandoff} disabled={busy} aria-describedby="live-question-sharing"
            onChange={event => setAllowHandoff(event.target.checked)} /> Send to the verified owner if no answer is found</label>
          <p id="live-question-sharing" className="quiet-note">
            If selected, your question and the approved project label may be shared with the owning team. Leave out sensitive details.
          </p>
        </div>}
        <button className="button primary" type="submit" disabled={busy || !question.trim()}>
          <Send size={15} aria-hidden="true" />{busy ? 'Looking for evidence…' : 'Ask question'}
        </button>
      </form>
      {error && <p className="live-error" role="alert">{error}</p>}
      <span role="status" className="sr-only">{submissionStatus}</span>
    </section>
    <section className="live-result" aria-labelledby="live-history-title">
      <div className="live-history-heading"><h2 id="live-history-title">Question history</h2><span>Only you can see this history.</span></div>
      {optionError && <p className="quiet-note">Team handoff options could not load.{' '}
        <button type="button" className="text-button" onClick={onAccessChanged}>Refresh handoff options</button></p>}
      {historyError ? <div><p className="live-error" role="alert">{historyError}</p>
        <button type="button" className="text-button" onClick={onAccessChanged}>Refresh history</button></div> :
      history === null ? <p role="status">Loading your question history…</p> : !history.length ?
      <p className="quiet-note">Questions you ask in this project will appear here.</p> : history.map(entry => <Fragment key={entry.id}>
        <article className="panel live-answer" aria-labelledby={`question-${entry.id}`}>
          <h3 id={`question-${entry.id}`}>{entry.question}</h3>
          <time dateTime={entry.created_at}>{new Date(entry.created_at).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'})}</time>
          <h4>{outcomes[entry.outcome]}</h4>
          <p className="live-answer-message">{entry.message}</p>
          {(entry.outcome === 'gap' || entry.outcome === 'routed') && project.visibility === 'shared' && <LiveHandoff client={client} token={token} entry={entry}
            options={options} onOpen={onOpenRequest} onRefresh={onAccessChanged} />}
          {!!entry.citations.length && <div className="live-citations" aria-label="Supporting sources">
            {entry.citations.map(citation => {
              const expanded = openSource?.status === 'ready' && openSource.questionId === entry.id &&
                openSource.citation.source_id === citation.source_id && openSource.citation.start === citation.start && openSource.citation.end === citation.end;
              const Icon = citation.kind === 'approved_answer' ? BadgeCheck : FileText;
              return <button type="button" className="citation" key={`${citation.source_id}:${citation.start}:${citation.end}`} aria-expanded={expanded}
                onClick={event => {
                  sourceTrigger.current = event.currentTarget;
                  if (expanded) closeSource(); else void showSource(entry.id, citation);
                }}>
                <Icon size={16} aria-hidden="true" /><span>{citation.title}{citation.version !== null && <small>Version {citation.version}</small>}
                  {citation.page !== null && <small>Page {citation.page}</small>}</span>
              </button>;
            })}
          </div>}
        </article>
        {openSource?.questionId === entry.id && (openSource.status === 'loading' ?
          <p role="status" className="quiet-note">Checking access to the source…</p> :
          <section className="panel live-source" aria-labelledby="live-source-title">
            <div className="panel-heading"><h3 id="live-source-title">{openSource.citation.title}</h3>
              <button className="text-button" type="button" onClick={closeSource}>Close source</button></div>
            <p className="quiet-note">{sourceKinds[openSource.citation.kind]}
              {openSource.citation.owner && ` · ${openSource.citation.owner}`}
              {openSource.citation.published_at && <> · <time dateTime={openSource.citation.published_at}>
                {new Date(openSource.citation.published_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</time></>}
            </p>
            <blockquote>{openSource.span.before.replaceAll('\f', '\n\n')}<mark>{openSource.span.excerpt}</mark>{openSource.span.after.replaceAll('\f', '\n\n')}</blockquote>
          </section>)}
      </Fragment>)}
    </section>
  </>;
}

function requestFromLocation() {
  if (typeof window === 'undefined') return null;
  const request = new URLSearchParams(window.location.search).get('request');
  return request && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(request) ? request : null;
}

function setRequestLocation(id: string | null) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set('request', id);
  else url.searchParams.delete('request');
  if (url.href !== window.location.href) window.history.replaceState(window.history.state, '', url);
}

type WorkspaceSession = { access_token: string; user: { id: string; email?: string } };

function SignedIn({ client, session, brand, signOut }: BrandProps & { client: LiveClient; session: WorkspaceSession; signOut: () => void }) {
  const { state, refresh, revision } = useLiveProjects(client, session.access_token);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [screen, setScreen] = useState<'questions' | 'requests' | 'knowledge' | 'inbox' | 'infrastructure' | 'activity'>(
    () => requestFromLocation() ? 'inbox' : 'questions');
  const [inboxTab, setInboxTab] = useState<LiveRequestTab>('incoming');
  const [requestId, setRequestId] = useState(requestFromLocation);
  const selected = state?.projects.find(project => project.id === selectedId);
  const shared = { client, token: session.access_token, revision, onRefresh: refresh };
  const backLabel = { inbox: 'Back to team inbox', requests: 'Back to project requests', questions: 'Back to questions',
    knowledge: 'Back to knowledge', infrastructure: 'Back to infrastructure receipt', activity: 'Back to activity' }[screen];
  const changeScreen = (next: typeof screen) => { setRequestLocation(null); setRequestId(null); setScreen(next); };
  const openRequest = (id: string) => { setRequestLocation(id); setRequestId(id); window.scrollTo({ top: 0, behavior: 'instant' }); };
  const openInfrastructureRequest = (id: string) => { setScreen('requests'); openRequest(id); };
  return <div className="app-shell live-shell">
    <aside className="sidebar live-sidebar">
      <Brand brand={brand} />
      <nav className="live-team-nav" aria-label="Team workflow">
        <button type="button" className={`nav-item ${screen === 'inbox' ? 'active' : ''}`}
          aria-current={screen === 'inbox' ? 'page' : undefined} onClick={() => changeScreen('inbox')}>
          <Inbox size={18} aria-hidden="true" /> Team inbox
        </button>
      </nav>
      <nav className="live-projects" aria-label="Projects">
        <div className="nav-label with-action">Projects
          <button type="button" title="Refresh projects" aria-label="Refresh projects" onClick={refresh}><RefreshCw size={15} /></button>
        </div>
        <ProjectPicker projects={state?.projects ?? []} selectedId={screen === 'inbox' ? null : selected?.id} onSelect={id => {
          setSelectedId(id);
          changeScreen('questions');
        }} />
      </nav>
    </aside>
    <main className="main" id="live-main">
      <header className="topbar live-topbar">
        <div className="live-account"><span>Workspace</span><small>{session.user.email}</small></div>
        <button type="button" className="button secondary" onClick={signOut}>Sign out</button>
      </header>
      <div className="page-content live-content">
        {requestId ? <LiveRequestDetail key={requestId} {...shared} id={requestId} backLabel={backLabel} onBack={() => changeScreen(screen)} /> :
          screen === 'inbox' ? <LiveInbox {...shared} tab={inboxTab} onTabChange={setInboxTab} onOpen={openRequest} /> :
          !state ? <p role="status">Loading your projects…</p> : state.error && !state.projects.length ?
          <div className="panel live-empty"><h1>Projects could not load</h1><p role="alert">{state.error}</p>
            <button type="button" className="button secondary" onClick={refresh}>Try again</button></div> : <>
          {state.error && <p className="quiet-note" role="alert">Projects could not refresh. {state.error}{' '}
            <button type="button" className="text-button" onClick={refresh}>Try again</button></p>}
          {selected ? <>
          <div className="live-request-tabs live-project-tabs" role="group" aria-label="Project view">
            <button type="button" aria-pressed={screen === 'questions'} onClick={() => changeScreen('questions')}>Questions</button>
            <button type="button" aria-pressed={screen === 'knowledge'} onClick={() => changeScreen('knowledge')}>Knowledge</button>
            {selected.visibility === 'shared' && <>
              <button type="button" aria-pressed={screen === 'requests'} onClick={() => changeScreen('requests')}>Project requests</button>
              <button type="button" aria-pressed={screen === 'infrastructure'} onClick={() => changeScreen('infrastructure')}>Infrastructure request</button>
              <button type="button" aria-pressed={screen === 'activity'} onClick={() => changeScreen('activity')}>Activity</button>
            </>}
          </div>
          {screen === 'requests' && selected.visibility === 'shared' ?
            <LiveProjectRequests key={selected.id} {...shared} projectId={selected.id} name={selected.name} onOpen={openRequest} /> :
          screen === 'knowledge' ? <LiveKnowledge key={selected.id} {...shared} project={selected} /> :
          screen === 'infrastructure' && selected.visibility === 'shared' ?
            <LiveInfrastructure key={selected.id} {...shared} projectId={selected.id} name={selected.name} onOpen={openInfrastructureRequest} /> :
          screen === 'activity' && selected.visibility === 'shared' ?
            <LiveProjectActivityView key={selected.id} {...shared} projectId={selected.id} name={selected.name} onOpen={openRequest} /> :
            <Questions key={selected.id} client={client} token={session.access_token} project={selected} revision={revision}
              onAccessChanged={refresh} onOpenRequest={openRequest} />}
          </> : <section className="panel live-empty">
            <FolderKanban size={24} aria-hidden="true" />
            <h1>{state.projects.length ? 'Choose a project' : 'No projects available'}</h1>
            <p>{state.projects.length ? 'Select a project to ask a question and check its sources.' :
              'Ask a project owner to grant your account access, then refresh your projects.'}</p>
          </section>}
          </>}
      </div>
    </main>
  </div>;
}

let browserClient: LiveClient | undefined;

function workspaceClient() {
  try {
    return typeof window === 'undefined' ? createLiveClient() : (browserClient ??= createLiveClient());
  } catch {
    return null;
  }
}

export default function LiveWorkspace({ brand }: BrandProps) {
  const [client] = useState(workspaceClient);
  const wake = useLiveApiWake(client);
  const [session, setSession] = useState<Session | null | undefined>(undefined);
  const [visitor, setVisitor] = useState<PilotIdentity | null | undefined>(publicPilotEnabled ? undefined : null);
  const [signingOut, setSigningOut] = useState(false);
  const [signOutError, setSignOutError] = useState('');
  useEffect(() => {
    if (!client) return;
    const { data: { subscription } } = client.auth.onAuthStateChange((_event, active) => setSession(active));
    const controller = new AbortController();
    if (publicPilotEnabled) void client.readVisitor(controller.signal).catch(() => null).then(active => {
      if (!controller.signal.aborted) setVisitor(active);
    });
    return () => { subscription.unsubscribe(); controller.abort(); };
  }, [client]);

  async function signOut() {
    if (!client || signingOut) return;
    setSigningOut(true);
    setSignOutError('');
    try {
      if (visitor) {
        await client.signOutVisitor();
        setVisitor(null);
      }
      if (session) {
        const { error } = await client.auth.signOut({ scope: 'local' });
        if (error) throw error;
        setSession(null);
      }
    } catch {
      setSignOutError('Couldn’t sign out. Try again.');
    } finally {
      setSigningOut(false);
    }
  }

  if (!client) return <Entry brand={brand}><h1>Workspace unavailable</h1><p>The live workspace is not configured.</p></Entry>;
  if (signingOut) return <Entry brand={brand}><p role="status">Signing out…</p></Entry>;
  if (signOutError && (session || visitor)) return <Entry brand={brand}><p className="live-error" role="alert">{signOutError}</p>
    <button className="button primary" type="button" onClick={() => void signOut()}>Retry sign out</button></Entry>;
  if (session === undefined || (!session && visitor === undefined)) return <Entry brand={brand}><p role="status">Checking your session…</p></Entry>;
  const active = session ?? (visitor ? { access_token: pilotSessionMarker,
    user: { id: visitor.id, email: `${pilotPersonas[visitor.role].name} · Fictional pilot` } } : null);
  if (!active) return <SignIn client={client} brand={brand} onVisitor={setVisitor} wake={wake} />;
  if (wake.status !== 'ready') return <Entry brand={brand}><WakeNotice wake={wake} /></Entry>;
  return <SignedIn key={`${active.user.id}:${visitor ? 'visitor' : 'account'}`} client={client} session={active} brand={brand} signOut={() => void signOut()} />;
}
