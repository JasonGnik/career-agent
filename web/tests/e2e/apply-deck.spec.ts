import {expect,test} from '@playwright/test';
import type {Card} from '../../app/apply/state';

test.beforeEach(async ({page}) => {
  await page.route('**/api/apply-deck/missing-facts*', r => r.fulfill({json:{facts:[]}}));
  await page.route('**/api/applications/history', r => r.fulfill({json:{applications:[]}}));
  await page.route('**/api/apply-deck/intake', r => r.fulfill({json:{answers:[], template:'Dear {company}'}}));
  await page.route('**/api/apply-deck/*/manual-materials', r => r.fulfill({json:{answers:{}, letter:''}}));
});

test('No refreshes review order and explains how skips changed the rank score', async ({page}) => {
  const cards: Card[] = ['Data Analyst', 'Data Analyst II', 'Designer'].map((title, i) => ({
    finder_id: i+1, version: 1, status: 'ready', reason: '',
    form: {fields: [{id: 'city', type: 'text', label: 'City', required: false, options: []}]},
    job: {company: 'Studio', title, location: 'Remote', url: 'https://jobs.lever.co/studio/' + i, overall: 79},
  }));
  let refill = {id:'refill', status:'running', pool_count:2, target_count:6};
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:refill.status}}));
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards, counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false, version:refill.status,
    finder_run:cards.length < 3 ? refill : null,
  }}));
  await page.route('**/api/apply-deck/1/decision', route => {
    expect(route.request().postDataJSON()).toMatchObject({action: 'reject', note: ''});
    cards.shift();
    cards[0].job = {...cards[0].job, rank_score: 77, rank_reason: '−2 points for similar roles you skipped'};
    cards.reverse();
    return route.fulfill({json: {}});
  });
  await page.goto('/apply');
  const posting = page.getByRole('article');
  await expect(posting.getByRole('heading', {name: 'Data Analyst'})).toBeVisible();
  await expect(posting.getByText('Level unknown')).toBeVisible();
  await page.getByRole('button', {name: 'No', exact: true}).click();
  await expect(posting.getByRole('heading', {name: 'Designer'})).toBeVisible();
  await page.getByRole('button', {name:'Review tools'}).click();
  await expect(page.getByText(/2 of 6 found/)).toBeVisible();
  refill = {...refill, status:'completed', pool_count:5};
  await expect(page.getByText('Search complete · 5 of 6 found')).toBeVisible();
  await expect(page.getByRole('button', {name:'Find with saved criteria'})).toBeEnabled();
  await page.keyboard.press('Escape');
  await page.getByRole('button', {name: 'Next card'}).click();
  await expect(posting.getByRole('heading', {name: 'Data Analyst II'})).toBeVisible();
  await page.keyboard.press('j');
  await expect(posting).toContainText('77/100 · Overall 79/100');
  await expect(posting).toContainText('−2 points for similar roles you skipped');
});

test('the review card explains its level and can skip a job as Too senior', async ({page}) => {
  const card: Card = {finder_id: 5, version: 1, status: 'ready', reason: '',
    form: {fields: [{id: 'city', type: 'text', label: 'City', required: false, options: []}]},
    job: {company: 'Studio', title: 'Group Product Manager', location: 'Remote', url: 'https://jobs.lever.co/studio/5',
      posting_level: {level: 'Mid-Senior', evidence: 'title says Group', people_manager: true}}};
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.route('**/api/apply-deck/5/decision', route => route.fulfill({json: {}}));
  await page.goto('/apply');
  await expect(page.getByText('Mid-Senior · title says Group')).toBeVisible();
  await page.getByRole('button', {name: 'Skip with reason'}).click();
  await page.getByRole('button', {name: 'Too senior'}).click();
  const decision = page.waitForRequest('**/api/apply-deck/5/decision');
  await page.getByRole('button', {name: 'Confirm skip', exact: true}).click();
  expect((await decision).postDataJSON()).toMatchObject({action: 'reject', note: 'Too senior'});
});

