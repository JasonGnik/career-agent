import {expect,test} from '@playwright/test';
import type {Card} from '../../app/apply/state';

test('Workday goes to the follow-up stack without queuing a browser fill', async ({page}) => {
  const card:Card = {finder_id:2, version:1, status:'ready', reason:'',
    job:{company:'Example Instruments', title:'Fixture Engineer', location:'Sample City', ats:'workday',
      url:'https://example.wd42.myworkdayjobs.com/Careers/job/Engineer_J42'},
    form:{fields:[]}, letter:'', answers:{}};
  await page.route('**/api/apply-deck**', async route => {
    expect(route.request().method()).toBe('GET');
    return route.fulfill({json:{cards:[card], counts:{}, cost_usd:0, unprepared:0, submit_enabled:false}});
  });
  await page.goto('/apply');
  await expect(page.getByText('DRY RUN — submit disabled')).toBeVisible();
  await expect(page.getByRole('button',{name:'Yes Y',exact:true})).toHaveCount(0);
  await page.getByText('Example Instruments · Fixture Engineer · needs manual').click();
  await expect(page.getByText(/review the account and remaining questions/)).toBeVisible();
});

test('edit and accept a prepared card, inspect dry run, skip with No', async ({page}) => {
  const base:Card = {finder_id:1,version:1,status:'needs_you',reason:'',cost_usd:.01,
    job:{company:'Example Studio',title:'Analyst',location:'Remote',url:'https://example.org/job',ats:'greenhouse',
      description:'Build reports with customers.', snapshot:{pay:'$90,000 per year', experience:'At least 1 year',
        duties:['Build reports'], required:['SQL'], preferred:[], education:null, company_about:'We make reporting tools.'}},
    letter:'Original letter',letter_field_ids:['cover_letter'],proof_id:'reports',
    form:{fields:[{id:'city',type:'text',label:'City',required:true,options:[]},
      {id:'cover_letter',name:'cover_letter',type:'file',label:'Letter PDF',required:false,options:[]},
      {id:'travel',type:'text',label:'Travel availability',required:false,options:[]}]},
    answers:{city:{value:null,reason:'Location is unknown.',source:'',needs_review:true},
      cover_letter:{value:'cover_letter',reason:'Selected proof.',source:'letter template',needs_review:false},
      travel:{value:null,reason:'Needs your answer: Check the trip frequency.',source:'standard answer',needs_review:true}}};
  const failed:Card = {...base, finder_id:3, status:'needs_manual', reason:'Employer form requires CAPTCHA.',
    missing_labels:[['Postal code']], job:{...base.job,title:'Consultant'}};
  const cards = [base,{...base, finder_id:2, letter_field_ids:[], letter:'', proof_id:null,
    form:{fields:base.form!.fields.filter(f => f.id !== 'cover_letter')}, job:{...base.job,title:'Engineer'}}, failed];
  let note = '';
  await page.route('**/api/apply-deck**', async route => {
    const req = route.request();
    if (req.method() === 'POST') {
      const body = req.postDataJSON();
      if (body.action === 'accept') {
        expect(body.edits.city).toBe('Sample City'); expect(body.letter).toBe('Reviewed letter');
        expect(body.live).toBe(false); expect(body.remember).toBe(true); cards[0].status = 'dry_run_filled';
      } else {cards[1].status='rejected_by_user'; note=body.note;}
      return route.fulfill({json:{status:'ok'}});
    }
    return route.fulfill({json:{cards,counts:{},cost_usd:.02,unprepared:0,submit_enabled:false}});
  });
  await page.goto('/apply');
  await expect(page.getByText('DRY RUN — submit disabled')).toBeVisible();
  await expect(page.getByText('Dry run uses placeholder attachments')).toBeVisible();
  const posting = page.getByRole('region',{name:'Job posting'});
  const proposal = page.getByRole('region',{name:'Proposed application'});
  await expect(posting.getByText('We make reporting tools.')).toBeVisible();
  await expect(posting.getByText('Build reports with customers.')).toBeVisible();
  await expect(proposal.getByLabel('Cover letter')).toHaveValue('Original letter');
  expect((await posting.boundingBox())!.x).toBeLessThan((await proposal.boundingBox())!.x);
  await expect(page.getByRole('heading',{name:'Applications needing attention'})).toHaveCount(0);
  await expect(page.getByRole('button',{name:'Yes Y',exact:true})).toBeDisabled();
  await expect(page.getByText('Selected proof point · reports')).toBeVisible();
  await expect(page.getByText(/Needs your answer: Check the trip frequency/)).toBeVisible();
  await expect(page.getByLabel('Travel availability')).toBeEmpty();
  await page.keyboard.press('e');
  await expect(page.getByLabel('Cover letter')).toBeFocused();
  await page.getByLabel('Cover letter').fill('Reviewed letter');
  await page.getByLabel('City').fill('Sample City');
  await expect(page.getByLabel('Save eligible answers for reuse')).not.toBeChecked();
  await page.getByLabel('Save eligible answers for reuse').check();
  await page.getByRole('button',{name:'Yes Y',exact:true}).click();
  await expect(page.getByText(/Filled, not submitted/)).toBeVisible();
  await expect(page.getByRole('heading',{name:'Engineer'})).toBeVisible();
  await expect(page.getByLabel('Cover letter')).toHaveCount(0);
  await expect(page.getByText(/Selected proof point/)).toHaveCount(0);
  await page.getByRole('button',{name:'No N',exact:true}).click();
  await expect(page.getByRole('heading',{name:'No cards to review.'})).toBeVisible();
  expect(note).toBe('');
  await page.getByText('Example Studio · Consultant · needs manual').click();
  await expect(page.getByText('Employer form requires CAPTCHA.')).toBeVisible();
  await expect(page.getByText('Postal code')).toBeVisible();
});

test('tracker distinguishes a dry run from a confirmed submission', async ({page}) => {
  await page.route('**/api/state', r => r.fulfill({json:{
    application_tracker:{daily:[{date:'2026-06-01',submitted:0,dry_run_filled:1},{date:'2026-06-03',submitted:1,dry_run_filled:0}],cost_usd:.024},
    applications:[{id:'demo',job_id:'demo',job:{title:'Analyst',company:'Example Studio'},status:'dry_run_filled',
      cost_usd:.012,events:[],screenshot:'/apply-deck/1/screenshot'},
      {id:'second',job_id:'second',job:{title:'Engineer',company:'Sample Studio'},status:'submitted',cost_usd:.012,events:[]}]
  }}));
  await page.goto('/tracker');
  await expect(page.getByRole('heading',{name:'Applications over time'})).toBeVisible();
  await expect(page.getByRole('img',{name:/daily and cumulative/})).toBeVisible();
  await expect(page.getByText('Daily bars and cumulative lines · 1 dry runs · 1 submitted')).toBeVisible();
  await expect(page.getByRole('link',{name:'Screenshot'})).toHaveAttribute('href','/api/apply-deck/1/screenshot');
  await expect(page.getByRole('table',{name:'Applications'}).locator('tbody tr')).toHaveCount(1);
});
