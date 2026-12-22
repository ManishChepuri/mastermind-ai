'use client';

import { ChevronDown, FileUp } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { describeLiveError, type LiveClient } from '@/lib/live-client';

export default function LiveSourceUpload({ client, projectId, token }: { client: LiveClient; projectId: string; token: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [added, setAdded] = useState('');
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  async function upload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const title = String(fields.get('title') ?? '').trim();
    const file = fields.get('file');
    setError('');
    if (!(file instanceof File) || !file.name.toLowerCase().endsWith('.txt') || !file.size || file.size > 32_000) {
      setError('Choose a nonempty .txt file with no more than 8,000 characters.');
      return;
    }
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    try {
      let content;
      try {
        content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer()).trim();
      } catch {
        if (!controller.signal.aborted) setError('Save the text file as UTF-8 and try again.');
        return;
      }
      if (controller.signal.aborted) return;
      if (!title || !content || content.includes('\0') || Array.from(content).length > 8000) {
        setError('Enter a title and choose a readable .txt file with up to 8,000 characters.');
        return;
      }
      const source = await client.ingest(projectId, title, content, token, controller.signal);
      if (!controller.signal.aborted) {
        form.reset();
        setAdded(source.title);
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(describeLiveError(failure));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <details className="panel live-upload">
    <summary><FileUp size={17} aria-hidden="true" />Add a text source<ChevronDown className="live-upload-chevron" size={16} aria-hidden="true" /></summary>
    <p className="quiet-note">The project can hold one source. Project members can read it, but only the project creator can add it.</p>
    {added ? <p role="status" className="live-upload-success">Added {added} to this project.</p> :
      <form className="live-form" onSubmit={upload}>
        <label htmlFor="source-title">Source title</label>
        <input id="source-title" name="title" maxLength={160} required disabled={busy} />
        <label htmlFor="source-file">UTF-8 text file</label>
        <input id="source-file" name="file" type="file" accept=".txt,text/plain" aria-describedby="source-size" required disabled={busy} />
        <small id="source-size">Up to 8,000 characters.</small>
        {error && <p className="live-error" role="alert">{error}</p>}
        <button type="submit" className="button secondary" disabled={busy}>{busy ? 'Adding source…' : 'Add source'}</button>
      </form>}
  </details>;
}
