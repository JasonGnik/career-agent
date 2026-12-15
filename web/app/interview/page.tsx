'use client';

import { Button } from '@ui-sdk/react/button';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { ArrowRight, Check, FileUp, Linkedin } from 'lucide-react';
import { api } from '../api';
import { CommandBar } from '../shell';
import { Gmail } from '../settings/gmail';
import { ProviderForm, useSettings } from '../settings/provider';
import type { InterviewQuestion } from '../types';
import { MissingFact, type Fact } from './missing-fact';
import { RepeatedConfirmations } from './repeated-confirmations';
import { RankedFact, impact, type Question, type Impact, type Entry } from './ranked-fact';
import { displayAnswer, profileQueue } from './queue';
import { items, Reply, workplaces, type Field } from './reply';
import '../settings/settings.css';
import './interview.css';
import { IntakeChat } from './intake-chat';
import { useVoiceInterview } from './voice-interview';

const topics = {
  remaining: 'What’s left', documents: 'Your résumé', contact: 'Contact details', search: 'Job preferences', eligibility: 'Work eligibility',
  automation: 'Application controls', missing: 'Missing facts', individual: 'Job-specific questions', later: 'Optional stories', provider: 'Model and search',
};
type Topic = keyof typeof topics;
const sections: Partial<Record<Topic, string[]>> = {
  contact: ['legal_name', 'email', 'phone', 'city'],
  search: ['target_roles', 'locations', 'workplace_types', 'salary_floor'],
  eligibility: ['work_authorization', 'sponsorship', 'start_date'],
  automation: ['daily_apply_cap', 'autonomy_level'],
};
const modes = [
  ['approve_every', 'Approve every job', 'Review each card and choose Yes or No.'],
  ['auto_ready', 'Auto-apply to ready cards', 'Only when there are no open questions.'],
  ['auto_threshold', 'Auto-apply with a minimum score', 'Lower scores and unscored jobs stay in review.'],
];

type Setup = {
  questions: Field[];
  documents: string[];
  policy: { daily_apply_cap: number; autonomy_level: string };
  submit_enabled: boolean;
  timezone: string;
  threshold: number;
};
type Story = { id: string; label: string; answer: string };
type Optional = { pending: InterviewQuestion[]; saved: Story[] };
type Turn = { prompt: string; reply: string; confirmation: string; fields?: number };
type DeckQuestions = { facts: (Fact | Question)[]; company_drafts_pending?: boolean; repeated_confirmations?: Question[] };
const roundSize = 20;
const factsPath = '/apply-deck/missing-facts';

async function profile(inferWorkplace = true) {
  const data = await api<Setup>('/profile/onboarding');
  const locations = data.questions.find(q => q.id === 'locations');
  const workplace = data.questions.find(q => q.id === 'workplace_types');
  if (locations?.answer && locations.answer !== 'No preference' && workplace) {
    const places = items(locations.answer);
    const cities = places.filter(city => city.toLowerCase() !== 'remote');
    if (cities.length) locations.answer = cities.join('; ');
    if (!workplace.answer && inferWorkplace) {
      const remote = cities.length !== places.length;
      workplace.answer = workplaces.filter(mode => mode === 'Remote' ? remote : cities.length > 0).join('; ');
    }
  }
  return data;
}

async function saveField(field: Field, answer: string) {
  const edit = field.fact_id;
  await api(edit ? '/profile/facts/' + edit : '/profile/onboarding/answers', {
    method: edit ? 'PATCH' : 'POST',
    body: JSON.stringify(edit ? { answer } : { question_id: field.id, answer }),
  });
}

const label = (field: Field) => field.id === 'workplace_types' ? 'Which ways of working suit you?' : field.question;
const storyList = () => api<Optional>('/profile/onboarding/optional');

function Exchange({ prompt, reply, confirmation }: Turn) {
  return <div className="interview-turn">
    <p>{prompt}</p>
    <p className="interview-bubble">{reply}</p>
    <p className="interview-confirm"><Check size={15} aria-hidden /> {confirmation}</p>
  </div>;
}

export default function InterviewPage() {
  const [advanced, setAdvanced] = useState<boolean>();
  useEffect(() => {
    const readTopic = () => setAdvanced(Object.hasOwn(topics, location.hash.slice(1)));
    readTopic();
    window.addEventListener('hashchange', readTopic);
    return () => window.removeEventListener('hashchange', readTopic);
  }, []);
  if (advanced === undefined) return null;
  return advanced ? <InterviewTopics /> : <IntakeChat />;
}