test('posting drawer shows only the three posting sections on a compact screen', async ({page}) => {
  await page.setViewportSize({width: 1200, height: 720});
  const duties = Array.from({length: 7}, (_, index) =>
    `Duty ${index + 1}: Work with customers to plan changes to their integrations, verify the rollout against their existing workflows, and document the handoff to their support team.`);
  const lastSkill = 'Respond to integration incidents and explain the resolution to customer teams.';
  const description = [
    'Example makes software.',
    '--------', '*The role*', '--------', 'Help customer teams launch their integrations.',
    'Key Responsibilities:', ...duties.map(duty => '* ' + duty),
    'Qualifications', '--------------', '*', '', 'SQL', '*', '', lastSkill,
    '## Bonus Skills & Attributes', '• Familiarity with accessibility testing.',
    '## Benefits', 'Unlimited vacation.',
    '## Compensation', '$90,000',
    '## Policies', 'Read our recruitment policy.',
  ].join('\n');
  const card: Card = {finder_id: 1, version: 1, status: 'ready', reason: '',
    job: {company: 'Example', title: 'Implementation Engineer', location: 'Remote', salary: '$90,000',
      url: 'https://jobs.lever.co/example/1', description},
    form: {fields: [{id: 'name', label: 'Name', type: 'text', required: true, options: []}]}, answers: {}};
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.goto('/apply');

  await page.getByRole('button',{name:'Job posting',exact:true}).click();
  const posting = page.getByRole('region', {name: 'Job posting'});
  await expect(posting.getByText('Example makes software.',{exact:true})).toBeVisible();
  await expect(posting.getByText(/Unlimited vacation/)).toBeHidden();
  await posting.getByText('Original listing').click();
  await expect(posting.getByText(/recruitment policy/)).toBeVisible();
  await posting.getByText('Original listing').click();
  await expect(posting.getByText('$90,000', {exact: true})).toHaveCount(1);
  await expect(posting.getByRole('heading', {level: 2})).toHaveText([
    'Job details', 'What the company does', 'What the job expects', 'Requirements',
  ]);
  await expect(posting.getByRole('heading', {level: 3})).toHaveText(['Required', 'Nice to have']);
  await expect(posting.getByRole('listitem')).toHaveText([...duties, 'SQL', lastSkill, 'Familiarity with accessibility testing.']);
  await expect(posting.getByRole('listitem').first()).toHaveCSS('white-space', 'pre-line');
  await expect(posting.locator('dd')).toHaveText(['Example', 'Implementation Engineer', 'Remote', '$90,000']);
  await posting.getByRole('heading',{name:'Job details'}).scrollIntoViewIfNeeded();
  const last = posting.getByRole('listitem').last();
  await expect(last).not.toBeInViewport();
  await last.scrollIntoViewIfNeeded();
  await expect(last).toBeInViewport();
  expect(await posting.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
});

test('posting drawer uses opportunity headings and leaves out pay and policies within a section', async ({page}) => {
  const card: Card = {finder_id: 1, version: 1, status: 'ready', reason: '',
    job: {company: 'Example', title: 'Customer Success Manager', location: 'Remote',
      salary: '$90,000', url: 'https://boards.greenhouse.io/example/jobs/1',
      description: [
        'Example makes customer support tools.',
        '--------', "*What's the opportunity?*", '--------',
        'Our scaled customer success team helps customers get more from the product.',
        'What will I be doing?', '* Lead new customer deployments.', '* Coordinate technical handoffs.',
        'What skills do I need?', '* Experience running workshops.',
        'Minimum Qualifications', '* SQL.',
        'Example is an Equal Opportunity Employer.', '* See our applicant data policy.',
        '', 'The annual base salary range is $90,000.',
        'Bonus:', '* Video editing.',
        'Comp: $110,000', '* 401k match.',
        'Perks', '* Unlimited vacation.',
      ].join('\n')},
    form: {fields: [{id: 'name', label: 'Name', type: 'text', required: true, options: []}]}, answers: {}};
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.goto('/apply');

  await page.getByRole('button',{name:'Job posting',exact:true}).click();
  const posting = page.getByRole('region', {name: 'Job posting'});
  await expect(posting.getByRole('heading', {level: 2})).toHaveText([
    'Job details', 'What the company does', 'What the job expects', 'Requirements',
  ]);
  await expect(posting.getByText('Our scaled customer success team helps customers get more from the product.',{exact:true})).toBeVisible();
  await expect(posting.getByRole('listitem')).toHaveText([
    'Lead new customer deployments.', 'Coordinate technical handoffs.', 'Experience running workshops.', 'SQL.',
  ]);
  await expect(posting.locator('.graphite-brief')).not.toContainText(/annual base salary|Equal Opportunity Employer|applicant data policy|Video editing|\$110,000|401k match|Unlimited vacation/);
  await expect(posting.getByText('$90,000', {exact: true})).toHaveCount(1);
});

test('CAPTCHA alert follows the paused application while another card stays open', async ({page}) => {
  const reason = 'Solve the CAPTCHA in the Workday browser on display :99. This application will resume automatically.';
  const paused = {finder_id:1, status:'captcha_pending', reason,
    job:{company:'Example Instruments', title:'Engineer', ats:'workday'}};
  const ready:Card = {finder_id:2, version:1, status:'ready', reason:'',
    job:{company:'Studio', title:'Writer', location:'Remote', url:'https://jobs.lever.co/example/2'},
    form:{fields:[{id:'city', type:'text', label:'City', required:false, options:[]}]}, review_question_ids:['city']};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    version:paused.status, cards:[ready], pipeline:[paused, ready], counts:{ready:1}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.goto('/apply');
  await page.route('**/api/apply-deck/version', r => r.fulfill({json:{version:paused.status}}));
  const alert = page.getByRole('alert').filter({hasText:'CAPTCHA needs you'});
  await expect(alert).toBeInViewport();
  await expect(alert).toContainText('Example Instruments');
  await expect(alert).toContainText(reason);
  await page.keyboard.press('a');
  const city = page.getByRole('article').getByLabel('City');
  await city.fill('Chicago');
  paused.status = 'filling';
  paused.reason = '';
  await expect(alert).toHaveCount(0);
  await expect(city).toHaveValue('Chicago');
  page.once('dialog', dialog => dialog.dismiss());
  await page.getByRole('button',{name:'Missing facts (0)'}).click();
  await expect(city).toHaveValue('Chicago');
});

test('open questions filters review navigation and updates counts as answers are saved', async ({page}) => {
  const cards:Card[] = ['ready', 'needs_you', 'needs_you', 'unsupported'].map((status,i) => ({
    finder_id:i+1, version:1, status, reason:'',
    job:{company:'Studio', title:'Role '+(i+1), location:'Remote', url:'https://jobs.lever.co/example/'+i},
    form:{fields:[{id:'city', type:'text', label:'City', required:true, options:[]}]},
    review_question_ids:status === 'needs_you' ? ['city'] : [],
  }));
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{
    cards, counts:{ready:cards.filter(c=>c.status==='ready').length, needs_you:cards.filter(c=>c.status==='needs_you').length,
      unsupported:1}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.route('**/api/apply-deck/*/decision', r => {
    const card = cards.find(c => r.request().url().endsWith('/'+c.finder_id+'/decision'))!;
    expect(r.request().postDataJSON()).toMatchObject({action:'save', edits:{city:'Chicago'}});
    card.status = 'ready';
    card.version++;
    card.review_question_ids = [];
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  const all = page.getByRole('button',{name:'All (3)', exact:true});
  await expect(all).toHaveAttribute('aria-pressed','true');
  await expect(page.getByRole('button',{name:'Ready (1)'})).toBeVisible();
  await page.getByRole('button',{name:'Missing facts (2)'}).click();
  await expect(page.getByText('1 of 2')).toBeInViewport();
  await expect(page.getByRole('article')).toContainText('Role 2');
  await page.getByRole('button',{name:'Next card'}).click();
  await expect(page.getByRole('article')).toContainText('Role 3');
  for (const remaining of [1,0]) {
    await page.getByRole('button',{name:'Application answers',exact:true}).click();
    await page.getByRole('article').getByLabel('City').fill('Chicago');
    await page.getByRole('button',{name:'Save edits'}).click();
    await expect(page.getByRole('button',{name:`Missing facts (${remaining})`})).toHaveAttribute('aria-pressed','true');
  }
  await expect(page.getByRole('heading',{name:'No open questions.'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Ready (3)'})).toBeVisible();
  await page.goto('/tracker');
  await page.locator('summary').filter({hasText:'Role 2'}).click();
  await page.getByRole('button',{name:'Open review card'}).click();
  await expect(all).toHaveAttribute('aria-pressed','true');
  await expect(page.getByRole('article')).toContainText('Role 2');
});

test('Workday email verification displays the pause and resumes without a second Yes', async ({page}) => {
  const reason = 'Open the Workday verification email. This application will continue after you verify.';
  const card:Card = {finder_id:2, version:1, status:'awaiting_verification', reason,
    job:{company:'Example Instruments', title:'Fixture Engineer', location:'Sample City', ats:'workday',
      url:'https://example.wd42.myworkdayjobs.com/Careers/job/Engineer_J42'},
    form:{fields:[]}, letter:'', answers:{}};
  await page.route(/\/api\/apply-deck(?:\?|$|\/\d+\/decision$)/, async route => {
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:{version:card.status, cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false}});
  });
  await page.route('**/api/apply-deck/version', r => r.fulfill({json:{version:card.status}}));
  await page.goto('/apply');
  await expect(page.getByText('DRY RUN — submit disabled')).toBeVisible();
  await expect(page.getByRole('button',{name:'Yes',exact:true})).toHaveCount(0);
  await expect(page.getByRole('alert').filter({hasText:'Verification required'})).toContainText(reason);
  card.status = 'filling';
  card.reason = '';
  await expect(page.getByRole('alert').filter({hasText:'Verification required'})).toHaveCount(0);
  await page.goto('/tracker');
  await expect(page.getByText('Example Instruments · Fixture Engineer · Workday · Approved · fill in progress')).toBeVisible();
  await expect(page.getByRole('heading', {name:'Submitted (0)', exact:true})).toBeVisible();
});

test('Workday opens on Yes and returns a question after the remaining cards', async ({page}) => {
  const card:Card = {finder_id:2, version:4, status:'ready', reason:'',
    job:{company:'Example Instruments', title:'Fixture Engineer', location:'Remote', ats:'workday',
      url:'https://example.wd42.myworkdayjobs.com/Careers/job/Engineer_J42'}, form:{fields:[]},answers:{}};
  const other:Card = {...card, finder_id:3, job:{...card.job,title:'Second role'}};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[card,other], counts:{}, cost_usd:0, unprepared:0, submit_enabled:true}}));
  await page.route('**/api/apply-deck/*/decision', r => {
    const body = r.request().postDataJSON();
    if (body.action === 'accept') {
      expect(body).toMatchObject({version:4,live:true,edits:{}});
      card.status='awaiting_answer'; card.version++;
      card.form={fields:[{id:'Questions/cert', label:'Which certificate?', type:'text', required:true, options:[]}]};
      card.answers={'Questions/cert':{value:null,source:'',reason:'Needs you',needs_review:true}};
      card.review_question_ids=['Questions/cert'];
    } else if (body.action === 'reject') other.status='rejected_by_user';
    else if (body.action === 'later') card.version++;
    else {
      expect(body).toMatchObject({action:'save',edits:{'Questions/cert':'Fixture certificate'}});
      card.status='filling';
    }
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByText('Live submission enabled')).toBeVisible();
  await expect(page.getByText('Workday questions open after Yes')).toBeVisible();
  await page.getByRole('button',{name:'Yes — Apply',exact:true}).click();
  await expect(page.locator('article')).toContainText('Second role');
  await page.getByRole('button',{name:'No',exact:true}).click();
  await expect(page.getByText('Your application tab is open.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Answer later'}).click();
  await page.getByRole('button',{name:'Application answers',exact:true}).click();
  await page.getByRole('textbox',{name:'Which certificate?'}).fill('Fixture certificate');
  await page.getByRole('button',{name:'Continue application'}).click();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.goto('/tracker');
  await expect(page.getByRole('heading',{name:'Fill in progress (1)'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Submitted (0)'})).toBeVisible();
});

test('edit and accept a prepared card, inspect dry run, skip with No', async ({page}) => {
  const base:Card = {finder_id:1,version:1,status:'needs_you',reason:'',cost_usd:.01,
    job:{company:'Example Studio',title:'Analyst',location:'Remote',url:'https://example.org/job',ats:'greenhouse',
      snapshot:{pay:'$90,000 per year', experience:'At least 1 year',
        duties:['Build reports with customers.'], required:['SQL'], preferred:[], education:null, company_about:'We make reporting tools.'}},
    letter:'Original letter',letter_field_ids:['cover_letter'],
    review_question_ids:['city','travel'],
    form:{fields:[{id:'city',type:'text',label:'City',required:true,options:[]},
      {id:'cover_letter',name:'cover_letter',type:'file',label:'Letter PDF',required:false,options:[]},
      {id:'travel',type:'text',label:'Travel availability',required:false,options:[]}]},
    answers:{city:{value:null,reason:'Location is unknown.',source:'',needs_review:true},
      cover_letter:{value:'cover_letter',reason:'Candidate template.',source:'letter template',needs_review:false},
      travel:{value:null,reason:'Needs your answer: Check the trip frequency.',source:'standard answer',needs_review:true}}};
  const failed:Card = {...base, finder_id:3, status:'needs_manual', reason:'Employer form requires CAPTCHA.',
    missing_labels:[['Postal code']], job:{...base.job,title:'Consultant'}};
  const cards = [base,{...base, finder_id:2, letter_field_ids:[], letter:'',
    form:{fields:base.form!.fields.filter(f => f.id !== 'cover_letter')}, job:{...base.job,title:'Engineer'}}, failed];
  let note = '';
  await page.route(/\/api\/apply-deck(?:\?|$|\/\d+\/decision$)/, async route => {
    const req = route.request();
    if (req.method() === 'POST') {
      const body = req.postDataJSON();
      if (body.action === 'accept') {
        expect(body.edits.city).toBe('Sample City'); expect(body.letter).toBe('Reviewed letter');
        expect(body.live).toBe(false); expect(body.reviewed_answers).toEqual({city:null, travel:null}); cards[0].status = 'dry_run_filled';
      } else {cards[1].status='rejected_by_user'; note=body.note;}
      return route.fulfill({json:{status:'ok'}});
    }
    return route.fulfill({json:{cards,counts:{},cost_usd:.02,unprepared:0,submit_enabled:false}});
  });
  await page.goto('/apply');
  await expect(page.getByText('DRY RUN — submit disabled')).toBeVisible();
  await page.getByRole('button',{name:'Review tools'}).click();
  await expect(page.getByText('Dry run uses placeholder attachments')).toBeVisible();
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:'Job posting',exact:true}).click();
  await expect(page.getByText('1 of 2')).toBeInViewport();
  const posting = page.getByRole('region',{name:'Job posting'});
  const proposal = page.getByRole('region',{name:'Proposed application'});
  await expect(posting.getByText('We make reporting tools.')).toBeVisible();
  await expect(posting.getByText('Build reports with customers.')).toBeVisible();
  await page.keyboard.press('a');
  await expect(proposal.getByRole('heading',{name:'City'})).toBeVisible();
  await expect(posting).toBeHidden();
  await expect(page.getByRole('region',{name:'Application pipeline'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Yes',exact:true})).toBeDisabled();
  await expect(proposal.getByRole('heading',{name:'Travel availability'})).toBeVisible();
  await proposal.getByText('Review notes', {exact:true}).last().click();
  await expect(page.getByText(/Needs your answer: Check the trip frequency/)).toBeVisible();
  await expect(proposal.getByRole('textbox', {name:'Travel availability', exact:true})).toBeEmpty();
  await page.keyboard.press('e');
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toBeFocused();
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toHaveValue('Original letter');
  await proposal.getByRole('textbox', {name:'Cover letter', exact:true}).fill('Reviewed letter');
  await proposal.getByRole('button',{name:'Back to questions'}).click();
  await proposal.getByRole('textbox', {name:'City', exact:true}).fill('Sample City');
  await expect(page.getByRole('meter')).toHaveCount(0);
  await page.getByRole('button',{name:'Yes',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Engineer'})).toBeVisible();
  await expect(page.getByText('1 of 1')).toBeInViewport();
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'No',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  expect(note).toBe('');
  await page.goto('/tracker');
  await expect(page.getByText(/Filled, not submitted/)).toBeVisible();
  await page.getByText('Example Studio · Consultant · Greenhouse · Needs attention / manual').click();
  await expect(page.getByText('Employer form requires CAPTCHA.')).toBeVisible();
  await expect(page.getByText('Postal code')).toBeVisible();
});

test('saving answers keeps the current card open with its updated questions', async ({page}) => {
  const card: Card = {finder_id:1, version:1, status:'needs_you', reason:'',
    job:{company:'First employer', title:'First role', location:'Remote', url:'https://example.org/1', ats:'greenhouse'},
    form:{fields:[
      {id:'location', type:'text', label:'Where do you live?', required:true, options:[]},
      {id:'extra', type:'text', label:'What else should we know?', required:true, options:[]},
    ]},
    review_question_ids:['location','extra'], answers:{}};
  const second = {...card, finder_id:2, job:{...card.job, company:'Second employer', title:'Second role'}};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    cards:[card,second], counts:{}, cost_usd:0, unprepared:0, submit_enabled:true,
  }}));
  await page.route('**/api/apply-deck/2/decision', r => {
    expect(r.request().postDataJSON()).toMatchObject({action:'save', edits:{location:'Chicago'}});
    second.version++;
    second.review_question_ids = ['extra'];
    second.answers = {location:{value:'Chicago', source:'job_answer', reason:'Applicant answer', needs_review:false}};
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await page.getByRole('button',{name:'Next card', exact:true}).click();
  const article = page.locator('article.graphite-card');
  await expect(article.getByRole('heading',{name:'Second role'})).toBeVisible();
  await page.keyboard.press('a');
  await article.getByRole('textbox',{name:'Where do you live?'}).fill('Chicago');
  await article.getByRole('button',{name:'Save edits'}).click();
  await expect(article.getByRole('textbox',{name:'Where do you live?'})).toHaveCount(0);
  await expect(article.getByRole('heading',{name:'Second role'})).toBeVisible();
  await article.getByRole('button',{name:'Yes — Apply',exact:true}).click();
  await expect(article.getByRole('textbox', {name:'What else should we know?'})).toBeVisible();
  await expect(article.getByRole('button',{name:'Yes — Apply',exact:true})).toBeDisabled();
});

test('a prepared Greenhouse card shows every review question and the decision in one viewport', async ({page}) => {
  const card: Card = {finder_id:1, version:1, status:'needs_you', reason:'',
    job:{company:'Example Studio', title:'Engineer', location:'Remote',
      url:'https://job-boards.greenhouse.io/example/jobs/1'},
    form:{fields:[
      {id:'first_name', type:'text', label:'First Name', required:true, options:[]},
      {id:'resume', type:'file', label:'Resume/CV', required:true, alternative_group:'resume', options:[]},
      {id:'resume_text', type:'textarea', label:'Resume/CV', required:true, alternative_group:'resume', options:[]},
      {id:'why', type:'textarea', label:'Why this company?', required:true, options:[]},
      {id:'requirements', type:'boolean', label:'Can you meet all role requirements?', required:true, options:[],
        description:'<p>Read the <a title="Instructions > terms" href="https://example.org/agreement.pdf">applicant agreement</a>.</p>' +
          '<p>Check the terms &amp; conditions.</p><a href="javascript:alert(1)">Invalid link</a>'},
    ]},
    answers:{
      first_name:{value:'Alex', source:'profile.first_name', reason:'Matched profile.', needs_review:false},
      resume:{value:'resume', source:'document', reason:'Sample resume.', needs_review:false},
      resume_text:{value:null, source:'', reason:'Duplicate resume control.', needs_review:true},
      why:{value:'I built a reporting tool.', source:'experience draft', reason:'Based on the resume.', needs_review:true},
      requirements:{value:'Yes', source:'requirement proposal', reason:'Your preference is to propose Yes.', needs_review:true},
    },
    review_question_ids:['why','requirements'],
  };
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.goto('/apply');
  const proposal = page.getByRole('region', {name:'Proposed application'});
  await expect(page.getByText('1 of 1')).toBeInViewport();
  await page.keyboard.press('a');
  const responses = proposal.getByRole('textbox', {name:'Why this company?'});
  await expect(responses).toHaveValue('I built a reporting tool.');
  await expect(responses).toBeInViewport();
  await expect(proposal.getByLabel('First Name')).toHaveCount(0);
  await expect(proposal.getByLabel('Resume/CV')).toHaveCount(0);
  const requirements = proposal.getByRole('combobox', {name:'Can you meet all role requirements?'});
  await expect(requirements).toHaveValue('Yes');
  await expect(requirements).toBeInViewport();
  await proposal.getByText('Question instructions', {exact:true}).click();
  const agreement = proposal.getByRole('link', {name:'applicant agreement'});
  await expect(agreement).toHaveAttribute('href', 'https://example.org/agreement.pdf');
  await expect(agreement).toHaveAttribute('rel', 'noopener noreferrer');
  expect(await proposal.locator('.graphite-instructions p').innerText()).toContain(
    'Read the applicant agreement.\nCheck the terms & conditions.');
  await expect(proposal.getByRole('link', {name:'Invalid link'})).toHaveCount(0);
  await proposal.getByText('Question instructions', {exact:true}).click();
  await expect(page.getByRole('button', {name:'Next question'})).toHaveCount(0);
  const cardBox = await page.locator('.graphite-card').boundingBox();
  const footer = await page.locator('.graphite-decision').boundingBox();
  expect(footer!.y + footer!.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  expect(cardBox!.width).toBe(760);
  expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBe(900);
});

test('tracker separates dry runs, unconfirmed attempts and confirmed submissions', async ({page}) => {
  let submitted = false;
  const uncertain = {id:'uncertain', status:'submission_unconfirmed',
    job:{title:'Analyst', company:'Other Studio', url:'https://jobs.ashbyhq.com/example/1', ats:'ashby'}};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[], pipeline:[
    {id:'demo',status:'dry_run_filled',job:{title:'Analyst',company:'Example Studio',ats:'lever'},
      screenshot:'/apply-deck/1/screenshot'},
    {id:'second',status:submitted ? 'submitted' : 'filling',job:{title:'Engineer',company:'Sample Studio',ats:'ashby'}},
    uncertain,
  ]}}));
  await page.route('**/api/applications/history', r => r.fulfill({json:{
    application_tracker:{daily:[{date:'2026-06-01',submitted:0,dry_run_filled:1},{date:'2026-06-03',submitted:1,dry_run_filled:0}],cost_usd:.024},
    applications:[{id:'demo',job_id:'demo',job:{title:'Analyst',company:'Example Studio'},status:'dry_run_filled',
      cost_usd:.012,events:[],screenshot:'/apply-deck/1/screenshot'},
      {id:'second',job_id:'second',job:{title:'Engineer',company:'Sample Studio'},status:submitted ? 'submitted' : 'filling',cost_usd:.012,events:[]},
      {...uncertain, job_id:uncertain.id, events:[]}]
  }}));
  await page.goto('/tracker');
  await expect(page.getByRole('heading', {name:'Fill in progress (1)'})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Submission unconfirmed (1)'})).toBeVisible();
  const unconfirmed = page.locator('details').filter({hasText:'Other Studio · Analyst · Ashby · Possibly submitted'});
  await unconfirmed.locator('summary').click();
  await expect(unconfirmed).toContainText('Check for an employer receipt before applying again.');
  await expect(unconfirmed.getByRole('link', {name:'Open job posting'})).toHaveCount(0);
  submitted = true;
  await expect(page.getByRole('heading',{name:'Applications over time'})).toBeVisible();
  await expect(page.getByRole('img',{name:/daily and cumulative/})).toBeVisible();
  const history = page.getByRole('figure').filter({ hasText: 'Applications over time' });
  await expect(history).toContainText('1 submitted');
  await expect(history).not.toContainText(/dry runs|2026-06-01/i);
  await page.getByText('Example Studio · Analyst · Lever · Filled, not submitted (dry run)', {exact:true}).click();
  await expect(page.getByRole('link',{name:'Screenshot'})).toHaveAttribute('href','/api/apply-deck/1/screenshot');
  await expect(page.getByRole('table',{name:'Applications'}).locator('tbody tr')).toHaveCount(1);
});

test('edit intake and copy a manual iCIMS proposal without submitting', async ({page, context}) => {
  const card = {finder_id:5, status:'unsupported', reason:'Manual', job:{company:'Manual Studio', title:'Engineer',
    location:'Chicago', ats:'icims', url:'https://manual.icims.com/jobs/42'}};
  const saved = {email: 'sample@example.invalid', template: 'Dear {company}'};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[card], pipeline:[card], counts:{},
    cost_usd:0, unprepared:0, submit_enabled:false}}));
  await page.route('**/api/apply-deck/intake', r => {
    if (r.request().method() === 'POST') {
      const {id, value} = r.request().postDataJSON() as {id: keyof typeof saved; value: string};
      expect(value).not.toEqual(saved[id]);
      saved[id] = value;
      return r.fulfill({json:{value}});
    }
    return r.fulfill({json:{answers:[{id:'email', label:'Email', value:saved.email}], template:saved.template}});
  });
  await page.route('**/api/apply-deck/5/manual-materials', r => r.fulfill({json:{
    letter:saved.template.replace('{company}', 'Manual Studio'), answers:{Email:saved.email},
  }}));
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/apply');
  await page.getByRole('button',{name:'Review tools'}).click();
  await expect(page.getByLabel('Email', {exact:true})).toHaveValue('sample@example.invalid');
  await page.getByLabel('Email', {exact:true}).press('Enter');
  await page.getByLabel('Email', {exact:true}).fill('changed@example.invalid');
  await page.getByRole('button',{name:'Save Email',exact:true}).click();
  await expect(page.getByText('Saved', {exact:true})).toBeVisible();
  await page.getByLabel('Cover letter template', {exact:true}).fill('Hello {company}');
  await page.getByRole('button',{name:'Save Cover letter template',exact:true}).click();
  await expect(page.getByText('Saved', {exact:true})).toHaveCount(2);
  await page.reload();
  await page.getByRole('button',{name:'Review tools'}).click();
  await expect(page.getByLabel('Email', {exact:true})).toHaveValue('changed@example.invalid');
  await expect(page.getByLabel('Cover letter template', {exact:true})).toHaveValue('Hello {company}');
  await page.getByRole('button', {name:'Close', exact:true}).click();
  await page.getByRole('link', {name:/1 for manual review in Tracker/}).click();
  const row = page.locator('details').filter({has: page.getByText('Manual Studio · Engineer · iCIMS · Needs attention / manual', {exact:true})});
  await expect(row.locator('summary')).toContainText('Open the posting on iCIMS and complete the form manually.');
  await expect(page.getByRole('heading',{name:'Submitted (0)',exact:true})).toBeVisible();
  await row.locator('summary').click();
  await expect(row.getByRole('link',{name:'Open job posting'})).toHaveAttribute('href', card.job.url);
  await expect(row.getByLabel('Proposed cover letter', {exact:true})).toHaveValue('Hello Manual Studio');
  await page.getByRole('button',{name:'Copy proposed answers', exact:true}).click();
  await expect(page.getByText('Copied', {exact:true})).toBeVisible();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('Email — changed@example.invalid');
  await row.getByLabel('Answers to copy').selectOption({label:'Email'});
  await row.getByRole('button',{name:'Copy selected answer',exact:true}).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('changed@example.invalid');
  await row.getByRole('button',{name:'Copy proposed cover letter',exact:true}).click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('Hello Manual Studio');
});

