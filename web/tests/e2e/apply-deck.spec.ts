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
  const refill = {id:'refill', status:'running', pool_count:2, target_count:6};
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
  await expect(page.getByRole('button', {name:'Review tools'})).toHaveCount(0);
  await page.getByRole('button', {name: 'No', exact: true}).click();
  await expect(page.getByRole('button', {name:'Bad fit'})).toBeVisible();
  await page.keyboard.press('n');
  await expect(posting.getByRole('heading', {name: 'Designer'})).toBeVisible();
  await page.getByRole('button', {name: 'Next card'}).click();
  await expect(posting.getByRole('heading', {name: 'Data Analyst II'})).toBeVisible();
  await page.keyboard.press('j');
  await expect(posting).toContainText('77 points · Overall 79/100');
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
  await page.getByRole('button', {name: 'No'}).click();
  const decision = page.waitForRequest('**/api/apply-deck/5/decision');
  await page.getByRole('button', {name: 'Too senior', exact: true}).click();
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
  const reason = 'Complete the security check in the browser window. We’ll continue automatically.';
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
  const alert = page.getByRole('alert').filter({hasText:'Security check needed'});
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
  await page.getByRole('button',{name:'Needs you (0)'}).click();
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
  await page.getByRole('button',{name:'Needs you (2)'}).click();
  await expect(page.getByText('1 of 2')).toBeInViewport();
  await expect(page.getByRole('article')).toContainText('Role 2');
  await page.getByRole('button',{name:'Next card'}).click();
  await expect(page.getByRole('article')).toContainText('Role 3');
  for (const remaining of [1,0]) {
    await page.getByRole('button',{name:'Application answers',exact:true}).click();
    await page.getByRole('article').getByLabel('City').fill('Chicago');
    await page.getByRole('button',{name:'Save edits'}).click();
    await expect(page.getByRole('button',{name:`Needs you (${remaining})`})).toHaveAttribute('aria-pressed','true');
  }
  await expect(page.getByRole('heading',{name:'No open questions.'})).toBeVisible();
  await expect(page.getByRole('button',{name:'Ready (3)'})).toBeVisible();
  await page.goto('/apply/activity');
  await page.getByRole('row').filter({hasText:'Role 2'}).getByRole('button',{name:'Open review card'}).click();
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
  await expect(page.getByRole('button',{name:'Yes — Dry run',exact:true})).toHaveCount(0);
  await expect(page.getByRole('alert').filter({hasText:'Verification required'})).toContainText(reason);
  card.status = 'filling';
  card.reason = '';
  await expect(page.getByRole('alert').filter({hasText:'Verification required'})).toHaveCount(0);
  await page.goto('/apply/activity');
  await expect(page.getByRole('row', {name:/Example Instruments.*Fixture Engineer.*Workday.*Approved · fill in progress/})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Submitted (0)', exact:true})).toBeVisible();
});

test('public Workday cards explain why dry runs are unavailable', async ({page}) => {
  const card: Card = {finder_id: 1, version: 1, status: 'ready', reason: '',
    job: {company: 'Example Instruments', title: 'Engineer', ats: 'workday', location: 'Remote',
      url: 'https://example.wd42.myworkdayjobs.com/Careers/job/Engineer_J42'}, form: {fields: []}};
  await page.route('**/api/apply-deck', route => route.fulfill({json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  }}));
  await page.goto('/apply');
  await expect(page.getByRole('button', {name: 'Dry run unavailable'})).toBeDisabled();
  await page.getByRole('button', {name: 'Application answers', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'This Workday form requires a live application'})).toBeVisible();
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
  await expect(page.getByRole('button',{name:'Yes — Apply'})).toBeVisible();
  await expect(page.getByText('Workday questions open after Yes')).toBeVisible();
  await page.getByRole('button',{name:'Yes — Apply',exact:true}).click();
  await expect(page.locator('article')).toContainText('Second role');
  await page.getByRole('button',{name:'No',exact:true}).click();
  await expect(page.getByRole('button', {name:'Bad fit'})).toBeVisible();
  await page.keyboard.press('n');
  await expect(page.getByText('Your application tab is open.',{exact:false})).toBeVisible();
  await page.getByRole('button',{name:'Answer later'}).click();
  await page.getByRole('button',{name:'Application answers',exact:true}).click();
  await page.getByRole('textbox',{name:'Which certificate?'}).fill('Fixture certificate');
  await page.getByRole('button',{name:'Continue application'}).click();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.goto('/apply/activity');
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
  await expect(page.getByRole('button',{name:'Yes — Dry run',exact:true})).toBeDisabled();
  await expect(proposal.getByRole('heading',{name:'Travel availability'})).toBeVisible();
  await expect(proposal.getByText('Location is unknown.')).toBeVisible();
  await expect(proposal.getByText(/Needs your answer: Check the trip frequency/)).toBeVisible();
  await expect(proposal.getByRole('textbox', {name:'Travel availability', exact:true})).toBeEmpty();
  await page.keyboard.press('e');
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toBeFocused();
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toHaveValue('Original letter');
  await proposal.getByRole('textbox', {name:'Cover letter', exact:true}).fill('Reviewed letter');
  await proposal.getByRole('button',{name:'Back to questions'}).click();
  await proposal.getByRole('textbox', {name:'City', exact:true}).fill('Sample City');
  await expect(page.getByRole('meter')).toHaveCount(0);
  await page.getByRole('button',{name:'Yes — Dry run',exact:true}).click();
  await expect(page.getByRole('heading',{name:'Engineer'})).toBeVisible();
  await expect(page.getByText('1 of 1')).toBeInViewport();
  await expect(proposal.getByRole('textbox', {name:'Cover letter', exact:true})).toHaveCount(0);
  await page.getByRole('button',{name:'No',exact:true}).click();
  await expect(page.getByRole('button', {name:'Bad fit'})).toBeVisible();
  await page.keyboard.press('n');
  await page.keyboard.press('n');
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await expect(page.getByText('Review complete', {exact:true})).toBeVisible();
  expect(note).toBe('');
  await page.goto('/apply/activity');
  await expect(page.getByText(/Filled, not submitted/)).toBeVisible();
  await page.locator('summary').filter({hasText:'Example Studio · Consultant'}).click();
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