function InterviewTopics() {
  const router = useRouter();
  const { settings, setSettings, error: settingsError } = useSettings();
  const [topic, setTopic] = useState<Topic>('documents');
  const [index, setIndex] = useState(0);
  const [setup, setSetup] = useState<Setup>();
  const [optional, setOptional] = useState<Optional>();
  const [editing, setEditing] = useState<Story>();
  const [revising, setRevising] = useState<Field>();
  const [allFacts, setFacts] = useState<DeckQuestions['facts']>();
  const [repeated, setRepeated] = useState<Question[]>([]);
  const [draftsPending, setDraftsPending] = useState(false);
  const [roundEnd, setRoundEnd] = useState(roundSize);
  const [deferred, setDeferred] = useState(false);
  const requestId = useRef(0);
  const [factsError, setFactsError] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [notes, setNotes] = useState<{ prompt: string; answer: string }[]>([]);
  const [cap, setCap] = useState<number>();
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

  function navigate(next: Topic, position = 0, keepHistory = false) {
    voice.end();
    setTopic(next);
    setRevising(undefined);
    setIndex(position);
    setRoundEnd(roundSize);
    setError('');
    setNotice('');
    setEditing(undefined);
    if (!keepHistory) {
      setTurns([]);
      setCap(undefined);
    }
    history.replaceState(null, '', '#' + next);
    if (next === 'later') void run(async () => setOptional(await storyList()));
  }

  async function start() {
    const data = await profile();
    const deck = refreshFacts();
    setSetup(data);
    const hash = location.hash.slice(1);
    if (Object.hasOwn(topics, hash)) navigate(hash as Topic);
    else if (data.documents.length || profileQueue(data.questions).saved.length || (await deck)?.length) navigate('remaining');
  }

  useEffect(() => {
    void run(start);
  }, []);

  const queue = profileQueue(setup?.questions ?? []);
  const remaining = topic === 'remaining';
  const ids = sections[topic];
  const field = remaining ? revising ?? queue.pending[index] : setup?.questions.find(q => q.id === ids?.[index]);
  const individual = topic === 'individual';
  const showingFacts = individual || topic === 'missing' || (remaining && !field);
  const individualFacts = allFacts?.filter(item => 'job_specific' in item && item.job_specific);
  const sharedFacts = allFacts?.filter(item => !('job_specific' in item && item.job_specific));
  const facts = individual ? individualFacts : sharedFacts;
  const factIndex = remaining && showingFacts ? index - queue.pending.length : index;
  const fact = facts?.slice(0, roundEnd)[factIndex];
  const questionsLeft = Math.min(roundEnd, facts?.length ?? 0) - factIndex;
  const filled = turns.reduce((total, turn) => total + (turn.fields ?? 0), 0);
  const profileLeft = queue.pending.length - index;
  const pending = optional?.pending[index];
  const story = editing ?? (pending && { id: pending.id, label: pending.prompt, answer: '' });

  const voice = useVoiceInterview(field, busy, answer => answerField(answer, true));

  function upload(kind: string, file: File) {
    void run(async () => {
      if (file.size > 5_000_000) throw new Error('Choose a file up to 5 MB.');
      const body = new FormData();
      body.append('file', file);
      await api('/profile/import/' + kind, { method: 'POST', body });
      setSetup(await profile());
      void refreshFacts();
      setNotice('Imported ' + file.name + '. I’ll use these details to skip questions you’ve answered.');
    });
  }

  function advance() {
    if (revising) {
      navigate('remaining', index);
    } else if (remaining || (ids && index + 1 < ids.length)) {
      setIndex(index + 1);
      setError('');
      setNotice('');
    } else if (topic === 'automation') router.push('/apply');
    else if (topic === 'contact') navigate('search', 0, true);
    else if (topic === 'search') navigate('eligibility', 0, true);
    else navigate('automation', 0, true);
  }

  function answerField(answer: string, spoken = false) {
    if (!field || !setup) return;
    void run(async () => {
      const policy = field.id === 'daily_apply_cap';
      if (policy) setCap(Number(answer));
      else if (spoken || field.answer !== answer) {
        const workplace = setup.questions.find(q => q.id === 'workplace_types');
        if (field.id === 'locations' && workplace?.answer && !workplace.fact_id) {
          await saveField(workplace, workplace.answer);
        }
        await saveField(field, answer);
        if (spoken) setNotes(current => [...current, { prompt: label(field), answer }]);
        try {
          setSetup(await profile(field.id !== 'locations'));
        } catch {
          throw new Error('Your answer was saved. Reload the page to get the next question.');
        }
      }
      setTurns(current => [...current, {
        prompt: label(field), reply: displayAnswer({ ...field, answer }),
        confirmation: policy ? 'I’ll save your limit with your application controls.' : 'Saved to your profile.',
      }]);
      if (remaining) setRevising(undefined);
      else advance();
    });
  }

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

  function answerStory(answer: string) {
    if (!story) return;
    void run(async () => {
      const result = await api<{ confidence: number }>(editing ? '/profile/facts/' + story.id : '/profile/interview/answers', {
        method: editing ? 'PATCH' : 'POST',
        body: JSON.stringify(editing ? { answer } : { question_id: story.id, answer }),
      });
      setOptional(await storyList());
      setIndex(0);
      setEditing(undefined);
      setTurns(current => [...current, {
        prompt: story.label, reply: answer, confirmation: result.confidence >= .8
          ? 'Saved to your profile.' : 'Please clarify using the format in the question.',
      }]);
    });
  }

  return <>
    <CommandBar current="Interview" />
    <main className="interview">
      <header>
        <h1>Career interview</h1>
        <a href="/interview">Back to chat</a>
        <select data-career-choice="topic" aria-label="Interview topic" value={topic} disabled={busy}
          onChange={e => navigate(e.target.value as Topic)}>
          {Object.entries(topics).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select>
      </header>
      {topic === 'provider' ? <>
        {settings ? <>
          <ProviderForm settings={settings} onSettings={setSettings} />
          <Gmail settings={settings} />
        </>
          : <p role={settingsError ? 'alert' : 'status'}>{settingsError || 'Loading settings…'}</p>}
        <button className="interview-link" onClick={() => navigate('documents')}>Back to résumé <ArrowRight size={16} /></button>
      </> : <section data-career-screen className="conversation" aria-label="Interview conversation" aria-busy={busy}>
        <div className="interview-transcript" aria-live="polite">
          {turns.length > 1 && <details>
            <summary>Earlier replies ({turns.length - 1})</summary>
            {turns.slice(0, -1).map((turn, i) => <Exchange key={i} {...turn} />)}
          </details>}
          {turns.length > 0 && <Exchange key={turns.at(-1)!.prompt} {...turns.at(-1)!} />}
          <div className="interview-speaker">Career Agent
            {ids && <span>{topics[topic]} · {index + 1} of {ids.length}</span>}
            {remaining && field && <span>{revising ? 'Edit profile' :
              profileLeft + (profileLeft === 1 ? ' profile question left' : ' profile questions left')}</span>}
            {showingFacts && facts && <span>
              {filled > 0 && `${filled} ${filled === 1 ? 'field' : 'fields'} filled · `}
              {Math.max(0, questionsLeft)} left{facts.length > roundEnd && ' this round'}
            </span>}
          </div>
          {error && <p role="alert">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          {!setup && (error ? <button onClick={() => run(start)}>Try again</button> : 'Loading your profile…')}
          {setup && topic === 'documents' && <>
            <h2>Start with your résumé</h2>
            <p>I can fill in your contact details and work history. You can edit anything I find.</p>
            {settings && !settings.live_enabled && <p>Résumé import works offline. To draft answers, <button
              className="interview-link" disabled={busy} onClick={() => navigate('provider')}>connect a model and enable live mode</button>.</p>}
            {['resume', 'linkedin'].map(kind => {
              const resume = kind === 'resume';
              const imported = setup.documents.includes(kind);
              return <label className="interview-upload" key={kind}>
                {imported ? <Check /> : resume ? <FileUp /> : <Linkedin />}
                <span>{resume ? 'Upload résumé' : 'LinkedIn PDF · Optional'}
                  <small>{resume ? 'PDF, DOCX, TXT or Markdown · 5 MB max' : 'Use LinkedIn’s Save to PDF export · 5 MB max'}</small>
                </span>
                <strong>{imported ? 'Replace' : 'Choose file'}</strong>
                <input type="file" aria-label={resume ? 'Resume file' : 'LinkedIn PDF file'} disabled={busy}
                  accept={resume ? '.pdf,.docx,.txt,.md,.markdown' : '.pdf'} onChange={event => {
                    const file = event.target.files?.[0];
                    event.target.value = '';
                    if (file) upload(kind, file);
                  }} />
              </label>;
            })}
            <Button className="primary-button" disabled={busy} onClick={() => navigate(queue.saved.length || allFacts?.length ? 'remaining' : 'contact')}>Continue <ArrowRight size={16} aria-hidden /></Button>
          </>}
          {field && setup && <>
            <h2>{label(field)}</h2>
            {field.id === 'salary_floor' && <p>Annual USD, for search only.</p>}
            {field.id === 'daily_apply_cap' && <p>Your limit includes manual submissions and resets at midnight ({setup.timezone}). Set it to zero to pause.</p>}
            {field.id === 'autonomy_level' ? <form onSubmit={event => {
              event.preventDefault();
              const body = JSON.stringify({
                daily_apply_cap: cap ?? setup.policy.daily_apply_cap, autonomy_level: new FormData(event.currentTarget).get('mode'),
              });
              void run(async () => {
                await api('/profile/autonomy', { method: 'PUT', body });
                router.push('/apply');
              });
            }}>
              {modes.map(([value, title, note]) => <label className="interview-mode" key={value}>
                <input type="radio" name="mode" value={value} defaultChecked={field.answer === value} disabled={busy} />
                <span>{title}{value === 'auto_threshold' && ` of ${setup.threshold}/100`}<small>{note}</small></span>
              </label>)}
              <p><strong>{setup.submit_enabled ? 'Live submission is enabled.' : 'Draft only. Live submission is disabled.'}</strong>{' '}
                Up to {cap ?? setup.policy.daily_apply_cap} per day.
                Automatic applications pause for questions, CAPTCHAs, email codes and missing accounts.</p>
              <button disabled={busy} className="primary-button">Save and open review <ArrowRight size={16} aria-hidden /></button>
            </form> : <Reply key={field.id} field={field} send={answerField} busy={busy} voice={voice} />}
          </>}
          {showingFacts && (factsError ? <>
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
                onClick={() => setRoundEnd(end => end + roundSize)}>Continue interview</Button>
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
          </>)}
          {showingFacts && !individual && <RepeatedConfirmations disabled={busy} queue={repeated}
            onSaved={item => setRepeated(current => current.filter(q => q.token !== item.token))} />}
          {topic === 'later' && optional && <>
            {story ? <>
              <h2>{story.label}</h2>
              <Reply key={story.id} field={{ id: story.id, answer: story.answer, question: story.label, type: 'story', fact_id: null }}
                send={answerStory} busy={busy} />
            </> : <p>No more stories for now. <Link href="/apply">Open review</Link></p>}
            {optional.saved.length > 0 && <details>
              <Button render={<summary/>}>Saved answers ({optional.saved.length})</Button>
              {optional.saved.map(item => <Button className="interview-link" key={item.id} disabled={busy}
                onClick={() => setEditing(item)}>Edit {item.label}</Button>)}
            </details>}
          </>}
        </div>
        {notes.length > 0 && <details className="saved-profile">
          <summary>Confirmed voice notes ({notes.length})</summary>
          {notes.map(({ prompt, answer }, i) => <div key={i}><span>{prompt}<strong>{answer}</strong></span></div>)}
        </details>}
        <footer>
          {field && !revising && index > 0 && <Button disabled={busy} onClick={() => navigate(topic, index - 1)}>Previous</Button>}
          {field && <Button disabled={busy} onClick={() => { voice.end(); advance(); }}>{revising ? 'Cancel edit' : 'Skip question'}</Button>}
          {((showingFacts && fact) || (topic === 'later' && story)) && <Button disabled={busy}
            onClick={() => {
              setError('');
              setNotice('');
              if (editing) setEditing(undefined);
              else setIndex(index + 1);
            }}>{editing ? 'Cancel edit' : 'Skip question'}</Button>}
          {showingFacts && draftsPending && <button type="button" disabled={busy}
            onClick={companyDrafts}>Draft company answers for review</button>}
          {(!showingFacts || individual) && <Button disabled={busy} onClick={() => navigate('missing')}>
            Missing facts {sharedFacts && '· ' + (sharedFacts.length > roundSize ? 'Top ' + roundSize : sharedFacts.length)}</Button>}
          {!individual && !!individualFacts?.length && <Button disabled={busy} onClick={() => navigate('individual')}>
            Job-specific questions · {individualFacts.length}</Button>}
          {topic !== 'later' && <Button disabled={busy} onClick={() => navigate('later')}>Optional stories</Button>}
          <button disabled={busy} onClick={() => navigate('provider')}>Model and search</button>
        </footer>
        {queue.saved.length > 0 && <details className="saved-profile" key={field?.id}>
          <Button render={<summary/>}>Saved in your profile ({queue.saved.length})</Button>
          {queue.saved.map(item => <div key={item.id}>
            <div>{item.id === 'city' ? 'Home city' : label(item)}{item.source && ' · ' + item.source}
              <strong>{displayAnswer(item)}</strong></div>
            <Button className="interview-link" aria-label={'Edit ' + label(item)} disabled={busy}
              onClick={() => {
                navigate('remaining', remaining ? index : 0);
                setRevising(item);
              }}>Edit</Button>
          </div>)}
        </details>}
      </section>}
    </main>
  </>;
}
