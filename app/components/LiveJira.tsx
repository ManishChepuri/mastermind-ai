'use client';

import { ArrowUpRight, ChevronRight, RefreshCw } from 'lucide-react';
import { useEffect, useState } from 'react';
import { describeLiveError, jiraIssueUrl, type LiveClient, type LiveProjectActivity, type LiveRequestSummary } from '@/lib/live-client';

const jiraStatus = {
  not_connected: 'Not mapped', queued: 'Queued', reconciling: 'Checking for an existing issue',
  delivered: 'Delivered', failed: 'Delivery failed', needs_attention: 'Needs attention',
};

const problems = {
  destination_changed: 'The saved destination is no longer eligible. Ask a workspace operator to check the mapping.',
  mapping_unverified: 'The worker could not verify the mapped Jira project or issue type.',
  provider_rejected: 'Jira rejected the operation. Ask a workspace operator to check the sandbox configuration.',
  rate_limited: 'Jira deferred the operation because of its request limit.',
  provider_unavailable: 'The worker could not reach Jira or verify its response.',
  create_uncertain: 'Jira may already have created the issue. The worker will look it up before linking it.',
  issue_not_found: 'The worker could not confirm the issue in the mapped project.',
  multiple_matches: 'More than one issue matched this receipt. Ask a workspace operator to resolve the conflict.',
};

const issueStatus = { open: 'Open', in_progress: 'In progress', done: 'Done', unknown: 'Not yet confirmed' };
const modeName = { synthetic: 'Simulated Jira', sandbox: 'Jira sandbox' };
const connectionLabel = { unverified: 'Mapped · not verified', verified: 'Verified', degraded: 'Degraded' };

function Time({ value }: { value: string }) {
  return <time dateTime={value}>{new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })}</time>;
}

export function JiraSummary({ request }: { request: LiveRequestSummary }) {
  if (!request.jira_mode) return null;
  return <span className="live-request-meta">{modeName[request.jira_mode]} · {jiraStatus[request.jira_status]}</span>;
}

export function JiraDelivery({ request, busy, onRetry }: { request: LiveRequestSummary; busy: boolean; onRetry: () => void }) {
  const issueUrl = jiraIssueUrl(request);
  const closedWithoutReply = request.jira_issue_status === 'done' && request.status !== 'answered';
  return <section className="live-jira-delivery" aria-labelledby="live-jira-title">
    <div className="live-history-heading"><h3 id="live-jira-title">{request.jira_mode ? modeName[request.jira_mode] : 'Jira'}</h3>
      <span className={`tag ${request.jira_problem || closedWithoutReply ? 'warm' : request.jira_status === 'delivered' ? 'success' : 'neutral'}`}>
        {jiraStatus[request.jira_status]}
      </span></div>
    {request.jira_status === 'not_connected' && <p className="quiet-note">This internal request has no Jira destination.</p>}
    {request.jira_status === 'queued' && !request.jira_problem && <p className="quiet-note">Your team can review this request while Jira delivery is pending.</p>}
    {request.jira_mode === 'synthetic' && <p className="quiet-note">No external issue was created.</p>}
    {request.jira_problem && <p className="quiet-note">{request.jira_mode === 'synthetic' && request.jira_problem === 'create_uncertain'
      ? 'The simulated provider may have accepted this receipt. The worker will check for a match before linking it.'
      : problems[request.jira_problem]}</p>}
    {request.jira_status === 'needs_attention' && !request.jira_key && <p className="quiet-note">Retry only checks for an existing issue; it does not create another one.</p>}
    {request.jira_key && <p className="live-jira-meta">
      {issueUrl ? <a href={issueUrl} target="_blank" rel="noopener noreferrer" className="live-jira-link">
        Open {request.jira_key} in Jira <ArrowUpRight size={15} aria-hidden="true" />
      </a> : <strong>{request.jira_key}</strong>}
      {request.jira_issue_status && <span>Issue status: {issueStatus[request.jira_issue_status]}</span>}
    </p>}
    {request.jira_checked_at && <p className="quiet-note">Last Jira confirmation: <Time value={request.jira_checked_at} /></p>}
    {closedWithoutReply && <p className="live-jira-warning">
      {request.jira_mode === 'synthetic' ? 'The simulated Jira issue is closed' : 'Jira closed the issue'}, but the team still owes a reply in MasterMind.
    </p>}
    {request.can_retry_jira && <div className="live-request-actions">
      <button type="button" className="button secondary" disabled={busy} onClick={onRetry}>
        <RefreshCw size={15} aria-hidden="true" />{busy ? 'Saving…' : request.jira_status === 'needs_attention' ? 'Recheck Jira' : 'Retry Jira delivery'}
      </button>
    </div>}
  </section>;
}

