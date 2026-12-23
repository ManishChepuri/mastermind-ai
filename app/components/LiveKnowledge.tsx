'use client';

import { BadgeCheck, ChevronRight, FileText, ShieldCheck } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { describeLiveError, type LiveClient, type LiveKnowledgeSource, type LiveProject } from '@/lib/live-client';
import LiveSourceUpload from './LiveSourceUpload';

export const sourceKinds = { approved_answer: 'Approved answer', policy: 'Governing policy', document: 'Reference document' };
export const indexLabels = { ready: 'Ready for search', pending: 'Waiting to index', failed: 'Indexing failed', unavailable: 'No longer reusable' };

export default function LiveKnowledge({ client, token, project, revision, onRefresh }: {
  client: LiveClient; token: string; project: LiveProject; revision: number; onRefresh: () => void;
}) {
  const [sources, setSources] = useState<LiveKnowledgeSource[] | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState<{ source: LiveKnowledgeSource; content?: string } | null>(null);
  const selection = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);

  useEffect(() => () => selection.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    void client.knowledge(project.id, token, controller.signal).then(rows => {
      if (controller.signal.aborted) return;
      setSources(rows);
      setError('');
    }).catch((failure: unknown) => {
      if (controller.signal.aborted) return;
      selection.current?.abort();
      setSources([]);
      setOpen(null);
      setError(describeLiveError(failure));
    });
    return () => controller.abort();
  }, [client, project.id, token, revision]);

  const visible = open && sources?.some(row => row.id === open.source.id && row.revision === open.source.revision) ? open : null;

  async function read(source: LiveKnowledgeSource) {
    selection.current?.abort();
    const controller = new AbortController();
    selection.current = controller;
    setError('');
    setOpen({ source });
    try {
      const document = await client.source(source.id, token, controller.signal);
      if (!controller.signal.aborted) setOpen({ source, content: document.content });
    } catch (failure) {
      if (!controller.signal.aborted) {
        setOpen(null);
        setError(describeLiveError(failure));
      }
    }
  }

  return <>
    <div className="page-heading live-heading"><div><h1>Knowledge</h1><p>Sources you can read in {project.name}.</p></div></div>
    {error && <p role="alert" className="live-error">{error} <button type="button" className="text-button" onClick={onRefresh}>Refresh sources</button></p>}
    {sources === null ? <p role="status">Loading sources…</p> : !sources.length && !error ?
      <p className="quiet-note">Project documents and current approved answers will appear here.</p> : !!sources.length &&
      <ul className="live-request-list" aria-label="Project knowledge">
        {sources.map(source => {
          const Icon = source.kind === 'approved_answer' ? BadgeCheck : source.kind === 'policy' ? ShieldCheck : FileText;
          return <li key={source.id}><button type="button" className="live-request-row live-knowledge-row"
            aria-expanded={visible?.source.id === source.id} onClick={event => { trigger.current = event.currentTarget; void read(source); }}>
            <span className="live-request-row-copy"><strong><Icon size={16} aria-hidden="true" />{source.title}</strong>
              <span className="live-request-meta">{sourceKinds[source.kind]} · {source.owner}
                {source.version === null ? '' : ` · Version ${source.version}`} ·{' '}
                <time dateTime={source.published_at}>{new Date(source.published_at).toLocaleDateString(undefined, { dateStyle: 'medium' })}</time>
              </span></span>
            {source.index_status && <span className={`tag ${source.index_status === 'ready' ? 'success' :
              source.index_status === 'failed' ? 'warm' : 'neutral'}`}>{indexLabels[source.index_status]}</span>}
            <ChevronRight className="live-request-chevron" size={16} aria-hidden="true" />
          </button></li>;
        })}
      </ul>}
    {visible && (visible.content === undefined ? <p role="status">Checking access to the source…</p> :
      <section className="panel live-source" aria-labelledby="knowledge-source-title">
        <div className="panel-heading"><h3 id="knowledge-source-title">{visible.source.title}</h3>
          <button type="button" className="text-button" onClick={() => { setOpen(null); trigger.current?.focus(); }}>Close source</button></div>
        <blockquote>{visible.content.replaceAll('\f', '\n\n')}</blockquote>
      </section>)}
    {project.can_ingest && <LiveSourceUpload client={client} token={token} projectId={project.id} onAdded={onRefresh} />}
  </>;
}