test('Apply approves flagged drafts and leaves unproven eligibility choices blank', async ({page}) => {
  const card: Card = {
    finder_id:9, version:3, status:'needs_you', reason:'',
    job:{company:'Studio', title:'Engineer', location:'Remote', url:'https://careers.example.org/jobs/9', web_fill_supported:true},
    form:{fields:[
      {id:'visa', label:'Visa status', type:'single_select', required:true, options:[{value:'h1',label:'H-1B'}]},
      {id:'why', label:'Why this role?', type:'textarea', required:true, options:[]},
    ]},
    answers:{
      visa:{source:'', value:null, needs_review:true, reason:''},
      why:{source:'review draft', value:'I build tools.', needs_review:true, reason:''},
    },
    eligibility_handoffs:['visa'], review_question_ids:['visa','why'], review_snapshot:'original',
  };
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, submit_enabled:true}}));
  const decisions: unknown[] = [];
  await page.route('**/api/apply-deck/9/decision', r => {
    decisions.push(r.request().postDataJSON());
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  const notice = page.getByText(/We left eligibility choices blank/);
  await expect(notice).toBeVisible();
  await page.getByRole('button', {name:'Needs review · 2'}).click();
  const visa = page.getByLabel('Visa status');
  await expect(visa).toHaveValue('');
  await expect(page.getByText('Eligibility · Needs review')).toBeVisible();
  await visa.selectOption('h1');
  await expect(notice).toBeHidden();
  await visa.selectOption('');
  await expect(notice).toBeVisible();
  const why = page.getByLabel('Why this role?');
  const apply = page.getByRole('button', {name:'Yes — Apply', exact:true});
  await why.fill('');
  await expect(apply).toBeDisabled();
  await why.fill('I build tools.');
  await apply.click();
  await expect.poll(() => decisions).toEqual([expect.objectContaining({
    action:'accept', anyway:false, reviewed_snapshot:'original', reviewed_answers:{visa:null, why:'I build tools.'},
  })]);
});

test('all clearance choices are visible and only selected options are saved', async ({page}) => {
  const labels = ['Top Secret SCI with Polygraph', 'Top Secret SCI', 'Top Secret', 'Secret',
    'Confidential', 'Public Trust', 'Expired', 'Never held a clearance'];
  const warning = 'Possible dealbreaker. This job requires an active clearance.';
  const card: Card = {finder_id:1, version:1, status:'needs_you', reason:'', flags:[warning],
    job:{company:'Example Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/1'},
    form:{fields:[{id:'level', type:'multi_select', label:'Security clearance', required:true,
      options:labels.map((label, index) => ({label, value:String(index)}))}]},
    review_question_ids:['level']};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, submit_enabled:false}}));
  await page.route('**/api/apply-deck/1/decision', r => r.fulfill({json:{}}));
  await page.goto('/apply');
  await expect(page.getByText(warning)).toBeVisible();
  await expect(page.getByText('Needs review. The employer requires an answer to “Security clearance”.')).toBeVisible();
  await page.getByRole('button', {name:'Yes — Dry run', exact:true}).click();
  const choices = page.getByRole('group', {name:'Security clearance'});
  await expect(choices.getByRole('checkbox')).toHaveCount(labels.length);
  await expect(choices.getByRole('checkbox', {checked:true})).toHaveCount(0);
  for (const label of labels) await expect(choices.getByLabel(label, {exact:true})).toBeInViewport();
  await choices.getByLabel('Secret', {exact:true}).check();
  await choices.getByLabel('Never held a clearance').check();
  await expect(choices.getByRole('checkbox', {checked:true})).toHaveCount(2);
  await choices.getByLabel('Secret', {exact:true}).uncheck();
  const decision = page.waitForRequest('**/api/apply-deck/1/decision');
  await page.getByRole('button', {name:'Save edits'}).click();
  expect((await decision).postDataJSON()).toMatchObject({action:'save', edits:{level:['7']}});
});

