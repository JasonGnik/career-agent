import { useRef, useState } from 'react';
import { api } from '../api';
import type { FinderProfile } from '../types';

export const liveOff = 'Live runs are off. Set CAREER_ALLOW_LIVE=1 in backend/.env and restart.';

function ProfileFacts({ facts }: { facts: FinderProfile['facts'] }) {
  const groups = Map.groupBy(facts, fact => {
    const [category, entry] = fact.key.split('.');
    return category === 'experience' || category === 'education' ? category + '.' + entry : category;
  });
  return <details><summary>Facts used by the fit judge ({facts.length})</summary>
    {Array.from(groups, ([group, rows]) => {
      const value = (field: string) => rows.find(row => row.key === group + '.' + field)?.value;
      const heading = group.startsWith('experience.') ? [value('title'), value('company')].filter(Boolean).join(' · ') :
        group.startsWith('education.') ? value('school') : group;
      return <section key={group}><h3>{String(heading || group.split('.')[0])}</h3><ul>{rows.map(fact => {
        const [,attribute,field] = fact.key.split('.');
        const label = field || (group === 'profile' ? attribute : '');
        return <li key={fact.id}>{label && <strong>{label} · </strong>}
          {typeof fact.value === 'string' ? fact.value : JSON.stringify(fact.value)}
          {fact.quote && fact.quote !== fact.value && <small>Source: {fact.quote}</small>}</li>;
      })}</ul></section>;
    })}</details>;
}

export function ProfileSection({ profile, live, busy, onImport, onBusy }: {
  profile: FinderProfile; live: boolean; busy: boolean; onImport: () => Promise<void>; onBusy: (busy: boolean) => void;
}) {
  const [mode, setMode] = useState<'file' | 'paste'>('file');
  const [file, setFile] = useState<File | null>(null);
  const [text, setText] = useState('');
  const [message, setMessage] = useState('');
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  async function upload() {
    const document = mode === 'file' ? file : new File([text], 'pasted-resume.txt', { type: 'text/plain' });
    if (!document || !live || busy) return;
    const data = new FormData();
    data.set('file', document);
    setUploading(true); onBusy(true); setMessage('');
    try {
      await api('/profile/import/resume', { method: 'POST', body: data });
      setText(''); setFile(null);
      if (fileInput.current) fileInput.current.value = '';
      await onImport();
      setMessage('Resume imported.');
    } catch (err) { setMessage(err instanceof Error ? err.message : 'Could not load the profile.'); }
    finally { setUploading(false); onBusy(false); }
  }
  return <section className="finder-profile" aria-labelledby="finder-profile-heading">
    <h2 id="finder-profile-heading" className="rv-kicker">Your profile</h2>
    {profile.resume_name && <strong>{profile.resume_name}</strong>}
    {profile.imported_at && <p className="finder-muted">Imported {new Date(profile.imported_at).toLocaleString()}</p>}
    {profile.updated_at && (!profile.imported_at || profile.updated_at > profile.imported_at) &&
      <p className="finder-muted">Updated {new Date(profile.updated_at).toLocaleString()}</p>}
    {Object.keys(profile.counts).length > 0 && <p className="finder-muted">{Object.entries(profile.counts).map(([k,n]) => n + ' ' + k).join(' · ')}</p>}
    {profile.facts.length > 0 && <ProfileFacts facts={profile.facts} />}
    <fieldset disabled={!live || busy} className="finder-upload"><legend>{profile.resume_name ? 'Replace resume' : 'Add resume'}</legend>
      <label><input type="radio" name="resume-input" checked={mode === 'file'} onChange={() => setMode('file')} /> Upload file</label>
      <label><input type="radio" name="resume-input" checked={mode === 'paste'} onChange={() => { setMode('paste'); setFile(null); }} /> Paste text</label>
      {mode === 'file' ? <input ref={fileInput} aria-label="Resume file" type="file" accept=".pdf,.docx,.txt,.md,.markdown"
        onChange={e => setFile(e.target.files?.[0] || null)} /> :
        <textarea aria-label="Resume text" rows={4} value={text} onChange={e => setText(e.target.value)} />}
      <p className="finder-muted">Import uses the profile model and your spending caps. Files can be PDF, DOCX, TXT or Markdown (5 MB).</p>
      <button type="button" className="rv-skip" disabled={mode === 'file' ? !file : !text.trim()} onClick={upload}>
        {uploading ? 'Importing…' : 'Import resume'}</button>
    </fieldset>
    {!live && <p role="alert" className="rv-message">{liveOff}</p>}
    {message && <p role="status">{message}</p>}
  </section>;
}
