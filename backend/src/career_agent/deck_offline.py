"""Synthetic CLI workspace. No employer navigation, provider client or live submission."""
import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from .ats_schema import ApplicationForm, FormField
from .deck_browser import fill_approved
from .store import now


@contextmanager
def local_form(ats='greenhouse', *, grouped_source=False, receipt=None, narrative=False, letter_required=False):
    activity = []
    if receipt is None:
        receipt = ("Example Studio\nWe've received your application." if ats == 'greenhouse'
                   else 'Example Studio: Application submitted')
    submit = ('<button id="btn-submit" type="button" data-qa="btn-submit">Submit application</button>'
              if ats == 'lever' else '<button type=submit class=ashby-application-form-submit-button>Submit</button>')
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.end_headers()
            self.wfile.write("""<form method="post" id="application-form"><label>First name<input id="first" required></label>
                <label>Resume<input type=file id="resume"></label>
                <label>Cover letter<input type=file id="cover_letter" REQUIRED></label>CHECKBOX_GROUP
                NARRATIVE SUBMIT_BUTTON</form>
                <script>document.querySelector('#first').oninput=()=>fetch('/application',{method:'POST'}).catch(()=>{});
                const send=async()=>{
                const ashby=ATS==='ashby';
                const r=await fetch(ashby?'/api/non-user-graphql':location.pathname,{method:'POST',
                  headers:{'Content-Type':'application/json'},body:JSON.stringify({
                    operationName:'ApiSubmitSingleApplicationFormAction',
                    story:document.querySelector('#story')?.value,
                    selected:[...document.querySelectorAll('input[type=checkbox]:checked')].map(e=>e.value)})});
                if(r.ok) document.body.innerText=RECEIPT;};
                document.querySelector('form').onsubmit=e=>{e.preventDefault(); void send();};
                document.querySelector('button').onclick=e=>{
                  fetch('/click');
                  if (ATS==='lever') { void send(); return; }
                  if (!GROUPED_SOURCE) return;
                  e.preventDefault();
                  const selected=document.querySelectorAll('input[type=checkbox]:checked');
                  if (selected.length===1 && selected[0].value==='1' && document.querySelector('#first').validity.valid) void send();
                };</script>"""
                .replace('REQUIRED', 'required' if letter_required else '')
                .replace('ATS', json.dumps(ats)).replace('GROUPED_SOURCE', json.dumps(grouped_source))
                .replace('RECEIPT', json.dumps(receipt))
                .replace('NARRATIVE', '<label>Describe a project.<textarea id="story"></textarea></label>' if narrative else '')
                .replace('SUBMIT_BUTTON', submit)
                .replace('CHECKBOX_GROUP', '<input required type=checkbox name="question_2[]" value="1">'
                         '<input required type=checkbox name="question_2[]" value="2">' if grouped_source else '').encode())
            if self.path == '/click':
                activity.append('click')

        def do_POST(self):
            activity.append('POST')
            if narrative:
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                activity.append(payload['story'])
            self.send_response(200)
            self.end_headers()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}/example/jobs/1', activity
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def fixture_schema(posting):
    fields = [FormField(id='first', name='first', label='First name', type='text', required=True, raw_type='text'),
              FormField(id='resume', name='resume', label='Resume', type='file', file_upload=True, required=False, raw_type='file')]
    return ApplicationForm(ats='greenhouse', board=posting.board, job_id=posting.job_id, title='Engineer',
                           source_url=posting.source_url, apply_url=posting.apply_url, fields=fields)


def fixture_with_letter(posting):
    form = fixture_schema(posting)
    form.fields.append(FormField(id='cover_letter', name='cover_letter', label='Cover letter', type='file',
                                 raw_type='file', file_upload=True, required=False))
    return form


def offline_services():
    def call(step, context):
        if step.name == 'check_apply_card':
            return {'supported_indices': [u['index'] for u in context['units']]}
        job = context['posting']
        opening = [f"The {job.get('title','Engineer')} role at {job.get('company','Example Studio')} interests "
                   "me because it involves turning analytical work into software someone can use.",
                   "I would like to work on the part between having a question and having a report that "
                   "makes the answer clear enough to act on."]
        evidence = ["One example I could bring to that discussion is a reporting tool I put together.",
                    "It gives us something concrete to talk through, from the question the report is meant "
                    "to answer to the way a reader would interpret the result.",
                    "For the analytical work you describe, I would start by asking who will use the output, "
                    "what they need to decide and how they will know if the software has answered their question.",
                    "Those answers would help me decide what belongs in an initial version and what can wait."]
        closing = ["I would welcome a conversation about the questions your team is working on and the "
                   "kind of reporting you want the software to support.",
                   "Thank you for taking the time to consider my application."]
        responses = [dict(field_id=key, answer=dict(
            text='The analytical work interests me because it would give me a chance to work on reporting. '
                 'A reporting tool I put together is one example I could bring to that conversation.',
            fact_ids=['sample-tool'])) for key in context['motivation_ids']]
        if step.name == 'draft_apply_answers':
            return {'responses': responses}
        return {'paragraphs': [dict(purpose=p, sentences=[dict(text=text,
                fact_ids=['sample-tool'] if p == 'evidence' and index == 0 else [])
                for index, text in enumerate(lines)]) for p, lines in (
                    ('opening', opening), ('evidence', evidence), ('closing', closing))], 'responses': responses}

    def fill(form, draft, files, hashes, company, screenshot, **_):
        with local_form() as (url, _activity):
            return fill_approved(form.model_copy(update={'apply_url': url}), draft, files, hashes, company, screenshot, offline=True)
    return fixture_with_letter, call, fill


def seed(store, scope):
    root = store.app_path.parent
    assert root.name == 'deck-offline'
    job = dict(company='Example Studio', title='Engineer', url='https://job-boards.greenhouse.io/example/jobs/1',
               location='United States', description='Develop analytical software.', employment_type='Contract')
    with store.db() as db:
        db.execute("""INSERT OR IGNORE INTO finder_jobs(id,scope,run_id,canonical_url,company_key,route,posting,created_at,status)
            VALUES (1,?,'fixture',?,'example','fixture',?,?,'saved')""", (scope, job['url'], json.dumps(job), now()))
        db.execute("""INSERT OR IGNORE INTO profile_facts VALUES ('sample-tool',?,'experience','experience.demo.bullet.tool',
            '"Built a sample reporting tool"','resume','fixture','Built a sample reporting tool.',1,'active',?,?)""",
            (scope,now(),now()))
    profile = root / 'apply-profile.json'
    if not profile.exists():
        with profile.open('x', encoding='utf-8') as output:
            store.put('', 'workspace', 'private_profile', {'scope': scope})
            json.dump({'first_name': 'Example', 'email': 'candidate@example.invalid',
                       'use_example_answers': True}, output)