test('review distinguishes editable draft choices from standing rules', async ({page}) => {
  const card: Card = {finder_id:1, version:1, status:'ready', reason:'',
    job:{company:'Example Studio', title:'Engineer', location:'Remote',
      url:'https://job-boards.greenhouse.io/example/jobs/1'},
    form:{fields:[
      {id:'skill', type:'boolean', label:'Have you used Rust?', required:true, options:[]},
      {id:'travel', type:'boolean', label:'Willing to travel?', required:true, options:[]},
    ]},
    answers:{
      skill:{value:'No', source:'review draft', reason:'Your profile does not mention Rust.', needs_review:true,
        evidence:[{quote:'Python and SQL', source_kind:'resume'}]},
      travel:{value:'Yes', source:'standing rule', reason:'You accept travel.', needs_review:false},
    },
    review_question_ids:['skill','travel'],
  };
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.goto('/apply');
  await page.getByRole('button', {name:/Needs review · 1/}).click();
  await expect(page.getByText('Draft · Needs review')).toBeVisible();
  await expect(page.getByText('Your profile does not mention Rust.')).toBeVisible();
  await expect(page.getByText('Standing rule')).toHaveCount(0);
  await page.getByRole('button', {name:/Application answers/}).click();
  await expect(page.getByText('Standing rule')).toBeVisible();
  await page.getByText('Draft · Needs review').click();
  await expect(page.getByText('Python and SQL')).toBeVisible();
  await page.getByLabel('Have you used Rust?').selectOption('Yes');
  await expect(page.getByText('Your profile does not mention Rust.')).toBeHidden();
  await expect(page.getByText('Your edit')).toBeVisible();
  await expect(page.getByRole('button', {name:'Save edits'})).toBeVisible();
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
  await page.getByRole('button', {name:/Needs review · 2/}).click();
  await expect(proposal.getByText('Review draft')).toHaveCount(2);
  const responses = proposal.getByRole('textbox', {name:'Why this company?'});
  await expect(responses).toHaveValue('I built a reporting tool.');
  await expect(responses).toBeInViewport();
  await expect(proposal.getByLabel('First Name')).toHaveCount(0);
  await expect(proposal.getByLabel('Resume/CV')).toHaveCount(0);
  const requirements = proposal.getByRole('combobox', {name:'Can you meet all role requirements?'});
  await expect(requirements).toHaveValue('Yes');
  await expect(requirements).toBeInViewport();
  await requirements.selectOption('No');
  await expect(proposal.getByText('Review draft')).toHaveCount(1);
  await expect(page.getByRole('button', {name:/Needs review · 1/})).toBeVisible();
  await expect(proposal.getByText('Your edit')).toBeVisible();
  const agreement = proposal.getByRole('link', {name:'applicant agreement'});
  await expect(agreement).toBeVisible();
  await expect(agreement).toHaveAttribute('href', 'https://example.org/agreement.pdf');
  await expect(agreement).toHaveAttribute('rel', 'noopener noreferrer');
  expect(await proposal.locator('.graphite-instructions p').innerText()).toContain(
    'Read the applicant agreement.\nCheck the terms & conditions.');
  await expect(proposal.getByRole('link', {name:'Invalid link'})).toHaveCount(0);
  await expect(page.getByRole('button', {name:'Next question'})).toHaveCount(0);
  const cardBox = await page.locator('.graphite-card').boundingBox();
  const footer = await page.locator('.graphite-decision').boundingBox();
  expect(footer!.y + footer!.height).toBeLessThanOrEqual(page.viewportSize()!.height);
  expect(cardBox!.width).toBe(1200);
  const heading = await page.locator(".dossier-heading").boundingBox();
  expect((await proposal.boundingBox())!.x).toBeGreaterThanOrEqual(heading!.x + heading!.width);
  expect(await page.evaluate(() => document.documentElement.scrollHeight)).toBe(900);
});

test('review activity follows a security check and explains older failures', async ({page}) => {
  const job = {title:'Engineer', company:'Sample Studio', ats:'workday'};
  let status = 'captcha_pending';
  await page.route(/\/api\/apply-deck(?:\?|$)/, route => route.fulfill({json:{cards:[], pipeline:[
    {id:'pending', status, job},
    {id:'older', status:'needs_manual', job, reason:'Workday requires a CAPTCHA. Retry with CAREER_WORKDAY_XVFB=1.'},
  ]}}));
  await page.goto('/apply/activity');
  await expect(page.getByText(/Security check needed/)).toBeVisible();
  await page.getByRole('row').filter({hasText:/Security check incomplete/}).locator('summary').click();
  await expect(page.getByText(/receipt before trying again/)).toBeVisible();
  await expect(page.getByText(/CAREER_/)).toHaveCount(0);
  status = 'submitted';
  await expect(page.getByRole('heading', {name:'Submitted (1)'})).toBeVisible();
  await expect(page.getByText(/Security check needed/)).toHaveCount(0);
});

test('review activity separates dry runs, unconfirmed attempts and confirmed submissions', async ({page}) => {
  let submitted = false;
  const uncertain = {id:'uncertain', status:'submission_unconfirmed',
    job:{title:'Analyst', company:'Other Studio', url:'https://jobs.ashbyhq.com/example/1', ats:'ashby'}};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[], pipeline:[
    {id:'demo',status:'dry_run_filled',job:{title:'Analyst',company:'Example Studio',ats:'lever'},
      screenshot:'/apply-deck/1/screenshot'},
    {id:'second',status:submitted ? 'submitted' : 'filling',job:{title:'Engineer',company:'Sample Studio',ats:'ashby'}},
    uncertain,
  ]}}));
  await page.goto('/apply/activity');
  await expect(page.getByRole('heading', {name:'Fill in progress (1)'})).toBeVisible();
  await expect(page.getByRole('heading', {name:'Submission unconfirmed (1)'})).toBeVisible();
  const unconfirmed = page.getByRole('row', {name:/Other Studio.*Analyst.*Ashby.*Possibly submitted/});
  await unconfirmed.locator('summary').click();
  await expect(unconfirmed).toContainText('Check for an employer receipt before applying again.');
  await expect(unconfirmed.getByRole('link')).toHaveCount(0);
  submitted = true;
  await expect(page.getByRole('heading',{name:'Submitted (1)'})).toBeVisible();
  await expect(page.getByRole('row', {name:/Example Studio.*Analyst.*Lever.*Filled, not submitted/})).toBeVisible();
  await expect(page.getByRole('link',{name:'Screenshot'})).toHaveAttribute('href','/api/apply-deck/1/screenshot');
  await expect(page.getByRole('row',{name:/Sample Studio.*Engineer.*Ashby.*Submitted/})).toBeVisible();
});

