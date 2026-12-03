import {useState} from 'react';
import {api} from '../api';
import {AnswerInput} from './card';
import type {Card, Value} from './state';

export function PreparationQuestions({card, refresh}: {card:Card; refresh:()=>Promise<void>}) {
  const [edits, setEdits] = useState<Record<string,Value>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const change = (id:string, value:Value) => setEdits(previous => ({...previous, [id]:value}));
  async function decide(action:'save'|'reject') {
    setBusy(true);
    try {
      await api('/apply-deck/' + card.finder_id + '/decision', {method:'POST',
        body:JSON.stringify({action, version:card.version, edits:action === 'save' ? edits : {}, remember:false})});
      await refresh();
    } catch { setError('Could not save this decision. Reload the application and try again.'); }
    finally { setBusy(false); }
  }
  return <details><summary>{card.job.company} · {card.job.title} · Finish Workday preparation</summary>
    <form onSubmit={event => {
      event.preventDefault();
      void decide('save');
    }}><fieldset disabled={busy}>
      {card.form?.fields.filter(f => f.required || card.answers?.[f.id]?.needs_review).map(f =>
        <div key={f.id}><label htmlFor={'question-' + f.id}>{f.label}</label>
          <AnswerInput field={f} value={Object.hasOwn(edits,f.id) ? edits[f.id] : card.answers?.[f.id]?.value ?? null}
            change={v => change(f.id,v)} upload={async file => {
              setBusy(true);
              try {
                const data = new FormData(); data.append('file',file);
                const result = await api<{token:string}>(`/apply-deck/${card.finder_id}/attachment?field=${encodeURIComponent(f.id)}`,
                  {method:'POST',body:data});
                change(f.id,result.token);
              } catch {setError('Could not upload this PDF.');}
              finally {setBusy(false);}
            }}/>
        </div>)}
      <button>Save and continue preparation</button>
      <button type="button" onClick={() => void decide('reject')}>Skip this application</button>
    </fieldset>{error && <p role="alert">{error}</p>}</form>
  </details>;
}
