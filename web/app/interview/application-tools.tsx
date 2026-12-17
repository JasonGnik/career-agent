import { Button } from '@ui-sdk/react/button';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';
import { Check } from 'lucide-react';
import { api } from '../api';
import { MissingFact, type Fact } from './missing-fact';
import { RepeatedConfirmations } from './repeated-confirmations';
import { RankedFact, impact, type Question, type Impact, type Entry } from './ranked-fact';
import './interview.css';

const modes = [
  ['approve_every', 'Approve every job', 'Review each card and choose Yes or No.'],
  ['auto_ready', 'Auto-apply to ready cards', 'Dry run only, when there are no open questions.'],
  ['auto_threshold', 'Auto-apply with a minimum score', 'Dry run only. Lower scores and unscored jobs stay in review.'],
];

type Setup = {
  policy: { daily_apply_cap: number; autonomy_level: string };
  submit_enabled: boolean;
  timezone: string;
  threshold: number;
};
type Turn = { prompt: string; reply: string; confirmation: string; fields?: number };
type DeckQuestions = { facts: (Fact | Question)[]; company_drafts_pending?: boolean; repeated_confirmations?: Question[] };
const roundSize = 20;
const factsPath = '/apply-deck/missing-facts';

function Exchange({ prompt, reply, confirmation }: Turn) {
  return <div className="interview-turn">
    <p>{prompt}</p>
    <p className="interview-bubble">{reply}</p>
    <p className="interview-confirm"><Check size={15} aria-hidden /> {confirmation}</p>
  </div>;
}

export function ApplicationControls() {
  const [setup, setSetup] = useState<Setup>();
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    api<Setup>('/profile/onboarding').then(setSetup).catch(reason => setError(reason.message));
  }, []);
  return <main className="interview">
    <header><h1>Application controls</h1><Link href="/settings">Settings</Link></header>
    <div className="conversation interview-transcript">
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}
      {setup && <form onChange={() => setNotice('')} onSubmit={async event => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const body = JSON.stringify({
          daily_apply_cap: Number(form.get('limit')), autonomy_level: setup.submit_enabled ? 'approve_every' : form.get('mode'),
        });
        setBusy(true);
        setError('');
        try {
          await api('/profile/autonomy', { method: 'PUT', body });
          setNotice('Application controls saved.');
        } catch (reason) {
          setError(reason instanceof Error ? reason.message : 'Could not save your settings.');
        } finally {
          setBusy(false);
        }
      }}>
        <label>Daily apply cap <input type="number" name="limit" min="0" required disabled={busy}
          defaultValue={setup.policy.daily_apply_cap} /></label>
        <p>Includes manual submissions. Resets at midnight ({setup.timezone}). Set to zero to pause.</p>
        {!setup.submit_enabled && modes.map(([value, title, note]) => <label className="interview-mode" key={value}>
          <input type="radio" name="mode" value={value} defaultChecked={setup.policy.autonomy_level === value} disabled={busy} />
          <span>{title}{value === 'auto_threshold' && ' of ' + setup.threshold + '/100'}<small>{note}</small></span>
        </label>)}
        <p>{setup.submit_enabled ? 'Press Apply on each card to submit it.' : 'Draft only. Live submission is disabled.'}</p>
        <button disabled={busy} className="primary-button">Save controls</button>
      </form>}
    </div>
  </main>;
}

