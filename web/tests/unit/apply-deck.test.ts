import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { ApplyCard } from '../../app/apply/card';
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { type Card, boardName, companySiteUrl, fieldSummary, followUpStep, formatManualAnswers, pipelineStage, reviewable, sourceLabel, type Field } from '../../app/apply/state';

test('required alternatives count once when satisfied and whitespace stays blank', () => {
  const resume:Field = {id:'resume',type:'file',label:'Resume',required:true,alternative_group:'cv',options:[]};
  const text = {...resume,id:'paste',type:'textarea'};
  const city = {...text,id:'city',alternative_group:''};
  const result = fieldSummary([resume,text,city], {resume:'base',paste:null,city:' '});
  assert.equal(result.total,3); assert.equal(result.filled,1); assert.deepEqual(result.missing,[city]);
  assert.equal(sourceLabel({value:'test',source:'answer memory',reason:'',needs_review:false}), 'Answer memory');
});
test('template and deferred profile answers show their source and review state', () => {
  for (const source of ['model', 'model cache']) {
    assert.equal(sourceLabel({value:'Chicago',source,reason:'',needs_review:true}), 'Model draft');
  }
  assert.equal(sourceLabel({value:'cover_letter',source:'letter template',reason:'',needs_review:false}), 'Letter template');
  assert.equal(sourceLabel({value:'92000',source:'salary estimate',reason:'',needs_review:true}), 'Salary estimate · Review before applying');
  assert.equal(sourceLabel({value:'Draft',source:'required draft',reason:'',needs_review:true}), 'Draft · Needs review');
  assert.equal(sourceLabel({value:'0',source:'standard answer',reason:'',needs_review:false}), 'Standard answer');
  assert.equal(sourceLabel({value:'early',source:'profile.experience_years',reason:'',needs_review:true}), 'Draft from your background');
  assert.equal(sourceLabel({value:null,source:'standard answer',reason:'Needs your answer',needs_review:true}), 'Needs you');
});

test('the resting dossier summarizes evidence and keeps individual answers private until opened', () => {
  const html = renderToStaticMarkup(createElement(ApplyCard, {
    live:false, recruiterControls:() => createElement('div'), saveDecision:async () => {}, refresh:async () => {},
    card:{finder_id:1, version:1, status:'ready', reason:'',
      job:{title:'Analyst', company:'Example Studio', location:'Chicago', url:'https://example.org/job',
        company_history_tags:['You’ve applied to this company 2 times'], overall:82, required_skills:[{label:'SQL', status:'matched', evidence:'SQL required', reason:'SQL in résumé'}], preferred_skills:[{label:'Python',status:'gap', evidence:'Python preferred', reason:'No Python experience'}],
        snapshot:{pay:'$90,000', experience:'At least 1 year', company_about:'We make reporting tools.',
          duties:['Build reports with customers.'], required:['SQL'], preferred:[], education:null}},
      letter:'Hello from Jason', letter_field_ids:[],
      form:{fields:[
        {id:'travel', label:'Travel', required:true, options:[], type:'text'},
        {id:'why', label:'Why this role?', required:false, options:[], type:'textarea'},
        {id:'schedule', label:'Can you work weekends?', required:true, options:[], type:'boolean'},
        {id:'arbitration', label:'Arbitration agreement', required:false, type:'multi_select', options:[{value:'agree',label:'I agree'}]},
        {id:'name', label:'First name', required:true, options:[], type:'text'},
      ]},
      answers:{travel:{value:'Up to 25%', reason:'Check travel.', source:'standard answer', needs_review:true},
        why:{value:'I built reporting tools.', reason:'Based on the resume.', source:'model draft', needs_review:true},
        schedule:{value:'Yes', reason:'Confirm your availability.', source:'choice proposal', needs_review:true},
        arbitration:{value:['agree'], reason:'Check the terms.', source:'acknowledgement proposal', needs_review:true},
        name:{value:'Alex', reason:'Matched profile.', source:'profile.first_name', needs_review:false}},
      review_question_ids:['travel','why','schedule','arbitration']}
  }));
  assert.match(html, /Example Studio.*Analyst.*Chicago.*\$90,000.*82<sup>%/);
  assert.match(html, /You’ve applied to this company 2 times/);
  assert.match(html, /Build reports with customers\..*Required.*SQL.*Preferred.*Python/);
  assert.match(html, /aria-describedby=.*role="tooltip".*SQL required.*SQL in résumé/);
  assert.match(html, /Python preferred.*No Python experience/);
  assert.match(html, /Application answers.*Needs review · 4.*Job posting/);
  assert.doesNotMatch(html, /Prior application activity|Up to 25%|Alex|reporting tools|weekends|Arbitration agreement/);
  assert.match(html, /No <kbd.*Yes — Dry run <kbd/);
});