test('save an answer without approving, then skip with a reason', async ({page}) => {
  const card: Card = {finder_id:6, version:1, status:'ready', reason:'',
    job:{company:'Test Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/123'},
    form:{fields:[{id:'city', type:'text', label:'City', required:false, options:[]}]},
    answers:{city:{value:null, source:'', reason:'Current city is unknown.', needs_review:true}},
    review_question_ids:['city']};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{
    cards:[card], counts:{}, unprepared:0, cost_usd:0, submit_enabled:false,
  }}));
  const decisions: string[] = [];
  await page.route('**/api/apply-deck/6/decision', r => {
    const body = r.request().postDataJSON();
    decisions.push(body.action);
    expect(body.version).toBe(card.version);
    card.version++;
    if (body.action === 'save') {
      expect(body.edits.city).toBe('Evanston');
      card.answers!.city.value = body.edits.city;
      card.review_question_ids = [];
    } else {
      expect(body.note).toBe('Location · Too far');
      card.status = 'rejected_by_user';
    }
    return r.fulfill({json:{status:card.status}});
  });
  await page.goto('/apply');
  await page.getByRole('button',{name:'Application answers',exact:true}).click();
  await page.getByRole('textbox', {name:'City'}).fill('Evanston');
  await page.getByRole('button', {name:'Save edits'}).click();
  await expect(page.getByRole('button', {name:'Save edits'})).toHaveCount(0);
  await page.getByRole('button',{name:'Application answers',exact:true}).click();
  await expect(page.getByRole('heading', {name:'No questions need your answer'})).toBeVisible();
  await page.getByRole('button', {name:'Skip with reason'}).click();
  await page.getByRole('button', {name:'Location', exact:true}).click();
  await page.getByLabel('Optional note').fill('Too far');
  await page.getByRole('button', {name:'Confirm skip'}).click();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.goto('/tracker');
  await expect(page.getByRole('heading', {name:'Skipped (1)'})).toBeVisible();
  expect(decisions).toEqual(['save', 'reject']);
});

