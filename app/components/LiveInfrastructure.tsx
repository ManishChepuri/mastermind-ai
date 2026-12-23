'use client';

import { ArrowLeft, ArrowRight, CheckCircle2, Send } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  describeLiveError, infrastructureChoices, infrastructureLimits, LiveRequestError, parseInfrastructure,
  type LiveClient, type LiveInfrastructure as Fields, type LiveRoute, type LiveTeamRequest,
} from '@/lib/live-client';

const labels = {
  environment: 'Environment', os: 'Operating system', cpu: 'CPU cores', memory: 'Memory (GB)',
  storage: 'Storage (GB)', network: 'Network zone', classification: 'Data classification',
} as const;
const defaults = { purpose: '', environment: 'development', os: 'Ubuntu Linux', cpu: 2, memory: 8, storage: 50 } as const;

type Reviewed = { fields: Fields; routeId: string };

type Props = {
  client: LiveClient; token: string; projectId: string; name: string; revision: number;
  onRefresh: () => void; onOpen: (id: string) => void;
};

export function InfrastructureFacts({ fields }: { fields: Fields }) {
  return <dl className="live-intake-facts">
    {Object.entries(labels).map(([name, label]) => <div key={name}>
      <dt>{label}</dt><dd>{fields[name as keyof typeof labels]}</dd>
    </div>)}
  </dl>;
}