test('copy a manual iCIMS proposal without submitting', async ({page, context}) => {
  const card = {finder_id:5, status:'unsupported', reason:'Manual', job:{company:'Manual Studio', title:'Engineer',
    location:'Chicago', ats:'icims', url:'https://manual.icims.com/jobs/42'}};
  await page.route(/\/api\/apply-deck(?:\?|$)/, r => r.fulfill({json:{cards:[card], pipeline:[card], counts:{},
    cost_usd:0, unprepared:0, submit_enabled:false}}));
  await page.route('**/api/apply-deck/5/manual-materials', r => r.fulfill({json:{
    letter:'Hello Manual Studio', answers:{Email:'changed@example.invalid'},
  }}));
  await context.grantPermissions(['clipboard-read', 'clipboard-write']);
  await page.goto('/apply');
  await page.getByRole('link', {name:/1 for manual review/}).click();
  const row = page.getByRole('row', {name:/Manual Studio.*Engineer.*iCIMS.*Needs attention/});
  await expect(row).toContainText('Open the posting on iCIMS and complete the form manually.');
  await expect(row.getByRole('link',{name:'Apply on the company site'})).toHaveAttribute('href', card.job.url);
  await expect(page.getByRole('heading',{name:'Submitted (0)',exact:true})).toBeVisible();
  await row.locator('summary').click();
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

test('a blocked generic form links directly to the employer before and after review', async ({page}) => {
  const card: Card = {finder_id:8, version:1, status:'needs_you', reason:'',
    job:{company:'Manual Studio', title:'Engineer', location:'Remote', url:'https://freehire.me/jobs/1',
      employer_url:'https://careers.example.org/job/1', web_fill_supported:true},
    form:{fields:[{id:'city', label:'City', type:'text', required:true, options:[]}]}, review_question_ids:['city']};
  await page.route('**/api/apply-deck', route => route.fulfill({json:{
    cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.route('**/api/apply-deck/8/decision', route => {
    expect(route.request().postDataJSON()).toMatchObject({action:'accept',live:false});
    card.status = 'needs_manual';
    card.reason = 'Sign in to continue.';
    card.screenshot = '/apply-deck/8/screenshot';
    return route.fulfill({json:{status:card.status}});
  });
  await page.goto('/apply');
  const action = {name:'Apply on the company site'};
  await expect(page.getByRole('article').getByRole('link', action)).toHaveAttribute('href',card.job.employer_url!);
  await page.getByRole('button',{name:'Application answers',exact:true}).click();
  await page.getByRole('textbox',{name:'City'}).fill('Chicago');
  await page.getByRole('button',{name:'Yes — Dry run',exact:true}).click();
  const progress = page.getByRole('region',{name:'Last approved application'});
  await expect(progress).toContainText('Sign in to continue.');
  await expect(progress.getByRole('link',action)).toHaveAttribute('href',card.job.employer_url!);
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
      expect(body.note).toBe('Location');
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
  await page.getByRole('button', {name:'No'}).click();
  await page.getByRole('button', {name:'Location', exact:true}).click();
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.goto('/apply/activity');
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
  let saved!: () => void;
  const saving = new Promise<void>(resolve => { saved = resolve; });
  const decisions:string[] = [];
  await page.route('**/api/apply-deck/*/decision', async r => {
    const id = Number(r.request().url().split('/').at(-2));
    const body = r.request().postDataJSON();
    decisions.push(id + '/' + body.action);
    if (id === 2) await saving;
    expect(body.live).toBe(false);
    cards.find(c => c.finder_id === id)!.status = body.action === 'accept' ? 'filling' : 'rejected_by_user';
    return r.fulfill({json:{status:'ok'}});
  });
  await page.route('**/api/applications/history', r => r.fulfill({json:{applications:[]}}));
  await page.goto('/apply');
  await expect(page.getByRole('heading', {name:'No jobs to review.'})).toBeVisible();
  await expect(page.getByText('An old job')).toHaveCount(0);
  await expect(page.getByRole('meter')).toHaveCount(0);
  const yes = page.getByRole('button', {name:'Yes — Dry run', exact:true});
  await expect(yes).toHaveCount(0);
  releasePrep();
  await expect(page.getByText('Preparing your applications…')).toBeVisible();
  await expect(yes).toHaveCount(0);
  const find = page.getByRole('button', {name:'Find with saved criteria'});
  await Promise.all([page.waitForResponse('**/api/apply-deck'), find.click()]);
  await expect(find).toBeDisabled();
  await expect(page.getByText('Searching with your saved criteria… · 72 of 100 found')).toBeVisible();
  searchStatus = 'completed';
  cards.splice(0, 1, first, makeCard(2,'Engineer'), makeCard(3,'Analyst'));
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
  await expect(page.getByRole('button', {name:'No', exact:true})).toHaveAttribute('aria-expanded', 'false');
  saved();
  await expect(page.locator('.graphite-deck')).toHaveAttribute('aria-busy', 'false');
  await page.keyboard.press('n');
  await page.keyboard.press('n');
  await expect(page.getByRole('heading',{name:'No jobs to review.'})).toBeVisible();
  await page.goto('/apply/activity');
  await expect(page.getByRole('heading',{name:'Skipped (1)'})).toBeVisible();
  expect(decisions).toEqual(['1/accept','2/accept','3/reject']);
  await expect(page.getByRole('heading',{name:'Submitted (0)'})).toBeVisible();
  const pipeline = page.getByRole('region', {name:'Application pipeline'});
  const theme = () => pipeline.evaluate(el => getComputedStyle(el).getPropertyValue('--color-bg').trim().toLowerCase());
  await expect(page.getByRole('heading',{name:'Fill in progress (2)'})).toBeVisible();
  await expect(page).toHaveURL(/\/apply\/activity$/);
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
  await page.goto('/apply/activity');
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
      duplicate_company:true, company_history_tags:['You’ve applied to this company 2 times'],
      brief:'Build client applications.', score:88, rank_score:80, required_skills:[{label:'SQL',status:'matched', evidence:'Write SQL queries.',reason:'SQL on résumé.'}, {label:'Python',status:'gap',evidence:'Use Python.',reason:'Missing Python experience.'}],
      preferred_skills:[{label:'Design',status:'neutral',evidence:'Design is a plus.',reason:'No verified design work.'},
        {label:'Git',status:'matched',evidence:'Know Git.',reason:'Git on résumé.'}]},
    form:{fields:[{id:'story', label:'Describe a project', type:'textarea', required:true, options:[]}]},
    review_question_ids:['story']};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, cost_usd:0, unprepared:0}}));
  const decisions: unknown[] = [];
  await page.route('**/api/apply-deck/8/decision', r => {
    decisions.push(r.request().postDataJSON());
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByText('88%', {exact:true})).toBeVisible();
  await expect(page.getByText('You’ve applied to this company 2 times')).toHaveCSS('background-color', 'rgb(255, 206, 102)');
  const chips = page.locator('article [aria-describedby]');
  for (const skill of ['SQL', 'Git']) {
    await expect(chips.filter({hasText:skill})).toHaveCSS('color', 'rgb(130, 227, 168)');
  }
  await expect(chips.filter({hasText:'Python'})).toHaveCSS('border-style', 'dashed');
  for (const name of ['Needs you (1)', 'Needs review · 1']) {
    await expect(page.getByRole('button', {name})).toHaveCSS('color', 'rgb(255, 171, 92)');
  }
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
    const chip = chips.filter({hasText:label}).first();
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
  await page.getByLabel('Describe a project').pressSequentially('many jobs');
  await expect(page.getByLabel('Describe a project')).toHaveValue('many jobs');
  await expect(page.getByRole('button',{name:'Save edits',exact:true})).toBeEnabled();
  await page.keyboard.press('Escape');
  await expect(page.getByLabel('Describe a project')).toHaveCount(1);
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
  await page.getByRole('button',{name:'No',exact:true}).click();
  await page.getByRole('button',{name:'Salary',exact:true}).click();
  await expect.poll(() => decisions).toEqual([expect.objectContaining({action:'reject',note:'Salary'})]);
});

test('one Apply approves highlighted drafts and the proposed letter from the posting', async ({ page }) => {
  const card: Card = {
    finder_id:9, version:1, status:'ready', reason:'', letter:'Dear team', letter_needs_review:true,
    job:{company:'Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/9'},
    form:{fields:[{id:'why',label:'Why this role?',type:'textarea',required:true,options:[]},
      {id:'letter',label:'Cover letter',type:'file',required:false,options:[]}]},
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
  await page.getByRole('button',{name:'Yes — Apply', exact:true}).click();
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
  const details: number[] = [];
  await page.route('**/api/apply-deck/*/detail', route => {
    const card = cards.find(c => route.request().url().endsWith('/' + c.finder_id + '/detail'));
    if (card) details.push(card.finder_id);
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
  await expect.poll(() => details).toContain(2);
  await page.waitForResponse('**/api/apply-deck/version');
  await page.getByRole('button',{name:'Next card'}).click();
  await expect(page.locator('article h1')).toHaveText('Job 2');
  expect(reads).toBe(1);
  for (const [key,title] of [['n','Job 3'],['y','Job 4']]) {
    if (key === 'n') await page.keyboard.press('n');
    await page.keyboard.press(key);
    await expect(page.locator('article h1')).toHaveText(title);
    if (key === 'n') await expect(page.locator('.dossier-fit')).toHaveCount(0);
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
  const yes = page.getByRole('button', {name:'Yes — Dry run', exact:true});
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
  await page.getByRole('button',{name:'Yes — Dry run',exact:true}).click();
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
  await progress.getByRole('button', {name:'Dismiss'}).click();
  await expect(progress).toHaveCount(0);
  await expect(page.getByRole('article')).toContainText('Next Studio');
});

test('Review keeps weekly targets out of the queue', async ({page}) => {
  await page.route('**/api/apply-deck', route => route.fulfill({json:{
    cards:[], counts:{}, unprepared:0, cost_usd:0, submit_enabled:false,
    weekly:{limit:70, revision:3, monday:'2026-12-07', found:1, picked:1},
  }}));
  await page.goto('/apply');
  await expect(page.getByText('No jobs to review.')).toBeVisible();
  await expect(page.getByText(/picked this week|Edit weekly target/)).toHaveCount(0);
});

test('Review shows employer prompts on saved answers and lets a missing profile URL be entered once', async ({page}) => {
  const description = '<em>Are you legally authorized to work in the United States?</em>';
  const card = {finder_id: 9, version: 1, status: 'needs_you', reason: '',
    job: {company: 'Studio', title: 'Engineer', location: 'Remote', url: 'https://job-boards.greenhouse.io/studio/jobs/9'},
    form: {fields: [
      {id: 'auth', label: 'Authorization', description, type: 'boolean', required: true, options: []},
      {id: 'link', label: 'LinkedIn', description:'<p>Please include your LinkedIn profile</p>', type: 'url', required: true, options: []},
    ]},
    answers: {auth: {value: 'Yes', source: 'profile.work_authorization', needs_review: false, reason: ''}},
    review_question_ids: ['link']};
  await page.route('**/api/apply-deck', r => r.fulfill({json: {cards: [card], counts: {}, cost_usd: 0, unprepared: 0}}));
  let saved = '';
  await page.route('**/api/apply-deck/9/decision', r => {
    saved = r.request().postDataJSON().edits.link;
    return r.fulfill({json:{}});
  });
  await page.goto('/apply');
  await page.getByRole('button', {name: /Application answers/}).click();
  await expect(page.getByText('Are you legally authorized to work in the United States?')).toBeVisible();
  await page.getByRole('button', {name: /Needs review · 1/}).click();
  await expect(page.getByText('Please include your LinkedIn profile')).toBeVisible();
  const url = 'https://www.linkedin.com/in/example';
  await page.getByLabel('LinkedIn').fill(url);
  await page.getByRole('button', {name: 'Save edits', exact: true}).click();
  await expect.poll(() => saved).toBe(url);
});

test('Clear review can be undone for the whole search even when only ready cards are visible', async ({page}) => {
  const ready = {finder_id:1, status:'ready', version:1, reason:'',
    form:{fields:[{id:'city', type:'text', label:'City', required:false, options:[]}]},
    job:{company:'Studio', title:'Designer', location:'Remote', url:'https://jobs.lever.co/studio/1'}};
  let count = 140;
  await page.route('**/api/apply-deck?search_id=design', route => route.fulfill({json:{
    cards:count ? [ready] : [], counts:count ? {preparing:139} : {}, clearable_count:count,
    unprepared:0, submit_enabled:false, cost_usd:0, version:String(count),
  }}));
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:String(count)}}));
  await page.route('**/api/finder/backlog?*', route => {
    expect(route.request().method()).toBe('DELETE');
    const params = new URL(route.request().url()).searchParams;
    expect(params.get('search_id')).toBe('design');
    expect(params.get('confirmed_count')).toBe('140');
    count = 0;
    return route.fulfill({json:{cleared:140}});
  });
  await page.goto('/apply?search_id=design');
  await page.getByRole('button', {name:'Ready (1)'}).click();
  const clear = page.getByRole('button', {name:'Clear review'});
  await page.getByRole('button', {name:'Queue options'}).click();
  await clear.click();
  await expect(page.getByText(/Clearing 140 found jobs/)).toBeVisible();
  await page.getByRole('button', {name:'Undo'}).click();
  await expect(page.getByRole('article')).toContainText('Designer');
  expect(count).toBe(140);
  if (!await clear.isVisible()) await page.getByRole('button', {name:'Queue options'}).click();
  await clear.click();
  await page.getByRole('button', {name:'Clear now'}).click();
  await expect(page.getByRole('heading', {name:'No jobs to review.'})).toBeVisible();
  await expect(clear).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole('heading', {name:'No jobs to review.'})).toBeVisible();
});