export function JobQuestions({ individual }: { individual: boolean }) {
  const [index, setIndex] = useState(0);
  const [allFacts, setFacts] = useState<DeckQuestions['facts']>();
  const [repeated, setRepeated] = useState<Question[]>([]);
  const [draftsPending, setDraftsPending] = useState(false);
  const [roundEnd, setRoundEnd] = useState(roundSize);
  const [deferred, setDeferred] = useState(false);
  const requestId = useRef(0);
  const [factsError, setFactsError] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError('');
    setNotice('');
    try { await action(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Could not save. Try again.'); }
    finally { setBusy(false); }
  }

  async function refreshFacts() {
    const id = ++requestId.current;
    setFacts(undefined);
    setFactsError('');
    try {
      const { facts: loaded, company_drafts_pending, repeated_confirmations } = await api<DeckQuestions>(factsPath);
      if (id !== requestId.current) return;
      setRepeated(repeated_confirmations ?? []);
      setDraftsPending(!!company_drafts_pending);
      setDeferred(false);
      setFacts(loaded);
      return loaded;
    } catch (reason) {
      if (id !== requestId.current) return;
      setFactsError(reason instanceof Error ? reason.message : 'Could not load missing facts.');
    }
  }

  useEffect(() => { void refreshFacts(); }, []);
  const individualFacts = allFacts?.filter(item => 'job_specific' in item && item.job_specific);
  const sharedFacts = allFacts?.filter(item => !('job_specific' in item && item.job_specific));
  const facts = individual ? individualFacts : sharedFacts;
  const fact = facts?.slice(0, roundEnd)[index];
  const questionsLeft = Math.min(roundEnd, facts?.length ?? 0) - index;
  const filled = turns.reduce((total, turn) => total + (turn.fields ?? 0), 0);
  function answerQuestion(question: Question, entries: Entry[]) {
    void run(async () => {
      const result = await api<Impact>(factsPath, { method: 'POST', body: JSON.stringify({ entries }) });
      setTurns(current => [...current, {
        prompt: question.label, reply: result.answer, fields: result.fields,
        confirmation: `Filled ${impact(result.fields, result.cards)}. Saved to your profile.`,
      }]);
      if (question.parts && entries.length < question.parts.length) setDeferred(true);
      setFacts(current => current?.filter(item => item !== question));
      setRoundEnd(end => end - 1);
    });
  }

  function companyDrafts() {
    void run(async () => {
      const { fields } = await api<{ fields: number }>('/apply-deck/company-drafts', { method: 'POST' });
      setDraftsPending(false);
      setNotice(fields ? `Drafted ${fields} company ${fields === 1 ? 'answer' : 'answers'}. Check them in application review.`
        : 'No new drafts. Check individual applications for company questions.');
    });
  }

  return <main className="interview">
    <header><h1>{individual ? 'Job-specific questions' : 'Shared answers'}</h1>
      <a href="/interview">Back to interview</a>
    </header>
    <section data-career-screen className="conversation" aria-label="Application questions" aria-busy={busy}>
      <div className="interview-transcript">
        {turns.length > 1 && <details>
          <summary>Earlier replies ({turns.length - 1})</summary>
          {turns.slice(0, -1).map((turn, i) => <Exchange key={i} {...turn} />)}
        </details>}
        {turns.length > 0 && <Exchange key={turns.at(-1)!.prompt} {...turns.at(-1)!} />}
        <div className="interview-speaker">Career Agent
          {facts && <span>
            {filled > 0 && `${filled} ${filled === 1 ? 'field' : 'fields'} filled · `}
            {Math.max(0, questionsLeft)} left{facts.length > roundEnd && ' this round'}
          </span>}
        </div>
        {error && <p role="alert">{error}</p>}
        {notice && <p role="status">{notice}</p>}
        {factsError ? <>
          <p role="alert">{factsError}</p><button onClick={refreshFacts}>Try again</button>
        </> : !facts ? 'Checking your deck…' : fact && 'token' in fact ?
          <RankedFact key={fact.token} question={fact} busy={busy} save={entries => answerQuestion(fact, entries)} />
          : fact ? <>
          <p>{fact.companies.join(' · ')} · Saved answers carry over to matching questions.</p>
          <MissingFact key={fact.finder_id + '/' + fact.field_id} fact={fact} disabled={busy} onBusy={setBusy}
            onSaved={async answer => {
              setTurns(current => [...current, { prompt: fact.label, reply: answer, confirmation: 'Saved to your profile and answers.' }]);
              await refreshFacts();
            }} />
        </> : <>
          {facts.length > roundEnd ? <>
            <h2>Round complete.</h2>
            <p>You can <Link href="/apply">review your applications</Link> or keep going.</p>
            <Button className="primary-button" disabled={busy}
              onClick={() => setRoundEnd(end => end + roundSize)}>Continue review</Button>
          </> : <>
            <h2>{index || deferred ? 'You can revisit skipped questions anytime.' :
              !individual && individualFacts?.length ? 'Your shared questions are complete.' : 'You’re all caught up.'}</h2>
            <p>{facts.length || deferred ? 'That’s the last question for now.' :
              individual ? 'No job-specific questions left.' :
                'No shared questions left. Check individual applications for uploads and acknowledgements.'} <Link href="/apply">Open review</Link></p>
          </>}
          {(index > 0 || deferred) && <Button className="interview-link" disabled={busy} onClick={() => {
            setIndex(0);
            setRoundEnd(roundSize);
            if (deferred) void run(async () => { await refreshFacts(); });
          }}>Review skipped questions</Button>}
        </>}
        {!individual && <RepeatedConfirmations disabled={busy} queue={repeated}
          onSaved={item => setRepeated(current => current.filter(q => q.token !== item.token))} />}
      </div>
      <footer>
        {fact && <button disabled={busy} onClick={() => setIndex(index + 1)}>Skip question</button>}
        {draftsPending && <button type="button" disabled={busy}
          onClick={companyDrafts}>Draft company answers for review</button>}
        {individual && <a href="#missing">
          Missing facts {sharedFacts && '· ' + (sharedFacts.length > roundSize ? 'Top ' + roundSize : sharedFacts.length)}</a>}
        {!individual && !!individualFacts?.length && <a href="#individual">
          Job-specific questions · {individualFacts.length}</a>}
      </footer>
    </section>
  </main>;
}