test('find with saved criteria, wait for prepared forms, approve twice and skip the next application', async ({page}) => {
  const makeCard = (id:number, title:string):Card => ({finder_id:id, version:1, status:'ready', reason:'',
    job:{company:'Example Studio', title, location:'Remote', url:'https://jobs.lever.co/studio/' + id},
    form:{fields:[{id:'city', type:'text', label:'City', required:true, options:[]}]},
    answers:{city:{value:'Chicago', source:'profile.city', reason:'Candidate location', needs_review:false,
      evidence:[{quote:'Chicago, IL', source_kind:'resume'}]}}});
  const first = makeCard(1,'Designer');
  const cards:Card[] = [];
  let searchStatus = '';
  let unprepared = 1;
  let releasePrep!:() => void;
  const holdPrep = new Promise<void>(resolve => {releasePrep = resolve;});
  await page.route('**/api/apply-deck/version', r => r.fulfill({json:{version:searchStatus}}));
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{version:searchStatus, cards, counts:{}, found_jobs:[{id:8, title:'An old job', company:'Example Studio', status:'skipped'}], unprepared,
    finder_run:searchStatus ? {id:'search', status:searchStatus, target_count:100, pool_count:searchStatus === 'running' ? 72 : 100} : null, submit_enabled:false, cost_usd:0}}));
  await page.route('**/api/apply-deck/prepare', async r => {
    expect(r.request().method()).toBe('POST');
    await holdPrep;
    cards.push({...first, status:'preparing', form:undefined, answers:undefined});
    unprepared = 0;
    return r.fulfill({json:{queued:1}});
  });
  await page.route('**/api/finder/runs', r => {
    expect(r.request().method()).toBe('POST');
    expect(r.request().postData()).toBeNull();
    searchStatus = 'running';
    return r.fulfill({status:202, json:{id:'search', status:searchStatus}});
  });
  const decisions:string[] = [];
  await page.route('**/api/apply-deck/*/decision', r => {
    const id = Number(r.request().url().split('/').at(-2));
    const body = r.request().postDataJSON();
    decisions.push(id + '/' + body.action);
    expect(body.live).toBe(false);
    cards.find(c => c.finder_id === id)!.status = body.action === 'accept' ? 'filling' : 'rejected_by_user';
    return r.fulfill({json:{status:'ok'}});
  });
  await page.route('**/api/applications/history', r => r.fulfill({json:{applications:[]}}));
  await page.goto('/apply');
  await expect(page.getByRole('heading', {name:'No jobs to review.'})).toBeVisible();
  await expect(page.getByText('An old job')).toHaveCount(0);
  await expect(page.getByRole('meter')).toHaveCount(0);
  const yes = page.getByRole('button', {name:'Yes', exact:true});
  await expect(yes).toHaveCount(0);
  releasePrep();
  await expect(page.getByText('Preparing your applications…')).toBeVisible();
  await page.getByRole('button',{name:'Review tools'}).click();
  await expect(yes).toHaveCount(0);
  const find = page.getByRole('button', {name:'Find with saved criteria'});
  await Promise.all([page.waitForResponse('**/api/apply-deck'), find.click()]);
  await expect(find).toBeDisabled();
  await expect(page.getByText('Searching with your saved criteria… · 72 of 100 found')).toBeVisible();
  searchStatus = 'completed';
  cards.splice(0, 1, first, makeCard(2,'Engineer'), makeCard(3,'Analyst'));
  await expect(find).toBeEnabled();
  await expect(page.getByText('Search complete · 100 of 100 found')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading', {name:'Designer', exact:true})).toBeVisible();
  await page.locator('article[aria-busy]').focus();
  await page.keyboard.press('a');
  await expect(page.getByRole('heading', {name:'No questions need your answer'})).toBeVisible();
  await page.keyboard.press('y');
  await expect(page.getByRole('heading',{name:'Engineer',exact:true})).toBeVisible();
  await expect(page.getByText('1 of 2')).toBeVisible();
  await yes.click();
  await expect(page.getByRole('heading',{name:'Analyst',exact:true})).toBeVisible();
  await page.keyboard.press('n');
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.getByRole('link', {name:'Tracker',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Skipped (1)'})).toBeVisible();
  expect(decisions).toEqual(['1/accept','2/accept','3/reject']);
  await expect(page.getByRole('heading',{name:'Submitted (0)'})).toBeVisible();
  const pipeline = page.getByRole('region', {name:'Application pipeline'});
  const theme = () => pipeline.evaluate(el => getComputedStyle(el).getPropertyValue('--color-bg').trim().toLowerCase());
  await expect(page.getByRole('heading',{name:'Fill in progress (2)'})).toBeVisible();
  await expect(page).toHaveURL(/\/tracker$/);
  await expect(pipeline).toBeVisible();
  expect(await theme()).toBe('#0c0c0c');
});

test('manual application shows answers when background preparation finishes', async ({page}) => {
  const item = {finder_id:7, status:'needs_manual', draft_pending:true,
    job:{company:'Manual Studio', title:'Engineer', ats:'greenhouse'}};
  let requested = 0;
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[], pipeline:[item], counts:{},
    cost_usd:0, unprepared:0, submit_enabled:false}}));
  await page.route('**/api/apply-deck/7/draft-answers', r => {
    requested++;
    return r.fulfill({json:{status:'queued'}});
  });
  await page.route('**/api/apply-deck/7/manual-materials', r => r.fulfill({json:{
    letter:'Existing letter', answers:item.draft_pending ? {} : {'Why us?':'I want to build reporting tools.'},
  }}));
  await page.goto('/tracker');
  await page.locator('summary').filter({hasText:'Manual Studio'}).click();
  await expect(page.getByLabel('Proposed cover letter', {exact:true})).toHaveValue('Existing letter');
  await expect(page.getByText('Preparing application answers…', {exact:true})).toBeVisible();
  await expect(page.getByRole('button', {name:/draft answers/i})).toHaveCount(0);
  item.draft_pending = false;
  await expect(page.getByLabel('Proposed answers', {exact:true})).toHaveValue(/I want to build reporting tools/);
  await expect(page.getByLabel('Proposed cover letter', {exact:true})).toHaveValue('Existing letter');
  expect(requested).toBe(1);
});