test('flagged optional blanks stay editable without blocking approval or prompting for surveys', async ({page}) => {
  const empty = {value:null, source:'', reason:'No matching fact.', needs_review:true};
  const card: Card = {finder_id:1, version:1, status:'ready', reason:'',
    job:{company:'Example Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/1'},
    form:{fields:[
      {id:'month', type:'text', label:'Education start month', required:false, options:[]},
      {id:'survey', type:'text', label:'Survey name', required:false, survey:true, options:[]},
    ]}, answers:{month:empty, survey:empty}, review_question_ids:[]};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{
    cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false,
  }}));
  await page.goto('/apply');
  await page.getByRole('button', {name:/Needs review · 1/}).click();
  await expect(page.getByText('Optional · Blank')).toBeVisible();
  await expect(page.getByLabel('Survey name')).toHaveCount(0);
  await expect(page.getByRole('button', {name:'Yes — Dry run'})).toBeEnabled();
  await page.getByLabel('Education start month').fill('May');
  await expect(page.getByRole('button', {name:'Save edits'})).toBeVisible();
  await page.route('**/api/apply-deck/1/decision', r => r.fulfill({json:{}}));
  const decision = page.waitForRequest('**/api/apply-deck/1/decision');
  await page.getByRole('button', {name:'Yes — Dry run'}).click();
  expect((await decision).postDataJSON().reviewed_answers).toEqual({});
});

