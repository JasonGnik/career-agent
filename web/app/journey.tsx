'use client';
import {useEffect,useState} from 'react';
import {DiscoverySourceOptions} from './search-settings';
import {Button} from '@astryxdesign/core/Button';
type Question={question_id?:string;job_id?:string;company?:string;question:string;plain_question?:string;explanation?:string};
type Job={job_id:string;title:string;company?:string;stage:string;status:string;reason?:string;questions?:Question[]};
type Journey={progress?:{target:number;confirmed:number;uncertain:number;pending:number;ready_for_review:number;blocked:number;open_slots:number};stop_reason?:string;id:string;status:string;stage:string;max_results?:number;company?:string;job_title?:string;error?:string;summary?:string;cost_usd:number;can_resume?:boolean;questions?:Question[];jobs?:Job[];stages:{id:string;agent:string;status:string;cost_usd:number}[]};
export function JourneyWorkspace({inspect,openReviews}:{openReviews:()=>void;inspect:(id:string,agent:string)=>void}){
 const [rows,setRows]=useState<Journey[]>([]),[error,setError]=useState(''),[busy,setBusy]=useState(false),[source,setSource]=useState('web');
 const [count,setCount]=useState(1),[letter,setLetter]=useState(true),[answers,setAnswers]=useState<Record<string,Record<string,string>>>({});
 const refresh=async()=>{const r=await fetch('/api/journeys',{cache:'no-store'});if(!r.ok)throw new Error('Workflow status unavailable');setRows(await r.json());};
 useEffect(()=>{refresh().catch(e=>setError(e.message));const timer=setInterval(()=>refresh().catch(e=>setError(e.message)),2000);return()=>clearInterval(timer)},[]);
 const active=rows.some(r=>['queued','running'].includes(r.status));
 async function action(url:string,body?:unknown){setBusy(true);setError('');try{const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},...(body?{body:JSON.stringify(body)}:{})});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Unable to continue');await refresh();return true}catch(e){setError(e instanceof Error?e.message:'Unable to continue');return false}finally{setBusy(false)}}
 async function saveAnswers(id:string){if(await action(`/api/journeys/${id}/answers`,{answers:Object.fromEntries(Object.entries(answers[id]||{}).filter(([,v])=>v.trim()))}))setAnswers({...answers,[id]:{}})}
 return <section className="panel" aria-label="Find and apply workflow">
  <span className="eyebrow">YOUR WORKFLOW</span><h2>Find opportunities. Apply with your story.</h2>
  <p>Choose how many applications to prepare. The agents fill employer forms in the background. Review the answers and attachments in Applications, then approve each submission individually.</p>
  <div className="settings-grid">
   <label>Application target<select value={count} onChange={e=>setCount(Number(e.target.value))} disabled={active}>{[1,2,3,5,10,20].map(n=><option key={n} value={n}>{n} {n===1?'job':'jobs'}</option>)}</select></label>
   <label>Where to search<select value={source} onChange={e=>setSource(e.target.value)} disabled={active}><DiscoverySourceOptions /></select></label>
  </div>
  <label style={{display:'flex',flexDirection:'row',alignItems:'center',gap:12,margin:'16px 0'}}><input style={{width:'auto',margin:0,flex:'0 0 auto'}} type="checkbox" checked={letter} onChange={e=>setLetter(e.target.checked)} disabled={active}/><span>Adapt my uploaded cover letter for each job</span></label>
  <p className="muted">Preparation requires an active testing budget. Employer login and verification steps wait for you.</p>
  <Button label={active?'Preparing applications…':`Prepare ${count} ${count===1?'application':'applications'}`} isDisabled={busy||active} onClick={()=>action('/api/journeys',{source,max_results:count,cover_letter:letter})}/>
  {error&&<p role="alert" className="alert error">{error}</p>}
  {rows.slice(0,5).map(row=><article key={row.id} style={{borderTop:'1px solid var(--border)',marginTop:24,paddingTop:20}}>
   <h3>{row.max_results&&row.max_results>1?`${row.max_results}-job workflow`:row.company?`${row.company} · ${row.job_title}`:'Find and apply'}</h3>
   <p><strong>{row.status.replaceAll('_',' ')}</strong> · {(row.progress?.confirmed ?? (row.jobs?.length?row.jobs.filter(j=>j.status==='completed').length:row.status==='completed'?1:0))}/{row.max_results||1} confirmed · ${row.cost_usd.toFixed(4)} usage-based cost</p>
   {row.progress&&<p className="muted">{row.progress.ready_for_review} ready for review · {row.progress.pending} queued · {row.progress.blocked} need attention · {row.progress.uncertain} awaiting submission confirmation. Unconfirmed submissions reserve a slot to prevent duplicates.</p>}{!!row.progress?.ready_for_review && <Button label="Review applications" variant="secondary" onClick={openReviews} />}{row.stop_reason&&<p>{row.stop_reason}</p>}
   {!!row.jobs?.length?<div className="workflow-jobs">{row.jobs.map(job=><div key={job.job_id} style={{padding:'12px 0',borderBottom:'1px solid var(--border)'}}><strong>{job.company} · {job.title}</strong><p>{job.status.replaceAll('_',' ')} · {job.stage.replaceAll('_',' ')}</p>{job.reason&&<small>{job.reason}</small>}{job.status==='ready_for_review' && !active && <Button label="Prepare this form again" variant="secondary" isDisabled={busy} onClick={()=>action(`/api/journeys/${row.id}/resume?job_id=${encodeURIComponent(job.job_id)}`)} />}</div>)}</div>:<p>{row.stage.replaceAll('_',' ')}</p>}
   {row.error&&<p className="alert warning">{row.error}</p>}{row.summary&&<p>{row.summary}</p>}
   {!!row.questions?.length&&<fieldset><legend>Application details needed</legend><p>These answers are saved with their source. Only affected jobs wait.</p>{Array.from(new Map(row.questions.map(q=>[q.question_id||q.question,q])).values()).map(q=><label key={q.question_id||q.question} style={{display:'block',margin:'12px 0'}}>{q.company&&<small>{q.company} · </small>}{q.plain_question||q.question}<input style={{display:'block',width:'100%'}} value={answers[row.id]?.[q.question_id||q.question]||''} onChange={e=>setAnswers({...answers,[row.id]:{...answers[row.id],[q.question_id||q.question]:e.target.value}})}/><small>{q.explanation}</small></label>)}<Button label="Save answers" variant="secondary" isDisabled={busy} onClick={()=>saveAnswers(row.id)}/></fieldset>}
   <div className="button-row">{row.can_resume&&<Button label="Resume unfinished jobs" variant="secondary" isDisabled={busy} onClick={()=>action(`/api/journeys/${row.id}/resume`)}/>} {row.stages.map(s=><Button key={s.id} variant="secondary" label={`${s.agent} trace · $${s.cost_usd.toFixed(4)}`} onClick={()=>inspect(s.id,s.agent)}/>)}</div>
  </article>)}
 </section>;
}