test('dossier toggles details, keeps shortcuts out of drafts and sends the chosen skip reason', async ({page}) => {
  const card: Card = {finder_id:8, version:1, status:'needs_you', reason:'',
    job:{company:'Studio', title:'Builder', location:'Chicago; Atlanta; Boston', url:'https://jobs.lever.co/studio/8',
      brief:'Build client applications.', overall:88, required_skills:[{label:'SQL',status:'matched', evidence:'Write SQL queries.',reason:'SQL on résumé.'}, {label:'Python',status:'gap',evidence:'Use Python.',reason:'Missing Python experience.'}],
      preferred_skills:[{label:'Design',status:'neutral',evidence:'Design is a plus.',reason:'No verified design work.'}]},
    form:{fields:[{id:'story', label:'Describe a project', type:'textarea', required:true, options:[]}]},
    review_question_ids:['story']};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, cost_usd:0, unprepared:0}}));
  await page.route('**/api/apply-deck/missing-facts*', r => r.fulfill({json:{facts:[{
    finder_id:8,version:1,field_id:'story',occurrences:[{finder_id:8,field_id:'story'}],
    label:'Describe a project',required:true,drafts:['I built a reporting tool.'],options:[],can_draft:true,
  }]}}));
  const decisions: unknown[] = [];
  await page.route('**/api/apply-deck/8/decision', r => {
    decisions.push(r.request().postDataJSON());
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByRole('region',{name:'Required'})).toContainText('1/2');
  await expect(page.getByRole('button',{name:'Salary',exact:true})).toHaveCount(0);
  const tip = page.getByRole('tooltip');
  const bounds = await page.getByRole('article').boundingBox();
  for (const [label, excerpt, reason] of [
    ['Chicago +2','Chicago · Atlanta · Boston','All locations'],
    ['SQL','Write SQL queries.','SQL on résumé.'],
    ['Python','Use Python.','Missing Python experience.'],
    ['Design','Design is a plus.','No verified design work.'],
  ]) {
    const chip = page.locator('article [aria-describedby]').filter({hasText:label}).first();
    await chip.hover();
    await expect(tip).toContainText(excerpt);
    await page.mouse.move(0,0);
    await expect(tip).toHaveCount(0);
    await chip.focus();
    await expect(tip).toContainText(reason);
    await expect(tip).toBeInViewport({ratio:1});
    expect(await page.getByRole('article').boundingBox()).toEqual(bounds);
    await chip.blur();
  }
  await page.keyboard.press('m');
  await expect(page.getByRole('button',{name:'I built a reporting tool.'})).toBeVisible();
  await page.getByLabel('Your answer').pressSequentially('many jobs');
  await expect(page.getByLabel('Your answer')).toHaveValue('many jobs');
  await expect(page.getByRole('button',{name:'Save',exact:true})).toBeEnabled();
  await expect(page.getByRole('button',{name:'Review answers'})).toHaveCount(0);
  await expect(page.getByRole('link',{name:/Answer across jobs/})).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByLabel('Your answer')).toHaveCount(1);
  const back = page.getByRole('button',{name:/Back to job/});
  await back.click();
  await expect(page.getByRole('article')).toBeFocused();
  for (const key of ['a','j']) {
    await page.keyboard.press(key);
    await expect(back).toContainText('Esc');
    await back.click();
    await expect(page.getByRole('region',{name:'Required'})).toBeVisible();
  }
  await page.keyboard.press('j');
  await expect(page.getByRole('region',{name:'Job posting'})).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('region',{name:'Job posting'})).toHaveCount(0);
  await page.getByRole('button',{name:'Skip with reason',exact:true}).click();
  await page.getByRole('button',{name:'Salary',exact:true}).click();
  await page.getByRole('button',{name:'Confirm skip',exact:true}).click();
  await expect.poll(() => decisions).toEqual([expect.objectContaining({action:'reject',note:'Salary'})]);
});