test('written answers grow across employer field types and keep keyboard focus', async ({page}) => {
  const card: Card = {finder_id:1, version:1, status:'needs_you', reason:'',
    job:{company:'Studio', title:'Builder', location:'Remote', url:'https://jobs.lever.co/studio/1'},
    form:{fields:['text','textarea'].map(type => ({id:type, label:type, type, required:true, options:[]}))},
    review_question_ids:['text', 'textarea']};
  await page.route('**/api/apply-deck', r => r.fulfill({json:{cards:[card], counts:{}, submit_enabled:false}}));
  await page.goto('/apply');
  await page.getByRole('button', {name:'Application answers', exact:true}).click();
  for (const name of ['text', 'textarea']) {
    const editor = page.getByRole('textbox', {name, exact:true});
    const paragraph = 'An example of my work. '.repeat(90);
    await editor.fill(paragraph);
    await editor.press('End');
    await editor.press('y');
    await expect(editor).toHaveValue(paragraph + 'y');
    for (const width of [1280, 390]) {
      await page.setViewportSize({width, height:800});
      await expect.poll(() => editor.evaluate(el => el.scrollWidth <= el.clientWidth + 1 &&
        el.scrollHeight <= el.clientHeight + 1)).toBe(true);
    }
    await editor.fill('Short');
    await expect.poll(() => editor.evaluate(el => el.clientHeight)).toBeLessThan(100);
  }
});

