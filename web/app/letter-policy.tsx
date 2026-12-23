'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { accountUrl, api } from './api';
import './letter-policy.css';

const endpoint = '/apply-deck/letter-policy';
const options = {
  none: 'No cover letter',
  blank: 'Attach a blank page',
  pdf: 'Use my PDF as-is',
  text: 'Use my text',
  legacy: 'Use profile template settings',
};
type Policy = { mode: keyof typeof options; optional: boolean; text: string; has_pdf: boolean };

export function LetterPolicy({ children, onDirty }: { children?: ReactNode; onDirty?: (dirty: boolean) => void }) {
  const [saved, setSaved] = useState<Policy>();
  const [draft, setDraft] = useState<Policy>();
  const uploadInput = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const dirty = draft !== undefined;

  useEffect(() => {
    const controller = new AbortController();
    api<Policy>(endpoint, { signal: controller.signal }).then(setSaved).catch(reason => {
      if (!controller.signal.aborted) setError(reason.message);
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    onDirty?.(dirty);
    return () => onDirty?.(false);
  }, [dirty, onDirty]);

  const current = draft ?? saved;
  if (!current) return error ? <p role="alert">Could not load cover letter settings. Reload to try again.</p>
    : <p role="status">Loading cover letter settings…</p>;
  const { mode, optional, text, has_pdf } = current;
  const ready = (mode !== 'pdf' || file || has_pdf) && (mode !== 'text' || text.trim());

  function change(next?: Policy, upload?: File) {
    setDraft(next);
    setFile(upload);
    if (!upload && uploadInput.current) uploadInput.current.value = '';
    setError('');
    setDone(false);
  }

  async function save() {
    setBusy(true);
    setError('');
    try {
      if (mode === 'pdf' && file) {
        if (!/\.pdf$/i.test(file.name) || !file.size || file.size > 5_000_000) {
          throw new Error('Choose a PDF up to 5 MB.');
        }
        const body = new FormData();
        body.append('file', file);
        await api('/documents?kind=cover_letter&optional=' + optional, { method: 'POST', body });
        setSaved(await api<Policy>(endpoint));
      } else {
        setSaved(await api<Policy>(endpoint, { method: 'PUT', body: JSON.stringify({ mode, optional, text }) }));
      }
      change();
      setDone(true);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Could not save cover letter settings.');
    } finally {
      setBusy(false);
    }
  }

  return <>
    <div className="letter-policy">
      <select aria-label="Cover letter choice" disabled={busy} value={mode} onChange={event =>
        change({ ...current, mode: event.target.value as Policy['mode'], optional: false })}>
        {Object.entries(options).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
      {mode === 'legacy' && <p>To skip the template, choose a blank page, your own PDF or text, or no letter.</p>}
      {mode === 'none' && <p>Leave cover letters empty. You’ll need to handle required fields yourself.</p>}
      {mode === 'blank' && <p>Use the same blank, one-page PDF whenever a cover letter upload is required. No AI.</p>}
      {mode === 'pdf' && <>
        <p>Attach this file unchanged when required. No AI or text extraction.</p>
        <label>{has_pdf ? 'Replace saved PDF' : 'Choose PDF'} · Up to 5 MB
          <input ref={uploadInput} type="file" accept=".pdf,application/pdf" disabled={busy}
            onChange={event => change(current, event.target.files?.[0])} />
        </label>
      </>}
      {mode === 'text' && <>
        <p>Use your words when required. Only {'{company}'} and {'{role}'} change. No AI.</p>
        <textarea aria-label="Cover letter text" rows={6} value={text} maxLength={12000} disabled={busy}
          onChange={event => change({ ...current, text: event.target.value })} />
      </>}
      {mode !== 'none' && mode !== 'legacy' && <label className="letter-optional">
        <input type="checkbox" disabled={busy} checked={optional}
          onChange={event => change({ ...current, optional: event.target.checked }, file)} />
        Also include it when optional
      </label>}
      {dirty && <div className="letter-actions">
        <button type="button" className="primary-button" disabled={busy || !ready} onClick={save}>
          {busy ? 'Saving…' : 'Save choice'}
        </button>
        <button type="button" disabled={busy} onClick={() => change()}>Cancel</button>
      </div>}
      {error && <p role="alert">{error}</p>}
      {done && <p role="status">Cover letter choice saved.</p>}
      {!dirty && (mode === 'blank' || mode === 'pdf') &&
        <a href={accountUrl(endpoint + '/pdf')} download="cover-letter.pdf">Download PDF</a>}
    </div>
    {!dirty && mode === 'legacy' && children}
  </>;
}