test('live approval shows review drafts even when the cover letter opened first', async ({ page }) => {
  const card: Card = {
    finder_id:9, version:1, status:'ready', reason:'', letter:'Dear team', letter_needs_review:true,
    job:{company:'Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/9'},
    form:{fields:[{id:'why',label:'Why this role?',type:'textarea',required:true,options:[]}]},
    answers:{why:{source:'model draft',value:'I build scheduling tools.',needs_review:true,reason:'From résumé'}},
    review_question_ids:['why'],
  };
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:true}}));
  const decisions: unknown[] = [];
  await page.route('**/api/apply-deck/9/decision', r => {
    decisions.push(r.request().postDataJSON());
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByRole('article')).toBeVisible();
  await page.keyboard.press('e');
  await expect(page.getByLabel('Cover letter',{exact:true})).toHaveValue('Dear team');
  const yes = page.getByRole('button',{name:'Yes — Apply', exact:true});
  await yes.click();
  await expect(page.getByLabel('Why this role?')).toHaveValue('I build scheduling tools.');
  expect(decisions).toEqual([]);
  await yes.click();
  await expect.poll(() => decisions).toEqual([expect.objectContaining({action:'accept',reviewed_answers:{why:'I build scheduling tools.'}})]);
});

test('slim deck preserves posting order and position after No and Yes, including unscored jobs', async ({page}) => {
  const cards = [40, 0, null, 90].map((score, i) => ({
    finder_id: i + 1, version: 1, has_form: true, status: 'ready',
    job: {company: 'Studio', title: 'Job ' + (i + 1), ats: 'lever', overall:score, web_fill_supported:true,
      posted_at: i === 3 ? '2026-12-12' : '2026-12-13'},
  }));
  let reads = 0;
  await page.route('**/api/apply-deck', route => {
    reads++;
    return route.fulfill({json:{cards, version:'v1', counts:{}, cost_usd:0, submit_enabled:false}});
  });
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:'v1'}}));
  await page.route('**/api/apply-deck/*/detail', route => {
    const card = cards.find(c => route.request().url().endsWith('/' + c.finder_id + '/detail'));
    return route.fulfill({json:{...card, form:{fields:[]}, answers:{}}});
  });
  await page.route('**/api/apply-deck/*/decision', route => {
    const id = Number(route.request().url().split('/').at(-2));
    expect(route.request().postDataJSON()).toMatchObject({action:id === 2 ? 'reject' : 'accept', live:false});
    cards.splice(cards.findIndex(c => c.finder_id === id), 1);
    return route.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.locator('article h1')).toHaveText('Job 1');
  await page.waitForResponse('**/api/apply-deck/version');
  await page.getByRole('button',{name:'Next card'}).click();
  await expect(page.locator('article h1')).toHaveText('Job 2');
  expect(reads).toBe(1);
  for (const [key,title] of [['n','Job 3'],['y','Job 4']]) {
    await page.keyboard.press(key);
    await expect(page.locator('article h1')).toHaveText(title);
    if (key === 'n') await expect(page.getByText('Unscored', {exact:true})).toBeVisible();
    await expect(page.locator('.graphite-queue')).toContainText('2 of');
  }
});

