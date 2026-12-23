'use client';

import { ArrowLeft, ArrowRight, ChevronRight, Inbox, RefreshCw, Send } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  describeLiveError, LiveRequestError, type LiveAnswer, type LiveClient, type LiveReplyVersion,
  type LiveRequestAction, type LiveRequestOptions, type LiveRequestPage, type LiveRequestSummary,
  type LiveRequestTab, type LiveTeamRequest,
} from '@/lib/live-client';
import { InfrastructureFacts } from './LiveInfrastructure';
import { JiraDelivery, JiraSummary } from './LiveJira';
import { indexLabels } from './LiveKnowledge';

type LiveContext = { client: LiveClient; token: string };
type RefreshContext = LiveContext & { revision: number; onRefresh: () => void };

const tabs: { id: LiveRequestTab; name: string; empty: string }[] = [
  { id: 'incoming', name: 'Incoming', empty: 'Requests sent to your team will appear here.' },
  { id: 'waiting', name: 'Waiting for answers', empty: 'Requests your team is waiting on will appear here.' },
  { id: 'answered', name: 'Answered', empty: 'Requests you can access will move here when a receiving team replies.' },
];

function DateTime({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</time>;
}

function RequestStatus({ status }: { status: LiveRequestSummary['status'] }) {
  return <span className={`tag ${status === 'answered' ? 'success' : 'warm'}`}>
    {status === 'answered' ? 'Answered' : status === 'in_review' ? 'In review' : 'Awaiting reply'}
  </span>;
}

export function LiveHandoff({ client, token, entry, options, onOpen, onRefresh }: LiveContext & {
  entry: LiveAnswer; options: LiveRequestOptions | null; onOpen: (id: string) => void; onRefresh: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [routeId, setRouteId] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  const routeInput = useRef<HTMLSelectElement>(null);
  const shareInput = useRef<HTMLTextAreaElement>(null);
  const editTrigger = useRef<HTMLButtonElement>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (editing) (routeInput.current ?? shareInput.current)?.focus({ preventScroll: true });
  }, [editing]);

  const linked = options?.links.find(link => link.question_id === entry.id);
  const routes = (options?.routes ?? []).filter(candidate => !entry.route_id || candidate.id === entry.route_id);
  const route = routes.find(candidate => candidate.id === routeId) ?? (routes.length === 1 ? routes[0] : undefined);
  if (linked) return <button type="button" className="button secondary" onClick={() => onOpen(linked.request_id)}>
    Open request and latest reply <ArrowRight size={15} aria-hidden="true" />
  </button>;
  if (entry.outcome === 'routed') return null;
  if (!routes.length) return options ? <p className="quiet-note">No verified receiving team is available for this question.</p> : null;

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!route || !text.trim() || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError('');
    try {
      const saved = await client.sendHandoff(entry.id, route.id, text, token, controller.signal);
      if (!controller.signal.aborted) onOpen(saved.id);
    } catch (failure) {
      if (controller.signal.aborted) return;
      setError(describeLiveError(failure));
      if (failure instanceof LiveRequestError && [401, 403, 404, 409].includes(failure.status)) onRefresh();
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return editing ? <form className="live-form live-handoff" onSubmit={send}>
    {routes.length > 1 && <><label htmlFor={`route-${entry.id}`}>Verified receiving team</label>
      <select ref={routeInput} id={`route-${entry.id}`} value={route?.id ?? ''} onChange={event => setRouteId(event.target.value)} required disabled={busy}>
        <option value="">Select a team</option>
        {routes.map(candidate => <option key={candidate.id} value={candidate.id}>
          {candidate.receiving_team} (from {candidate.sending_team})
        </option>)}
      </select></>}
    {route && <p className="live-route"><strong>{route.sending_team}</strong><ArrowRight size={15} aria-label="to" />
      <strong>{route.receiving_team}</strong></p>}
    <p id={`sharing-${entry.id}`} className="quiet-note">
      {route && <>Shared project context: <strong>{route.shared_context}</strong>. </>}
      Only the question below and the shared project context will be sent. Remove credentials, restricted details, and private source text.
    </p>
    <label htmlFor={`handoff-${entry.id}`}>Question to share</label>
    <textarea ref={shareInput} id={`handoff-${entry.id}`} aria-describedby={`sharing-${entry.id}`} rows={3} maxLength={2000} value={text}
      onChange={event => setText(event.target.value)} required disabled={busy} />
    {error && <p role="alert" className="live-error">{error}</p>}
    <div className="live-request-actions">
      <button type="submit" className="button primary" disabled={busy || !route || !text.trim()}>
        <Send size={15} aria-hidden="true" />{busy ? 'Sending…' : 'Send team request'}
      </button>
      <button type="button" className="button secondary" disabled={busy} onClick={() => {
        setEditing(false);
        requestAnimationFrame(() => editTrigger.current?.focus());
      }}>Cancel</button>
    </div>
  </form> : <button ref={editTrigger} type="button" className="button secondary" onClick={() => {
    setText(entry.question); setError(''); setEditing(true);
  }}>
    Send to a team <ArrowRight size={15} aria-hidden="true" />
  </button>;
}

type ListScope = { projectId: string; tab?: never } | { projectId?: never; tab: LiveRequestTab };

function RequestPage({ client, token, revision, onRefresh, projectId, tab, onOpen }: RefreshContext & ListScope & {
  onOpen: (id: string) => void;
}) {
  const [history, setHistory] = useState<(string | null)[]>([null]);
  const before = history.at(-1) ?? null;
  const [state, setState] = useState<{ cursor: string | null; data?: LiveRequestPage; error?: string } | null>(null);
  const visible = state?.cursor === before ? state : null;

  useEffect(() => {
    const controller = new AbortController();
    void client.teamRequests(projectId !== undefined ? { projectId } : { tab }, before, token, controller.signal).then(data => {
      if (!controller.signal.aborted) setState({ cursor: before, data });
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setState({ cursor: before, error: describeLiveError(failure) });
    });
    return () => controller.abort();
  }, [client, token, revision, projectId, tab, before]);

  return <div className="live-request-results">
    {!visible ? <p className="quiet-note" role="status">Loading requests…</p> : visible.error ? <div role="alert">
      <p className="live-error">{visible.error}</p><button type="button" className="button secondary" onClick={onRefresh}>Try again</button>
    </div> : visible.data?.requests.length ? <ul className="live-request-list" aria-label="Requests">
      {visible.data.requests.map(request => <li key={request.id}>
        <button type="button" className="live-request-row" onClick={() => onOpen(request.id)}>
          <span className="live-request-row-copy"><strong>{request.question}</strong>
            <span className="live-request-meta">{request.kind === 'infrastructure' && 'Infrastructure · '}{request.shared_context} · {request.sending_team} to {request.receiving_team}</span>
            <span className="live-request-meta"><DateTime value={request.created_at} /></span>
            <JiraSummary request={request} />
          </span>
          <RequestStatus status={request.status} /><ChevronRight size={17} className="live-request-chevron" aria-hidden="true" />
        </button>
      </li>)}
    </ul> : <p className="quiet-note">{before ? 'There are no more requests on this page.' : projectId ? 'No team requests for this project yet.' : tabs.find(item => item.id === tab)?.empty}</p>}
    {(history.length > 1 || visible?.data?.next_before) && <nav aria-label="Request pages" className="live-request-actions">
      <button type="button" className="button secondary" disabled={history.length < 2}
        onClick={() => setHistory(cursors => cursors.slice(0, -1))}>Previous page</button>
      <button type="button" className="button secondary" disabled={!visible?.data?.next_before}
        onClick={() => setHistory(cursors => [...cursors, visible?.data?.next_before ?? null])}>Next page</button>
    </nav>}
  </div>;
}

function RefreshButton({ onRefresh }: { onRefresh: () => void }) {
  return <button type="button" className="button secondary" onClick={onRefresh}>
    <RefreshCw size={15} aria-hidden="true" /> Refresh requests
  </button>;
}

export function LiveInbox({ tab, onTabChange, ...props }: RefreshContext & {
  tab: LiveRequestTab; onTabChange: (tab: LiveRequestTab) => void; onOpen: (id: string) => void;
}) {
  return <section aria-labelledby="live-inbox-title">
    <div className="page-heading live-request-heading">
      <div><h1 id="live-inbox-title">Team inbox</h1><p>Review incoming handoffs and track replies from other teams.</p></div>
      <RefreshButton onRefresh={props.onRefresh} />
    </div>
    <div className="live-request-tabs" role="group" aria-label="Filter requests">
      {tabs.map(item => <button key={item.id} type="button" aria-pressed={tab === item.id} onClick={() => onTabChange(item.id)}>{item.name}</button>)}
    </div>
    <RequestPage key={tab} {...props} tab={tab} />
  </section>;
}

export function LiveProjectRequests({ name, ...props }: RefreshContext & { projectId: string; name: string; onOpen: (id: string) => void }) {
  return <section aria-labelledby="live-project-requests-title">
    <div className="page-heading live-request-heading">
      <div><h1 id="live-project-requests-title">Project requests</h1><p>{name}</p></div>
      <RefreshButton onRefresh={props.onRefresh} />
    </div>
    <RequestPage {...props} />
  </section>;
}

const approvalLabels = { unapproved: 'Not approved for reuse', approved: 'Approved for reuse', superseded: 'Superseded', withdrawn: 'Approval withdrawn' };

function ReplyReading({ reply, reusable }: { reply: LiveReplyVersion; reusable: boolean }) {
  return <>
    <div className="live-reply-meta">
      <DateTime value={reply.created_at} />
      {reusable && <span className={`tag ${reply.approval_status === 'approved' ? 'success' : 'neutral'}`}>{approvalLabels[reply.approval_status]}</span>}
      {reusable && reply.index_status && <span className="live-request-meta">{indexLabels[reply.index_status]}</span>}
    </div>
    {reply.approval && <p className="live-request-meta">
      Recorded <DateTime value={reply.approval.approved_at} /> for {reply.approval.sending_team} and {reply.approval.receiving_team} in the original project.
      {reply.approval.withdrawn_at && <> Withdrawn <DateTime value={reply.approval.withdrawn_at} />.</>}
    </p>}
    <p className="live-reply-body">{reply.body}</p>
  </>;
}

export function LiveRequestDetail({ client, token, revision, onRefresh, id, backLabel, onBack }: RefreshContext & {
  id: string; backLabel: string; onBack: () => void;
}) {
  const [data, setData] = useState<LiveTeamRequest | null>(null);
  const [loadError, setLoadError] = useState('');
  const [actionError, setActionError] = useState('');
  const [notice, setNotice] = useState('');
  const [jiraFeedback, setJiraFeedback] = useState(false);
  const [body, setBody] = useState('');
  const [editVersion, setEditVersion] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const read = useRef<AbortController | null>(null);
  const command = useRef<AbortController | null>(null);
  const detailTitle = useRef<HTMLHeadingElement>(null);
  const loaded = data !== null;

  useEffect(() => () => command.current?.abort(), []);
  useEffect(() => { if (loaded) detailTitle.current?.focus(); }, [loaded]);
  useEffect(() => {
    if (command.current) return;
    const controller = new AbortController();
    read.current = controller;
    void client.teamRequest(id, token, controller.signal).then(item => {
      if (!controller.signal.aborted) { setData(item); setLoadError(''); }
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) { setData(null); setLoadError(describeLiveError(failure)); }
    });
    return () => controller.abort();
  }, [client, token, id, revision]);

  async function mutate(action: LiveRequestAction | { action: 'retry_jira' }) {
    if (command.current) return;
    read.current?.abort();
    const controller = new AbortController();
    command.current = controller;
    setBusy(true);
    setActionError('');
    setNotice('');
    setJiraFeedback(action.action === 'retry_jira');
    try {
      const saved = action.action === 'retry_jira' ? await client.retryJira(id, token, controller.signal) :
        await client.updateTeamRequest(id, action, token, controller.signal);
      if (controller.signal.aborted) return;
      setData(saved);
      setLoadError('');
      if (action.action === 'reply' || action.action === 'revise') { setBody(''); setEditVersion(null); }
      setNotice({ review: 'Request marked in review.', reply: 'Reply sent.', revise: 'Reply revision sent. It needs its own approval.',
        approve: 'Approval recorded for this version.', withdraw: 'Approval withdrawn for this version.',
        retry_jira: 'Jira follow-up queued. The internal request is unchanged.' }[action.action]);
    } catch (failure) {
      if (controller.signal.aborted) return;
      setActionError(describeLiveError(failure));
      if (failure instanceof LiveRequestError && [401, 404].includes(failure.status)) {
        setData(null);
        setLoadError(describeLiveError(failure));
      }
    } finally {
      command.current = null;
      if (!controller.signal.aborted) { setBusy(false); onRefresh(); }
    }
  }

  const latest = data?.replies[0];
  const canEdit = data?.incoming && (!latest || editVersion === latest.version);
  const staleRevision = data?.incoming && editVersion !== null && editVersion !== latest?.version;
  return <section aria-labelledby="live-request-title">
    <div className="live-request-toolbar">
      <button type="button" className="button secondary" onClick={onBack}><ArrowLeft size={15} aria-hidden="true" />{backLabel}</button>
      <RefreshButton onRefresh={onRefresh} />
    </div>
    <div className="page-heading live-request-heading">
      <h1 id="live-request-title" tabIndex={-1} ref={detailTitle}>{data?.kind === 'infrastructure' ? 'Infrastructure request' : 'Team request'}</h1>
      {data && <RequestStatus status={data.status} />}
    </div>
    {loadError ? <p className="live-error" role="alert">{loadError}</p> : !data ? <p className="quiet-note" role="status">Loading request…</p> : <>
      <article className="panel live-request-sheet" aria-label="Handoff details">
        <p className="live-route"><Inbox size={17} aria-hidden="true" /><strong>{data.sending_team}</strong>
          <ArrowRight size={15} aria-label="to" /><strong>{data.receiving_team}</strong></p>
        <h2>{data.question}</h2>
        <dl className="live-request-facts">
          <div><dt>Project context</dt><dd>{data.shared_context}</dd></div>
          <div><dt>Sent</dt><dd><DateTime value={data.created_at} /></dd></div>
          {data.reviewed_at && <div><dt>Reviewed</dt><dd><DateTime value={data.reviewed_at} /></dd></div>}
          <div><dt>Request ID</dt><dd>{data.id}</dd></div>
        </dl>
        {data.infrastructure && <InfrastructureFacts fields={data.infrastructure} />}
        <JiraDelivery request={data} busy={busy} onRetry={() => void mutate({ action: 'retry_jira' })} />
        {jiraFeedback && notice && <p className="live-workflow-notice" role="status">{notice}</p>}
        {jiraFeedback && actionError && <p className="live-error" role="alert">{actionError}</p>}
      </article>
      <section className="live-replies" aria-labelledby="live-reply-title">
        <div className="live-history-heading"><h2 id="live-reply-title">{latest ? `Latest reply · v${latest.version}` : 'Reply'}</h2></div>
        {latest ? <div className="panel live-request-sheet"><ReplyReading reply={latest} reusable={data.kind === 'question'} /></div> :
          <p className="quiet-note">{data.incoming ? 'The requesting team can read your reply as soon as you send it.' :
            `Waiting for ${data.receiving_team} to reply.`}</p>}
        {!jiraFeedback && notice && <p className="live-workflow-notice" role="status">{notice}</p>}
        {!jiraFeedback && actionError && <p className="live-error" role="alert">{actionError}</p>}
        {data.incoming && data.status === 'open' && <div className="live-request-actions">
          <button type="button" className="button secondary" disabled={busy} onClick={() => void mutate({ action: 'review' })}>Mark in review</button>
        </div>}
        {canEdit && <form className="live-form live-reply-editor" onSubmit={event => {
          event.preventDefault();
          if (body.trim()) void mutate(latest ? { action: 'revise', version: latest.version, body } : { action: 'reply', body });
        }}>
          <label htmlFor="workflow-reply">{latest ? 'New reply version' : 'Write a reply'}</label>
          <textarea id="workflow-reply" rows={5} maxLength={6000} value={body} required disabled={busy}
            onChange={event => setBody(event.target.value)} />
          {latest && <p className="quiet-note">A new version is sent to the requester without carrying over any approval.</p>}
          <div className="live-request-actions">
            <button type="submit" className="button primary" disabled={busy || !body.trim()}>
              <Send size={15} aria-hidden="true" />{busy ? 'Saving…' : latest ? 'Send revision' : 'Send reply'}
            </button>
            {latest && <button type="button" className="button secondary" disabled={busy}
              onClick={() => { setBody(''); setEditVersion(null); }}>Cancel revision</button>}
          </div>
        </form>}
        {data.incoming && latest && !canEdit && <div className="live-request-actions">
          {staleRevision && <p className="quiet-note">This reply changed while you were editing. Start from the latest version to revise it.</p>}
          <button type="button" className="button secondary" disabled={busy}
            onClick={() => { setBody(latest.body); setEditVersion(latest.version); setActionError(''); }}>Revise reply</button>
        </div>}
        {latest && data.can_approve && <section className="live-approval" aria-labelledby="live-approval-title">
          <h3 id="live-approval-title">Reuse approval</h3>
          <p>Approval applies only to version {latest.version} for {data.sending_team} and {data.receiving_team} in this project context.
            Reuse through search depends on indexing this version.</p>
          {latest.approval_status === 'unapproved' && <button type="button" className="button primary" disabled={busy || canEdit}
            onClick={() => void mutate({ action: 'approve', version: latest.version })}>Approve version {latest.version}</button>}
          {latest.approval_status === 'approved' && <button type="button" className="button secondary" disabled={busy || canEdit}
            onClick={() => void mutate({ action: 'withdraw', version: latest.version })}>Withdraw approval</button>}
        </section>}
        {data.replies.length > 1 && <details className="live-reply-archive">
          <summary>Earlier versions ({data.replies.length - 1})</summary>
          {data.replies.slice(1).map(reply => <article key={reply.version} className="live-archived-reply">
            <h3>Version {reply.version}</h3><ReplyReading reply={reply} reusable={data.kind === 'question'} />
          </article>)}
        </details>}
      </section>
    </>}
  </section>;
}