export default function LiveInfrastructure({ client, token, projectId, name, revision, onRefresh, onOpen }: Props) {
  const [options, setOptions] = useState<{ routes: LiveRoute[]; error?: string } | null>(null);
  const [draft, setDraft] = useState<Reviewed | null>(null);
  const [reviewing, setReviewing] = useState(false);
  const [receipt, setReceipt] = useState<LiveTeamRequest | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const pending = useRef<AbortController | null>(null);
  const key = useRef<string | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    void client.infrastructureOptions(projectId, token, controller.signal).then(routes => {
      if (!controller.signal.aborted) setOptions({ routes });
    }).catch((failure: unknown) => {
      if (!controller.signal.aborted) setOptions({ routes: [], error: describeLiveError(failure) });
    });
    return () => controller.abort();
  }, [client, projectId, token, revision]);

  const routes = options?.routes ?? [];
  const reviewedRoute = routes.find(route => route.id === draft?.routeId);
  const fields: Partial<Fields> = draft?.fields ?? defaults;

  function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const routeId = String(form.get('route') ?? routes[0]?.id ?? '');
    const result = parseInfrastructure({ purpose: form.get('purpose'), environment: form.get('environment'),
      os: form.get('os'), cpu: Number(form.get('cpu')), memory: Number(form.get('memory')),
      storage: Number(form.get('storage')), network: form.get('network'), classification: form.get('classification') });
    if (!result.success || !routes.some(route => route.id === routeId)) {
      setError('Enter a business purpose and check the required fields before reviewing.');
      return;
    }
    setDraft({ routeId, fields: result.data });
    setError('');
    setReviewing(true);
    requestAnimationFrame(() => heading.current?.focus());
  }

  async function submit() {
    if (!draft || !reviewedRoute || pending.current || receipt) return;
    key.current ??= crypto.randomUUID();
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError('');
    try {
      const saved = await client.submitInfrastructure(projectId, reviewedRoute.id, draft.fields, key.current, token, controller.signal);
      if (!controller.signal.aborted) {
        setReceipt(saved);
        requestAnimationFrame(() => heading.current?.focus());
        onRefresh();
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof LiveRequestError && failure.code === 'idempotency_conflict'
          ? 'This submission key already has a saved request. Open Project requests to find the receipt.' : describeLiveError(failure));
        if (failure instanceof LiveRequestError && [401, 403, 404].includes(failure.status)) onRefresh();
      }
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <section aria-labelledby="live-intake-title">
    <div className="page-heading live-request-heading">
      <div><h1 ref={heading} id="live-intake-title" tabIndex={-1}>{receipt ? 'Infrastructure request sent' : reviewing ? 'Review infrastructure request' : 'Infrastructure request'}</h1><p>{name}</p></div>
    </div>
    {receipt ? <article className="panel live-request-sheet live-intake-receipt">
      <div className="live-route"><CheckCircle2 size={20} aria-hidden="true" /><strong>Sent to {receipt.receiving_team}</strong></div>
      <h2>{receipt.question}</h2>
      <p>Platform will review your request. Nothing has been provisioned and no access was granted.</p>
      <dl className="live-request-facts"><div><dt>Receipt ID</dt><dd>{receipt.id}</dd></div></dl>
      <div className="live-request-actions"><button type="button" className="button primary" onClick={() => onOpen(receipt.id)}>
        Track request <ArrowRight size={15} aria-hidden="true" />
      </button></div>
    </article> : reviewing && draft ? <article className="panel live-request-sheet">
      <h2>{draft.fields.purpose}</h2>
      {reviewedRoute ? <p className="live-route"><strong>{reviewedRoute.sending_team}</strong><ArrowRight size={15} aria-label="to" />
        <strong>{reviewedRoute.receiving_team}</strong></p> : <p className="live-error" role="alert">This Platform route is no longer available. Go back to the details to check the destination.</p>}
      {reviewedRoute && <p className="quiet-note">Shared project context: <strong>{reviewedRoute.shared_context}</strong>.</p>}
      <InfrastructureFacts fields={draft.fields} />
      <p className="quiet-note">This sends a request for review. It does not provision resources or grant access.</p>
      {error && <p className="live-error" role="alert">{error}</p>}
      <div className="live-request-actions">
        <button type="button" className="button primary" disabled={!reviewedRoute || busy} onClick={() => void submit()}>
          <Send size={15} aria-hidden="true" />{busy ? 'Sending…' : 'Submit to Platform'}
        </button>
        <button type="button" className="button secondary" disabled={busy} onClick={() => {
          setReviewing(false); setError(''); requestAnimationFrame(() => heading.current?.focus());
        }}><ArrowLeft size={15} aria-hidden="true" />Edit details</button>
      </div>
    </article> : !options ? <p className="quiet-note" role="status">Checking available Platform routes…</p> : options.error ? <div>
      <p className="live-error" role="alert">{options.error}</p>
      <div className="live-request-actions"><button type="button" className="button secondary" onClick={onRefresh}>Refresh routes</button></div>
    </div> : !routes.length ? <p className="quiet-note">There’s no Platform intake route for your team in this project. Ask a workspace operator to check the mapping.</p> :
      <form className="live-form live-request-sheet live-intake-form" onSubmit={review}>
        <p className="quiet-note">Use the suggested development resources or adjust them to your workload. Don’t include credentials or private source text.</p>
        {routes.length > 1 ? <label>Platform route<select name="route" required defaultValue={draft?.routeId ?? ''}>
          <option value="">Select a route</option>{routes.map(route => <option key={route.id} value={route.id}>{route.sending_team} to {route.receiving_team}</option>)}
        </select></label> : <p className="live-route"><strong>{routes[0].sending_team}</strong><ArrowRight size={15} aria-label="to" />
          <strong>{routes[0].receiving_team}</strong></p>}
        <label>Business purpose<textarea name="purpose" rows={3} required maxLength={2000} defaultValue={fields.purpose} /></label>
        <div className="live-intake-fields">
          {(['environment', 'os'] as const).map(name => <label key={name}>{labels[name]}
            <select name={name} defaultValue={fields[name]} required>
              {infrastructureChoices[name].map(value => <option key={value}>{value}</option>)}
            </select>
          </label>)}
          {(['network', 'classification'] as const).map(name => <label key={name}>{labels[name]}
            <select name={name} defaultValue={fields[name] ?? ''} required><option value="">Select an option</option>
              {infrastructureChoices[name].map(value => <option key={value}>{value}</option>)}
            </select>
          </label>)}
          <div className="live-intake-capacity">
            {(['cpu', 'memory', 'storage'] as const).map(name => <label key={name}>{labels[name]}
              <input name={name} type="number" min={1} max={infrastructureLimits[name]} step={1} required defaultValue={fields[name]} />
            </label>)}
          </div>
        </div>
        {error && <p className="live-error" role="alert">{error}</p>}
        <button type="submit" className="button primary">Review request <ArrowRight size={15} aria-hidden="true" /></button>
      </form>}
  </section>;
}