test('the letter editor requires an employer field, even with a template', async ({ page }) => {
  const card: Card = {
    finder_id: 1, version: 1, status: 'ready', reason: '', letter: 'Dear team', letter_field_ids: [],
    job: { ats: 'ashby', company: 'Studio', title: 'Designer', location: 'Remote', url: 'https://example.invalid/jobs/1' },
    form: { fields: [{ id: 'name', type: 'text', label: 'Name', required: true, options: [] }] },
    flags: ['Cover letter needs your name in the signature.'],
  };
  await page.route('**/api/apply-deck', route => route.fulfill({ json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  } }));
  await page.goto('/apply');
  await page.getByRole('button', { name: 'Application answers' }).click();
  await expect(page.getByRole('article')).not.toContainText(/cover letter/i);
  await page.keyboard.press('e');
  await expect(page.getByRole('textbox', { name: 'Cover letter' })).toHaveCount(0);
});

test('only an attached letter offers a PDF download', async ({ page }) => {
  const card: Card = {
    finder_id: 1, version: 1, status: 'ready', reason: '', letter_mode: 'blank', letter_field_ids: ['letter'],
    job: { ats: 'greenhouse', company: 'Studio', title: 'Designer', location: 'Remote', url: 'https://example.invalid/jobs/1' },
    form: { fields: [{ id: 'letter', type: 'file', label: 'Cover letter', required: true, options: [] }] },
    answers: { letter: { value: 'cover_letter', source: 'letter preference', reason: '', needs_review: false } },
  };
  await page.route('**/api/apply-deck', route => route.fulfill({ json: {
    cards: [card], counts: {}, cost_usd: 0, unprepared: 0, submit_enabled: false,
  } }));
  await page.goto('/apply');
  await page.getByRole('button', { name: 'Application answers' }).click();
  await expect(page.getByText('Blank page · PDF')).toBeVisible();
  const download = page.getByRole('link', { name: 'Download PDF' });
  await expect(download).toHaveAttribute('href', '/api/apply-deck/letter-policy/pdf');
  await expect(page.getByRole('button', { name: /Edit cover letter/ })).toHaveCount(0);
  await page.keyboard.press('e');
  await expect(page.getByRole('textbox', { name: 'Cover letter' })).toHaveCount(0);

  card.letter_mode = 'text';
  card.letter = 'Dear Studio,';
  await page.reload();
  await page.getByRole('button', { name: 'Application answers' }).click();
  await page.getByText('Your text · PDF · Preview').click();
  await expect(page.getByText('Dear Studio,')).toBeVisible();
  await expect(download).toHaveCount(0);

  card.letter_mode = 'blank';
  card.form!.fields[0].required = false;
  card.answers!.letter.value = null;
  await page.reload();
  await page.getByRole('button', { name: 'Application answers' }).click();
  await expect(page.getByText('Optional · Left blank')).toBeVisible();
  await expect(download).toHaveCount(0);
  await expect(page.getByText('Blank page · PDF')).toHaveCount(0);
});