test('pipeline keeps dry runs and approved fills separate from submissions', () => {
  const job = {company:'Example', title:'Engineer', location:'Chicago', url:'https://example.org/job', ats:'lever'};
  const item = {job, reason:'', status:'dry_run_filled'};
  assert.equal(pipelineStage(item)?.group, 'Approved, filled as a dry run (not submitted)');
  assert.equal(pipelineStage({...item, missing_labels:[['Postal code']]})?.group, 'Needs attention / manual');
  assert.equal(pipelineStage({...item, status:'filling'})?.status, 'Approved · fill in progress');
  assert.equal(pipelineStage({...item, status:'ready'})?.group, 'To review');
  assert.equal(pipelineStage({...item, status:'rejected_by_user'})?.group, 'Skipped');
  assert.equal(pipelineStage({...item, status:'submitted'})?.group, 'Submitted');
  assert.equal(boardName({...job, ats:'other', url:'https://jobs.smartrecruiters.com/example/1'}), 'SmartRecruiters');
  assert.equal(formatManualAnswers({'Favorite tool?':'SQL', 'School':'Example University'}),
    'Favorite tool? — SQL\nSchool — Example University');
});

test('pipeline distinguishes a CAPTCHA handoff, email verification and a missing receipt', () => {
  const ashby = {url:'https://jobs.ashbyhq.com/example/1'};
  const captcha = {job:ashby, status:'needs_manual', captcha:'image_challenge'} as const;
  const email = {job:{url:'https://job-boards.greenhouse.io/example/jobs/1'}, status:'verification_pending'};
  const unconfirmed = {job:ashby, status:'submission_unconfirmed'};
  assert.equal(pipelineStage(captcha)?.status, 'Security check incomplete');
  assert.match(followUpStep(captcha), /receipt before trying again/);
  const reason = 'The browser closed during the security check. Check for a receipt before trying again.';
  assert.equal(followUpStep({...captcha, reason}), reason);
  assert.equal(followUpStep({...captcha, reason:'Retry with CAREER_BROWSER_HEADED=1'}), followUpStep(captcha));
  assert.equal(pipelineStage(email)?.status, 'Email verification required');
  assert.match(followUpStep(email), /receipt before continuing/);
  assert.deepEqual(pipelineStage(unconfirmed), {group:'Submission unconfirmed', status:'Possibly submitted'});
  assert.match(followUpStep(unconfirmed), /receipt before applying again/);
});

test('manual boards identify the destination and keep ready cards out of the fill deck', () => {
  for (const [url, board] of [
    ['https://jobs.icims.com/jobs/123', 'iCIMS'],
    ['https://jobs.smartrecruiters.com/employer/123', 'SmartRecruiters'],
    ['https://www.indeed.com/viewjob?jk=123', 'Indeed'],
    ['https://careers.example.org/123', 'careers.example.org'],
  ]) {
    const job = {url: 'https://freehire.me/jobs/123', employer_url: url, ats:'other', company:'Example', title:'Analyst', location:''};
    const card = {job, finder_id:1, version:1, status:'ready', reason:''};
    assert.equal(boardName(job), board);
    assert.equal(reviewable(card), false);
    assert.equal(pipelineStage(card)?.group, 'Needs attention / manual');
    assert.equal(pipelineStage({...card, status:'prepared'})?.group, 'Needs attention / manual');
    assert.match(followUpStep(card), board === 'Indeed' ? /follow its application link/ : /posting/);
    assert.equal(pipelineStage({...card, status:'dry_run_filled', missing_labels:[['Email']]})?.status,
      'Dry run filled with gaps (not submitted)');
  }
  const job = {url:'javascript:void(0)'};
  assert.equal(boardName(job), 'Unknown job board');
  assert.match(followUpStep({job, status:'unsupported'}), /Find this role on the employer’s careers site/);
});