test('newly prepared jobs can take the first position before review starts', async ({page}) => {
  const older: Card = {finder_id:1, version:1, status:'ready', reason:'',
    job:{company:'Studio', title:'Older job', location:'Remote', url:'https://jobs.lever.co/studio/1'},
    form:{fields:[{id:'city', type:'text', label:'City', required:false, options:[]}]}, review_question_ids:['city']};
  const fresh = {...older, finder_id:2, job:{...older.job, title:'Fresh job'}};
  const newest = {...older, finder_id:3, job:{...older.job, title:'Newest job'}};
  const cards = [older];
  await page.route('**/api/apply-deck', route => route.fulfill({json:{cards, version:String(cards.length),
    counts:{preparing:cards.length < 3 ? 1 : 0}, cost_usd:0, submit_enabled:false}}));
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:String(cards.length)}}));
  await page.goto('/apply');
  const card = page.getByRole('article');
  await expect(card.getByRole('heading', {name:'Older job'})).toBeVisible();
  cards.unshift(fresh);
  await expect(card.getByRole('heading', {name:'Fresh job'})).toBeVisible();
  await card.getByRole('button', {name:'Application answers', exact:true}).click();
  await card.getByRole('textbox', {name:'City'}).fill('Chicago');
  cards.unshift(newest);
  await expect(page.getByRole('button', {name:'All (3)'})).toBeVisible();
  await expect(card.getByRole('heading', {name:'Fresh job'})).toBeVisible();
  await expect(card.getByRole('textbox', {name:'City'})).toHaveValue('Chicago');
});

test('job review enables Yes when background preparation finishes', async ({page}) => {
  const card: Card = {finder_id: 5, version: 1, status: 'ready', reason: '', draft_pending: true,
    job: {company: 'Studio', title: 'Engineer', location: 'Remote', url: 'https://jobs.lever.co/studio/5'},
    form: {fields: [{id:'why', type:'textarea', label:'Why us?', required:false, options:[]}]}};
  let drafts = 0;
  let decisions = 0;
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, version:String(card.version),
    cost_usd:0, unprepared:0, submit_enabled:false}}));
  await page.route('**/api/apply-deck/version', r => r.fulfill({json:{version:String(card.version)}}));
  await page.route('**/api/apply-deck/5/decision', r => {
    decisions++;
    return r.fulfill({json:{}});
  });
  await page.route('**/api/apply-deck/5/draft-answers', r => {
    drafts++;
    return r.fulfill({json:{status:'queued'}});
  });
  await page.goto('/apply');
  await expect(page.getByText('Preparing application answers…', {exact:true})).toBeVisible();
  await expect(page.getByRole('button', {name:/draft answers/i})).toHaveCount(0);
  const yes = page.getByRole('button', {name:'Yes', exact:true});
  await expect(yes).toBeDisabled();
  await expect(page.getByRole('button', {name:'No', exact:true})).toBeEnabled();
  await expect.poll(() => drafts).toBe(1);
  await page.keyboard.press('y');
  expect(decisions).toBe(0);
  card.draft_pending = false;
  card.version++;
  await expect(yes).toBeEnabled();
  await yes.click();
  await expect.poll(() => decisions).toBe(1);
  expect(drafts).toBe(1);
});