test('one press fills known answers and returns only the unresolved questions', async ({page}) => {
  const card: Card = {
    finder_id: 8, version: 1, status: 'needs_you', reason: '',
    job: {company:'Studio', title:'Engineer', location:'Remote', url:'https://jobs.lever.co/studio/8'},
    partial_fill_supported: true, review_question_ids:['why','score','visa'], review_snapshot:'original',
    form: {fields:[
      {id:'why', label:'Why this role?', type:'textarea', required:true, options:[]},
      {id:'score', label:'Test score', type:'number', required:true, options:[]},
      {id:'visa', label:'Visa type', type:'single_select', required:true, options:[{value:'none',label:'None'}]},
    ]},
    answers: {
      why:{value:'I build tools.', source:'review draft', reason:'', needs_review:true},
      score:{value:null, source:'', reason:'What score did you receive?', needs_review:true},
      visa:{value:null, source:'', reason:'', needs_review:true},
    },
  };
  const next = {...card, finder_id:9, job:{...card.job,title:'Analyst'}};
  await page.route('**/api/apply-deck', route => route.fulfill({
    json:{cards:card.readback ? [next, card] : [card, next], counts:{}, submit_enabled:true},
  }));
  const decisions: unknown[] = [];
  await page.route('**/api/apply-deck/8/decision', route => {
    decisions.push(route.request().postDataJSON());
    card.version++;
    card.readback = [{id:'why',label:'Why this role?',status:'filled',value:'I build tools.'}];
    return route.fulfill({json:{}});
  });
  await page.goto('/apply');
  await expect(page.getByText(/It leaves missing answers blank and won’t submit/)).toBeVisible();
  await expect(page.getByRole('button', {name:'Yes — Fill only'})).toBeEnabled();
  await page.keyboard.press('y');
  await page.getByRole('button', {name:'Answer remaining questions'}).click();
  await expect(page.getByText(/Nothing was submitted/)).toBeVisible();
  expect(decisions).toEqual([expect.objectContaining({
    action:'accept', anyway:false, live:true, reviewed_snapshot:'original',
    reviewed_answers:{why:'I build tools.',score:null,visa:null},
  })]);
  await expect(page.getByLabel('Why this role?')).toHaveCount(0);
  await expect(page.getByLabel('Visa type')).toHaveValue('');
  await expect(page.getByText('What score did you receive?')).toBeVisible();
  await page.getByLabel('Test score').fill('42');
  await expect(page.getByRole('button', {name:'Yes — Fill only'})).toBeEnabled();
  await page.getByLabel('Visa type').selectOption('none');
  await expect(page.getByRole('button', {name:'Yes — Apply',exact:true})).toBeEnabled();
  await page.getByRole('button', {name:'Application answers',exact:true}).click();
  await expect(page.getByLabel('Why this role?')).toHaveValue('I build tools.');
});

test('a paused application accepts a code, link or focus request only for its current prompt', async ({page}) => {
  const job = {company:'Example', title:'Engineer'};
  const prompts = [
    {id:'first', kind:'code', value:'045678', label:'Verification code', action:'Use code'},
    {id:'second', kind:'link', value:'https://example.invalid/verifyEmail?ticket=test', label:'Activation link', action:'Use link'},
    {id:'third', kind:'focus', action:'Show security check'},
  ];
  let step = 0;
  await page.route('**/api/apply-deck/version', route => route.fulfill({json:{version:String(step)}}));
  await page.route('**/api/apply-deck', route => {
    const prompt = prompts[step];
    const status = prompt?.kind === 'focus' ? 'captcha_pending' : prompt ? 'awaiting_verification' : 'filling';
    return route.fulfill({json:{version:String(step), counts:{}, cards:[], submit_enabled:false, pipeline:[
      {finder_id:2, job, status, handoff:prompt && {id:prompt.id, kind:prompt.kind}},
    ]}});
  });
  await page.route('**/api/apply-deck/2/handoff', route => {
    const {id, value} = prompts[step++];
    expect(route.request().postDataJSON()).toEqual(value ? {id, value} : {id});
    return route.fulfill({json:{accepted:true}});
  });
  await page.goto('/apply');
  for (const {label, value, action} of prompts) {
    if (label) await page.getByLabel(label).fill(value);
    await page.getByRole('button', {name:action}).click();
  }
  await expect(page.getByRole('alert').filter({hasText:job.company})).toHaveCount(0);
  expect(step).toBe(3);
});

test('queue navigation stays separate from the header and preserves filtered order', async ({page}) => {
  const cards = ['Studio', 'Orbit', 'Harbor'].map((company, index) => ({
    finder_id:index + 1, version:1, status:index === 1 ? 'needs_you' : 'ready', reason:'',
    form:{fields:[{id:'city',type:'text',label:'City',required:false,options:[]}]},
    job:{company, title:'Designer', location:'Remote', url:'https://jobs.lever.co/studio/' + index},
  }));
  await page.route('**/api/apply-deck', route => route.fulfill({json:{cards, counts:{}, submit_enabled:false}}));
  await page.goto('/apply');
  const previous = page.getByRole('button', {name:'Previous card'});
  const next = page.getByRole('button', {name:'Next card'});
  const article = page.getByRole('article');
  await expect(article).toContainText('Studio');
  for (const width of [900, 1100, 1440]) {
    await page.setViewportSize({width, height:900});
    expect(await page.locator('.command-bar').evaluate(el => el.clientHeight)).toBeLessThan(60);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await next.click();
  await expect(article).toContainText('Orbit');
  await previous.click();
  await expect(article).toContainText('Studio');
  await page.getByRole('button', {name:'Ready (2)'}).click();
  await page.keyboard.press('ArrowRight');
  await expect(article).toContainText('Harbor');
  await page.keyboard.press('ArrowLeft');
  await expect(article).toContainText('Studio');
  await page.getByRole('button', {name:'Show review queue'}).click();
  await page.getByRole('button', {name:/Harbor/}).click();
  await expect(article).toContainText('Harbor');
  await page.getByRole('button', {name:'Needs you (1)'}).click();
  await expect(previous).toBeDisabled();
  await expect(next).toBeDisabled();
});
