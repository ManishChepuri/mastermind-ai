'use client';

import { ChevronDown, FileUp } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { describeLiveError, type LiveClient } from '@/lib/live-client';

export default function LiveSourceUpload({ client, projectId, token, onAdded }: { client: LiveClient; projectId: string; token: string; onAdded?: () => void }) {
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
    const extension = file instanceof File ? file.name.split('.').pop()?.toLowerCase() : '';
    if (!(file instanceof File) || !['txt', 'md', 'pdf'].includes(extension ?? '') || !file.size ||
      file.size > (extension === 'pdf' ? 262_144 : 32_000)) {
      setError('Choose a nonempty .txt, .md, or text-based PDF file within the size limits.');
      return;
    }
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    try {
      const bytes = new Uint8Array(await file.arrayBuffer());
      if (controller.signal.aborted) return;
      const isPolicy = fields.get('authority') === 'policy';
      let source;
      if (extension === 'pdf') {
        source = await client.ingestPdf(projectId, title, bytes, isPolicy, token, controller.signal);
      } else {
        let content;
        try {
          content = new TextDecoder('utf-8', { fatal: true }).decode(bytes).trim();
        } catch {
          setError('Save the text file as UTF-8 and try again.');
          return;
        }
        if (!title || !content || content.includes('\0') || Array.from(content).length > 8000) {
          setError('Enter a title and choose a readable file with up to 8,000 characters.');
          return;
        }
        source = await client.ingest(projectId, title, content, extension === 'md' ? 'markdown' : 'text',
          isPolicy, token, controller.signal);
      }
      if (!controller.signal.aborted) {
        form.reset();
        setAdded(source.title);
        onAdded?.();
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(describeLiveError(failure));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <details className="panel live-upload">
    <summary><FileUp size={17} aria-hidden="true" />Add a source<ChevronDown className="live-upload-chevron" size={16} aria-hidden="true" /></summary>
    <p className="quiet-note">Anyone with access to this project can read this source. Add only material that can be shared with them.</p>
    {added && <p role="status" className="live-upload-success">Added {added} to this project.</p>}
    <form className="live-form" onSubmit={upload}>
        <label htmlFor="source-title">Source title</label>
        <input id="source-title" name="title" maxLength={160} required disabled={busy} />
        <label htmlFor="source-file">Source file</label>
        <input id="source-file" name="file" type="file" accept=".txt,.md,.pdf,text/plain,text/markdown,application/pdf"
          aria-describedby="source-size" required disabled={busy} />
        <small id="source-size">UTF-8 text, Markdown, or text-based PDF. Up to 8,000 characters. PDFs must be under 256 KiB and at most 12 pages.</small>
        <label htmlFor="source-authority">Source type</label>
        <select id="source-authority" name="authority" disabled={busy}>
          <option value="reference">Reference document</option><option value="policy">Governing policy</option>
        </select>
        {error && <p className="live-error" role="alert">{error}</p>}
        <button type="submit" className="button secondary" disabled={busy}>{busy ? 'Adding source…' : 'Add source'}</button>
    </form>
  </details>;
}
