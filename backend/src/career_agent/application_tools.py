"""Application tool contracts: observations and verified effects, not click success.

The executor owns the browser and authorization. These functions never submit,
create credentials, or turn uncertainty into a successful application.
"""
import copy
import hashlib
import json
import re

# Read only visible validation evidence. Native empty-field validity is not an
# error until advancing; it is represented separately as missing_required.
VALIDATION = r'''() => {
 const visible=e=>!!e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
 const errors=[...document.querySelectorAll('[role=alert], [aria-live=assertive], [data-state=failed], .field-error, .error-message, [data-testid*=error]')].filter(visible).map(e=>e.innerText.trim()).filter(Boolean);
 for(const e of document.querySelectorAll('[aria-invalid=true]'))if(visible(e)){
  const ids=(e.getAttribute('aria-describedby')||e.getAttribute('aria-errormessage')||'').split(/\s+/);
  const detail=ids.map(id=>document.getElementById(id)).filter(n=>n&&visible(n)).map(n=>n.innerText.trim()).join(' ');
  errors.push(detail||'Invalid field: '+([...e.labels||[]].map(l=>l.innerText).join(' ')||e.getAttribute('aria-label')||e.name||'unlabelled'));
 }
 return {errors:[...new Set(errors)].slice(0,20).map(s=>s.slice(0,500)),
 pending_uploads:[...document.querySelectorAll('[data-state=uploading],[data-state=pending]')].filter(visible).length,
 body_text:(document.body.innerText||'')};
}'''


def state_signature(observation):
    """Ignore index churn and prose; retain form structure and visible field state."""
    fields=[{k:c.get(k) for k in ('id','name','label','tag','type','filled','checked','disabled','selected_text')}
            for c in observation.get('controls',[])]
    return hashlib.sha256(json.dumps([observation.get('url'),fields,observation.get('validation_errors',[])],sort_keys=True).encode()).hexdigest()


def inspect_application(page, observe_script):
    observation=page.evaluate(observe_script)
    from .application_platforms import capabilities
    observation['platform_capabilities']=capabilities(observation['url'])
    evidence=page.evaluate(VALIDATION)
    observation['validation_errors']=evidence['errors']
    observation['pending_uploads']=evidence['pending_uploads']
    observation['human_verification']=bool(re.search(r'verify (?:that )?you are human|security verification|unusual traffic|please complete the check above',evidence['body_text'],re.I))
    observation['account_required']=any(c.get('type')=='password' for c in observation['controls'])
    observation['missing_required']=missing_required(observation)
    observation['state_id']=state_signature(observation)
    return observation


def missing_required(observation):
    controls=observation.get('controls',[]);missing=[];seen=set()
    for c in controls:
        if not c.get('required') or c.get('disabled'):continue
        if c.get('type')=='radio':
            group=c.get('name') or c.get('label')
            if group in seen:continue
            seen.add(group)
            if any((x.get('name') or x.get('label'))==group and x.get('checked') for x in controls if x.get('type')=='radio'):continue
        elif c.get('filled'):continue
        missing.append({'target':c['index'],'label':c.get('label',''),'type':c.get('type','')})
    return missing


def tool_name(action):
    return {'fill':'fill_fields','select':'fill_fields','answer_question':'resolve_answers',
            'upload_resume':'attach_materials','upload_cover_letter':'attach_materials',
            'click':'advance_step','open':'advance_step','uncheck_follow':'set_follow_preference',
            'finish':'report_blocker'}.get(action,'inspect_application')


def model_tools(template):
    """Expose scoped capabilities, preserving the checked executor action schema."""
    descriptions={
      'fill_fields':'Fill one observed profile field from a verified profile key and read it back. No arbitrary values.',
      'resolve_answers':'Enter one evidence-backed answer already supplied for this exact question and verify it.',
      'attach_materials':'Attach the supplied original resume or selected job-specific cover letter; wait for upload acceptance.',
      'advance_step':'Use one observed application entry or progression control, then inspect progress and validation errors.',
      'set_follow_preference':'Uncheck an optional follow-company checkbox and verify it.',
      'report_blocker':'Report a concrete blocker or a verified review-ready application.'}
    groups={}
    for action in template['input_schema']['properties']['action']['enum']:
        groups.setdefault(tool_name(action),[]).append(action)
    result=[]
    for name,actions in groups.items():
        tool=copy.deepcopy(template);tool['name']=name;tool['description']=descriptions[name]
        tool['input_schema']['properties']['action']['enum']=actions
        result.append(tool)
    return result


