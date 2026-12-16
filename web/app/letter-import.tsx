'use client';

import { useRef, useState } from 'react';
import { Upload } from 'lucide-react';
import { api } from './api';
import './letter-import.css';

type Proposal = { source: string; template: string; cost_usd: number; warning?: string };
const tokens = ['company', 'role', 'why_team', 'name'];

export function LetterImport({ onSaved }: { onSaved: (template: string) => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const [file, selectFile] = useState<File>();
  const [text, edit] = useState('');
  const [proposal, setProposal] = useState<Proposal>();
  const [editing, setEditing] = useState(false);
  const [busy, working] = useState('');
  const [error, fail] = useState('');
  const ready = !busy && (!!text.trim() || (!proposal && !!file));

  async function read(detect: boolean) {
    working(detect ? 'Finding swaps…' : 'Reading letter…');
    fail('');
    try {
      const body = new FormData();
      body.append('file', file ?? new File([text], 'letter.txt', { type: 'text/plain' }));
      const result = await api<Proposal>('/apply-deck/cover-letters/import?detect=' + detect, { method: 'POST', body });
      setProposal(result);
      setEditing(!detect || !!result.warning);
      edit(result.template);
      dialog.current?.scrollTo(0, 0);
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : 'Could not read this letter.');
    } finally {
      working('');
    }
  }

  function insert(token: string) {
    const input = editor.current!;
    input.setRangeText('{' + token + '}', input.selectionStart, input.selectionEnd, 'end');
    edit(input.value);
    input.focus();
  }

  async function confirm() {
    working('Saving…');
    fail('');
    try {
      const { value } = await api<{ value: string }>('/apply-deck/intake', {
        method: 'POST', body: JSON.stringify({ id: 'template', value: text }),
      });
      dialog.current?.close();
      onSaved(value);
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : 'Could not save this template.');
    } finally {
      working('');
    }
  }

  return <>
    <button type="button" className="import-letter pill" onClick={() => dialog.current?.showModal()}>
      <Upload size={16} /> Import my letter
    </button>
    <dialog ref={dialog} className="letter-import" aria-label="Import my letter"
      onKeyDown={event => event.stopPropagation()} onCancel={event => { if (busy) event.preventDefault(); }}
      onClose={() => { setProposal(undefined); selectFile(undefined); edit(''); fail(''); }}>
      <h2>{proposal ? 'Check your swaps' : 'Bring your own letter'}</h2>
      {proposal ? <>
        <p role="status">{proposal.warning ?? 'Check for leftover names and job details. Only the marked parts change for each job.'}</p>
        <details>
          <summary>Compare original {proposal.cost_usd > 0 && ' · $' + proposal.cost_usd.toFixed(4)}</summary>
          <p>{proposal.source}</p>
        </details>
        {editing ? <>
          <textarea ref={editor} aria-label="Proposed template" rows={7} value={text} maxLength={12000}
            disabled={!!busy} onChange={event => edit(event.target.value)} />
          <p>Select text and tap a token to replace it. <b>{'{why_team}'}</b> replaces a full sentence.</p>
          <div className="letter-options">
            {tokens.map(token => <button key={token} type="button" disabled={!!busy} onClick={() => insert(token)}>
              {'{' + token + '}'}
            </button>)}
          </div>
        </> : <div className="letter-proof">
          {text.split(/(\{(?:company|role|name|why_team)\})/).map((piece, i) =>
            i % 2 ? <mark key={i}>{piece}</mark> : piece)}
        </div>}
      </> : <>
        <p>Paste your letter or upload a PDF, DOCX, TXT or Markdown file up to 5 MB.</p>
        {file ? <p>{file.name} <button type="button" disabled={!!busy} onClick={() => selectFile(undefined)}>Remove</button></p>
          : <>
            <textarea aria-label="Your letter" placeholder="Dear hiring team…" rows={7} value={text} maxLength={12000}
              disabled={!!busy} onChange={event => edit(event.target.value)} />
            <input aria-label="Letter file" type="file" disabled={!!busy} accept=".pdf,.docx,.txt,.md,.markdown"
              onChange={event => selectFile(event.target.files?.[0])} />
          </>}
        <p>Choose Find swaps to send your letter to your AI once. Future swaps run locally.</p>
      </>}
      {error && <p role="alert">{error}</p>}
      <div className="letter-options">
        <button type="button" disabled={!!busy} onClick={() => dialog.current?.close()}>Cancel</button>
        {proposal ? <button type="button" disabled={!!busy} onClick={() => setEditing(!editing)}>
          {editing ? 'Preview swaps' : 'Edit swaps'}
        </button> : <button type="button" disabled={!ready} onClick={() => read(false)}>Mark manually</button>}
        <button type="button" className="primary-button" disabled={!ready}
          onClick={() => proposal ? confirm() : read(true)}>
          {busy || (proposal ? 'Confirm template' : 'Find swaps')}
        </button>
      </div>
    </dialog>
  </>;
}