test('the company site action requires an employer destination and no pending checks', () => {
  const job = {url:'https://careers.example.org/job/1'};
  const item = {job, status:'needs_manual'};
  assert.equal(companySiteUrl(item), job.url);
  for (const status of ['submission_unconfirmed', 'verification_pending', 'captcha_pending', 'awaiting_verification']) {
    assert.equal(companySiteUrl({...item, status}), undefined);
  }
  assert.equal(companySiteUrl({...item, captcha:'image_challenge'}), undefined);
  assert.equal(companySiteUrl({...item, job:{...job, ats:'aggregator'}}), undefined);
  for (const url of ['javascript:void(0)', 'https://freehire.me/1', 'https://jobs.lever.co/studio/123']) {
    assert.equal(companySiteUrl({...item, job:{url}}), undefined);
  }
});

test('the decision stack requires prepared questions on a supported board', () => {
  const job = {url:'https://jobs.lever.co/studio/123', title:'Engineer', company:'Studio', location:'Remote'};
  const ready = {finder_id:1, version:1, reason:'', status:'ready', job, form:{
    fields:[{id:'name', type:'text', label:'Name', required:true, options:[]}],
  }};
  assert.ok(reviewable(ready));
  assert.ok(reviewable({...ready, job:{...job,url:'https://example.wd42.myworkdayjobs.com/Careers/job/Engineer_J42'}}));
  assert.ok(reviewable({...ready, status:'needs_you'}));
  assert.ok(!reviewable({...ready, form:undefined}));
  assert.ok(!reviewable({...ready, form:{fields:[]}}));
  assert.ok(!reviewable({...ready, status:'preparing'}));
  assert.ok(!reviewable({...ready, job:{...job, web_fill_supported:false}}));
});

test('a proposed salary counts as a review draft', () => {
  const card: Card = {finder_id:1, version:1, status:'needs_you', reason:'',
    job:{title:'Analyst', company:'Example', location:'Denver', url:'https://example.org'},
    form:{fields:[{id:'pay', label:'Expected base', required:true, options:[], type:'text'}]},
    answers:{pay:{value:'70000', reason:'Check salary.', source:'salary proposal', needs_review:true}},
    review_question_ids:['pay']};
  const html = renderToStaticMarkup(createElement(ApplyCard, {
    card, live:false, recruiterControls:() => createElement('div'), saveDecision:async () => {}, refresh:async () => {}}));
  assert.match(html, /Needs review · 1/);

});

test('a required partial draft asks for the missing detail before filling', () => {
  const html = renderToStaticMarkup(createElement(ApplyCard, {
    live:false, recruiterControls:() => createElement('div'), saveDecision:async () => {}, refresh:async () => {},
    card:{finder_id:1, version:1, status:'needs_you', reason:'', partial_fill_supported:true, missing:[['status']],
      job:{title:'Analyst', company:'Example', location:'Chicago', url:'https://example.org/job'},
      form:{fields:[
        {id:'name', label:'Name', type:'text', required:true, options:[]},
        {id:'status', label:'Country and date of citizenship', type:'textarea', required:true, options:[]},
      ]},
      answers:{
        name:{value:'Example', source:'profile.interview', reason:'', needs_review:false},
        status:{value:'United States (citizen)', source:'review draft', reason:'Add the date.', needs_review:true},
      }},
  }));
  assert.match(html, /Country and date of citizenship/);
  assert.doesNotMatch(html, /Fill only/);
});