test('the review page shows the approved form as it fills', async ({page}) => {
  const approved: Card = {finder_id:1, version:1, status:'ready', reason:'',
    job:{company:'First Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/1', ats:'lever', web_fill_supported:true},
    form:{fields:[{id:'city', type:'text', label:'City', required:false, options:[]}]}};
  const next = {...approved, finder_id:2, job:{...approved.job, company:'Next Studio'}};
  let version = 1;
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    cards:version === 1 ? [approved,next] : [next], pipeline:[approved,next], version:String(version),
    counts:{filling:version === 2 ? 1 : 0}, cost_usd:0, submit_enabled:false,
  }}));
  await page.route('**/api/apply-deck/version', r => r.fulfill({json:{version:String(version)}}));
  await page.route('**/api/apply-deck/1/decision', r => {
    expect(r.request().postDataJSON()).toMatchObject({action:'accept',live:false});
    approved.status = 'filling';
    version = 2;
    return r.fulfill({json:{status:'filling'}});
  });
  await page.goto('/apply');
  await page.getByRole('button',{name:'Yes',exact:true}).click();
  const progress = page.getByRole('region',{name:'Last approved application'});
  await expect(progress).toContainText('Filling the application');
  await expect(page.getByRole('article')).toContainText('Next Studio');
  expect(page.url()).toContain('/apply');
  approved.status = 'dry_run_filled';
  approved.screenshot = '/apply-deck/1/screenshot';
  version = 3;
  await expect(progress).toContainText('Filled, not submitted');
  await expect(progress.getByRole('link',{name:'View filled form'})).toHaveAttribute('href','/api/apply-deck/1/screenshot');
  await expect(progress).toContainText('First Studio');
});

test('editing the weekly target explains that it removes the interview’s daily limit', async ({page}) => {
  const weekly: {limit:number; revision:number; daily_limit?:number} = {limit:70, revision:3, daily_limit:10};
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:'a'}}));
  await page.route('**/api/apply-deck', route => route.fulfill({json:{
    cards:[], counts:{}, unprepared:0, cost_usd:0, submit_enabled:false, version:'a',
    weekly:{...weekly, monday:'2026-12-07', found:1, picked:1},
  }}));
  await page.route('**/api/apply-deck/weekly-target', route => {
    delete weekly.daily_limit;
    weekly.limit = 100;
    weekly.revision++;
    return route.fulfill({json:weekly});
  });
  await page.goto('/apply');
  await expect(page.getByText('10 per day')).toBeVisible();
  await page.getByRole('button', {name:'Edit weekly target'}).click();
  await expect(page.getByText(/removes the daily limit/)).toBeVisible();
  await page.getByRole('spinbutton', {name:'Weekly target'}).fill('100');
  await page.getByRole('button', {name:'Save', exact:true}).click();
  await expect(page.getByText(/1 of 100 picked/)).toBeVisible();
  await expect(page.getByText(/10 per day/)).toHaveCount(0);
});

for (const width of [1280, 390]) {
  test(`weekly target preserves picks, handles failed saves and fits at ${width}px`, async ({page}) => {
    await page.setViewportSize({width, height: 844});
    const weekly = {monday:'2026-12-07', found:1104, picked:1081, limit:100, revision:7};
    let attempts = 0;
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:'a'}}));
    await page.route('**/api/apply-deck', route => route.fulfill({json:{
      cards:[], counts:{}, unprepared:23, cost_usd:0, submit_enabled:false, weekly, version:'a',
    }}));
    await page.route('**/api/apply-deck/weekly-target', async route => {
      expect(route.request().method()).toBe('PUT');
      expect(route.request().postDataJSON()).toEqual({limit:5, revision:7});
      if (++attempts === 1) return route.fulfill({status:500, json:{}});
      await pending;
      weekly.limit = 5;
      weekly.revision++;
      weekly.picked++;
      return route.fulfill({json:{limit:5, revision:weekly.revision}});
    });
    async function fits() {
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    await page.goto('/apply');
    const edit = page.getByRole('button', {name:'Edit weekly target'});
    const input = page.getByRole('spinbutton', {name:'Weekly target', exact:true});
    const save = page.getByRole('button', {name:'Save', exact:true});
    const cancel = page.getByRole('button', {name:'Cancel', exact:true});
    await expect(page.getByText('1104 found · 1081 of 100 picked this week')).toBeVisible();
    await fits();
    await edit.click();
    await expect(input).toHaveAttribute('inputmode', 'numeric');
    await input.fill('0');
    await save.click();
    await expect(page.locator('.weekly-target').getByRole('alert')).toContainText('positive whole number');
    await cancel.click();
    await edit.click();
    await expect(input).toHaveValue('100');
    await input.fill('5');
    await save.click();
    await expect(page.locator('.weekly-target').getByRole('alert')).toContainText('Could not save');
    await fits();
    await save.click();
    await expect(input).toBeDisabled();
    await expect(cancel).toBeDisabled();
    await expect(page.getByRole('button', {name:/Saving/})).toBeDisabled();
    await fits();
    release();
    const result = page.getByText('1104 found · 1082 of 5 picked this week');
    await expect(result).toBeVisible();
    await page.reload();
    await expect(result).toBeVisible();
    expect(attempts).toBe(2);
  });
}

test('weekly target rejects a stale tab after polling and requires reopening to retry', async ({page, context}) => {
  const second = await context.newPage();
  const weekly = {monday:'2026-12-07', found:4, picked:0, limit:100, revision:0};
  const writes: unknown[] = [];
  await context.route('**/api/apply-deck/version', route =>
    route.fulfill({json:{version:String(weekly.revision)}}));
  await context.route('**/api/apply-deck', route => route.fulfill({json:{
    cards:[], counts:{}, unprepared:4, cost_usd:0, submit_enabled:false, weekly, version:String(weekly.revision),
  }}));
  await context.route('**/api/apply-deck/weekly-target', route => {
    const body = route.request().postDataJSON();
    writes.push(body);
    if (body.revision !== weekly.revision) return route.fulfill({status:409, json:{detail:'Target changed'}});
    weekly.limit = body.limit;
    weekly.revision++;
    return route.fulfill({json:{limit:weekly.limit, revision:weekly.revision}});
  });
  await second.route('**/api/apply-deck/missing-facts*', r => r.fulfill({json:{facts:[]}}));
  await second.route('**/api/applications/history', r => r.fulfill({json:{applications:[]}}));
  await second.route('**/api/apply-deck/intake', r => r.fulfill({json:{answers:[], template:''}}));

  for (const tab of [page, second]) {
    await tab.goto('/apply');
    await tab.getByRole('button', {name:'Edit weekly target'}).click();
    await expect(tab.getByRole('spinbutton', {name:'Weekly target'})).toHaveValue('100');
  }
  const input = second.getByRole('spinbutton', {name:'Weekly target'});
  const save = second.getByRole('button', {name:'Save', exact:true});
  const edit = second.getByRole('button', {name:'Edit weekly target'});
  await input.fill('4');
  await page.getByRole('spinbutton', {name:'Weekly target'}).fill('1');
  await page.getByRole('button', {name:'Save', exact:true}).click();
  await expect(second.getByText('4 found · 0 of 1 picked this week')).toBeVisible();
  await expect(input).toHaveValue('4');
  const refreshed = second.waitForResponse(response => response.url().endsWith('/api/apply-deck'));
  await save.click();
  await expect(second.locator('.weekly-target').getByRole('alert')).toContainText(/changed.*reopen/i);
  await refreshed;
  await expect(input).toHaveCount(0);
  await expect(edit).toBeFocused();
  expect(writes).toEqual([{limit:1, revision:0}, {limit:4, revision:0}]);
  expect(weekly.limit).toBe(1);
  await edit.click();
  await expect(input).toHaveValue('1');
  await input.fill('4');
  await save.click();
  await expect(second.getByText('4 found · 0 of 4 picked this week')).toBeVisible();
  expect(writes[2]).toEqual({limit:4, revision:1});
  await page.reload();
  await expect(page.getByText('4 found · 0 of 4 picked this week')).toBeVisible();
});