const events: Record<LiveProjectActivity['activity'][number]['kind'], string> = {
  infrastructure_submitted: 'Infrastructure request sent', question_handed_off: 'Question sent to a team', review_started: 'Team started review',
  reply_sent: 'Team replied', reply_revised: 'Team revised its reply', reply_approved: 'Reply approved for reuse', approval_withdrawn: 'Reuse approval withdrawn',
  jira_queued: 'Delivery queued', jira_delivered: 'Issue linked', jira_status_updated: 'Issue status updated', jira_failed: 'Delivery failed',
  jira_reconciling: 'Checking for an existing issue', jira_needs_attention: 'Delivery needs attention',
  jira_retry_requested: 'Delivery follow-up requested',
};

export function LiveProjectActivityView({ client, token, projectId, name, revision, onRefresh, onOpen }: {
  client: LiveClient; token: string; projectId: string; name: string; revision: number;
  onRefresh: () => void; onOpen: (id: string) => void;
}) {
  const [result, setResult] = useState<{ data?: LiveProjectActivity; error?: string } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void client.projectActivity(projectId, token, controller.signal).then(data => {
      if (!controller.signal.aborted) setResult({ data });
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setResult({ error: describeLiveError(failure) });
    });
    return () => controller.abort();
  }, [client, token, projectId, revision]);

  return <section aria-labelledby="live-activity-title">
    <div className="page-heading live-request-heading">
      <div><h1 id="live-activity-title">Activity</h1><p>{name}</p></div>
      <button type="button" className="button secondary" onClick={onRefresh}><RefreshCw size={15} aria-hidden="true" />Refresh activity</button>
    </div>
    {!result ? <p className="quiet-note" role="status">Loading activity and connections…</p> : result.error ? <p className="live-error" role="alert">{result.error}</p> : result.data && <>
      <section aria-labelledby="live-connections-title">
        <div className="live-history-heading"><h2 id="live-connections-title">Jira connections</h2></div>
        {result.data.connections.length ? <ul className="live-request-list live-connections">
          {result.data.connections.map(connection => <li key={connection.id}>
            <div><strong>{connection.team}</strong><span className="live-request-meta">
              {connection.kind === 'infrastructure' ? 'Infrastructure requests' : 'Information handoffs'} · {modeName[connection.mode]}
            </span>{connection.checked_at && <span className="live-request-meta">Last confirmation: <Time value={connection.checked_at} /></span>}</div>
            <span className={`tag ${connection.status === 'verified' ? 'success' : connection.status === 'degraded' ? 'warm' : 'neutral'}`}>
              {connection.status === 'verified' && connection.mode === 'synthetic' ? 'Verified in simulation' : connectionLabel[connection.status]}
            </span>
          </li>)}
        </ul> : <p className="quiet-note">No Jira mappings are available to your team in this project.</p>}
      </section>
      <section className="live-result" aria-labelledby="live-recent-activity-title">
        <div className="live-history-heading"><h2 id="live-recent-activity-title">Recent request activity</h2><span>Requests you can access</span></div>
        {result.data.activity.length ? <ol className="live-request-list">
          {result.data.activity.map(event => <li key={event.id}>
            <button className="live-request-row live-activity-row" type="button" onClick={() => onOpen(event.request_id)}>
              <span className="live-request-row-copy"><strong>{event.jira_mode && `${modeName[event.jira_mode]} · `}{events[event.kind]}</strong>
                <span className="live-request-meta"><Time value={event.occurred_at} /> · Receipt {event.request_id.slice(0, 8)}</span>
              </span><ChevronRight size={17} className="live-request-chevron" aria-hidden="true" />
            </button>
          </li>)}
        </ol> : <p className="quiet-note">New team handoffs and Platform requests will appear here.</p>}
      </section>
    </>}
  </section>;
}