def checked_tool_action(call, offered_tools=None):
    action=call.get('input',{})
    if call.get('name') != tool_name(action.get('action')):
        raise ValueError('Tool name does not match requested application operation')
    if offered_tools is not None:
        offered=next((t for t in offered_tools if t['name']==call.get('name')),None)
        if not offered or action.get('action') not in offered['input_schema']['properties']['action']['enum']:
            raise ValueError('Application capability was not offered for this state')
    return action


def fill_verified_field(locator,value):
    locator.fill(value,timeout=5000)
    if locator.input_value()!=value:raise ValueError('Profile field did not persist')


def select_verified_option(locator,value):
    locator.select_option(value,timeout=5000)
    if locator.input_value()!=value:raise ValueError('Dropdown selection did not persist')


def post_action_result(before,after,action):
    changed=state_signature(before)!=state_signature(after)
    code=('human_verification' if after.get('human_verification') else
          'account_required' if after.get('account_required') else
          'upload_pending' if after.get('pending_uploads') else
          'validation_error' if after.get('validation_errors') else
          'navigation_no_progress' if action in ('click','open') and not changed else None)
    return {'ok':code is None,'tool':tool_name(action),'progress':changed,
            'state_id':after.get('state_id') or state_signature(after),'blocker_code':code,
            'validation_errors':after.get('validation_errors',[]),
            'missing_required':after.get('missing_required',[]),
            'retryable':code in ('navigation_no_progress','validation_error','upload_pending'),
            'next_action':('handoff' if code in ('human_verification','account_required') else
                           'repair_fields' if code=='validation_error' else
                           'observe_and_recover' if code else 'continue')}


def classify_report(report):
    """Explicit machine-readable routing. Evidence remains in the original report."""
    if report.get('status')=='ready_for_review':return {'blocker_code':None,'planner_action':'await_human_approval'}
    if report.get('status')=='verification_required':return {'blocker_code':'human_verification','planner_action':'await_user'}
    if report.get('submitted') or report.get('status')=='submitted':return {'blocker_code':None,'planner_action':'count_confirmed'}
    if report.get('submission_attempted') or report.get('status')=='submission_uncertain':
        return {'blocker_code':'submission_uncertain','planner_action':'reconcile_only'}
    if report.get('blocker_code'):
        code=report['blocker_code']
    else:
        reason=report.get('reason','').lower()
        code=('missing_candidate_fact' if report.get('answer_assessments') or 'screening answers' in reason else
              'human_verification' if 'verification challenge' in reason else
              'account_required' if re.search(r'account|sign.in|login',reason) else
              'navigation_no_progress' if re.search(r'navigation cycle|no progress|action failure',reason) else
              'execution_limit' if 'limit reached' in reason else 'executor_blocked')
    return {'blocker_code':code,'planner_action': 'continue_other_jobs' if code in ('missing_candidate_fact','human_verification','account_required','account_verification') else 'bounded_recovery'}


def wait_for_upload_acceptance(page, locator, filename, *, timeout=20000):
    """A filename alone can mean pending/failed, so wait on both signals."""
    page.wait_for_function(r'''({element,name})=>{
      const group=element.closest('[role=group][data-state]');
      const state=group?.getAttribute('data-state');
      if(state==='failed')return true; // executor raises using the visible error
      if(['uploading','pending'].includes(state))return false;
      return document.body.innerText.includes(name);
    }''',arg={'element':locator,'name':filename},timeout=timeout,polling=200)


def optional_updates_answers(observation):
    """Decline optional communication consent; never infer eligibility answers."""
    answers={}
    for c in observation.get('controls',[]):
        question=c.get('label','')
        if c.get('type')!='radio' or not re.search(r'(?:text message|sms|text updates)',question,re.I):continue
        if not re.search(r'consent|receive|opt.?in',question,re.I):continue
        option=c.get('option_label','').strip()
        if re.match(r'^No(?:\b|\s*[-–])',option,re.I):answers[question]=option
    return answers


def application_job_context(job):
    """Normalize both saved-discovery formats without losing employer requirements."""
    context={k:job.get(k) for k in ('title','company','location','salary_min','salary_max','salary_currency')}
    posting=job.get('posting_text')
    context['posting_text']=posting if isinstance(posting,str) and posting.strip() else job.get('description') or ''
    return context
