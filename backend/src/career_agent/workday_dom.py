"""Inspect the active Workday step, preserving employer labels and grouping radio choices."""

STEP = r"""() => {
  if (window.__workdayReview?.()) return 'Review';
  const visible = e => !!e.getClientRects().length;
  const selectors = {
    applyFlowMyInfoPage:'My Information', applyFlowMyExpPage:'My Experience',
    applyFlowPrimaryQuestionsPage:'Application Questions 1', applyFlowSecondaryQuestionsPage:'Application Questions 2',
    applyFlowSupplementaryQuestionsPage:'Application Questions 3',
    applyFlowVoluntaryDisclosuresPage:'Voluntary Disclosures', applyFlowSelfIdentifyPage:'Self Identify'
  };
  for (const [id, name] of Object.entries(selectors))
    if ([...document.querySelectorAll('[data-automation-id="'+id+'"]')].some(visible)) return name;
  for (const e of document.querySelectorAll('[data-automation-id="progressBarActiveStep"],[aria-current=step],h1,h2,[role=heading]')) {
    if (!visible(e)) continue;
    const match = e.innerText.match(/\b(My Information|My Experience|Application Questions(?:\s+\d+(?:\s+of\s+\d+)?)?|Voluntary Disclosures|Self[ -]Identif(?:y|ication))\b/i);
    if (match) return match[1].replace(/\s+/g,' ');
  }
  return '';
}"""

SCAN = r"""() => {
  const auto = e => e?.getAttribute('data-automation-id') || '';
  const visible = e => !!e?.getClientRects().length;
  const clean = s => (s || '').replace(/\s+/g,' ').trim();
  const references = (e,attr) => clean((e?.getAttribute(attr) || '').split(' ')
    .map(id => document.getElementById(id)?.textContent).filter(Boolean).join(' '));
  const labelText = e => {
    if (!e) return '';
    const copy=e.cloneNode(true);
    copy.querySelectorAll('select,input,textarea,button,[aria-hidden=true]:not([title])').forEach(c=>c.remove());
    return clean(copy.textContent);
  };
  const name = e => clean(references(e,'aria-labelledby') || e.getAttribute('aria-label')
    || [...(e.labels || [])].map(labelText).join(' '));
  const container = '[data-automation-id^="formField-"],fieldset,[role=radiogroup],[data-automation-id="multiselectInputContainer"]';
  const selector = 'input,textarea,select,[role=radio],[role=checkbox],[role=combobox],button[aria-haspopup],[aria-required=true],[data-automation-id="multiselectInputContainer"]';
  const uploadBox = e => e.closest('[data-automation-id^="formField-"],[data-automation-id*="resume" i],section,[role=group]');
  const sharedResume = /(?:resume|résumé|\bcv)(?:\s*\/\s*cv)?\s+and\s+cover letter\s*\(if applicable\)/i;
  const uploadIdentity = (box, name) => {
    const descriptor = name + ' ' + auto(box);
    if (sharedResume.test(descriptor) && !/cover[ _-]*letter/i.test(auto(box)))
      return {key:'resumeUpload', label:'Resume/CV'};
    if (/cover[ _-]*letter/i.test(descriptor)) return {key:'coverLetterUpload', label:'Cover letter'};
    if (/resume|résumé|\bcv\b/i.test(descriptor)) return {key:'resumeUpload', label:'Resume/CV'};
    // A stable employer slot can be bound again after Workday replaces the input with a filename.
    if (auto(box).startsWith('formField-')) return {key:auto(box), label:name || auto(box).slice(10)};
    return null;
  };
  const groups = new Map(), ids = new Set(), covered = new Set();
  const fields = [];
  const root = [...document.querySelectorAll('[data-automation-id^="applyFlow"][data-automation-id$="Page"]')].find(visible)
    || document.querySelector('main') || document;
  const chrome = 'header,nav,[role=banner],[role=navigation],[data-automation-id=headerContainer],[data-automation-id=hammyMenuIcon],[data-automation-id=utilityMenuButton],[data-automation-id=footerContainer],footer';
  for (const previous of root.querySelectorAll('input[type=file][data-career-field],[data-automation-id=file-upload-item-name][data-career-field]')) {
    previous.removeAttribute('data-career-field');
  }
  for (const e of root.querySelectorAll(selector)) {
    if (e.closest(chrome)) continue;
    const box = e.closest('[data-automation-id^="formField-"]') || e.closest(container);
    const widget = e.closest('[data-automation-id="multiselectInputContainer"]');
    if (widget && widget !== e || !visible(e) && !(e.type === 'file' && visible(e.parentElement))) continue;
    if (e.matches('input:is([type=button],[type=hidden],[type=password],[type=submit],[type=reset],[type=image])')) continue;
    if (e.matches('[aria-required=true], [role=combobox]') && !widget && e.querySelector('input,select,textarea,[role=radio],[role=checkbox]')) continue;
    const outer = e.closest('[data-automation-id^="formField-"]');
    // CC-305 asks for one choice, but Workday renders each option as a required checkbox.
    const disabilityChoice = auto(outer) === 'formField-disabilityStatus' && e.matches('input[type=checkbox],[role=checkbox]');
    const raw = disabilityChoice ? 'radio' : e.tagName === 'SELECT' ? 'select' : widget || e.getAttribute('role') === 'combobox' || e.hasAttribute('aria-haspopup') ? 'prompt'
      : e.getAttribute('role') || (e.tagName === 'INPUT' ? e.type : e.tagName.toLowerCase());
    const group = disabilityChoice ? outer : raw === 'radio' && (e.closest('fieldset,[role=radiogroup]') || box || e.name);
    let key = (widget ? auto(outer) : auto(e)) || auto(outer) || e.name || e.id || raw;
    if (raw === 'radio') key = auto(outer) || e.name || key;
    const heading = box?.querySelector('legend,[data-automation-id="formLabel"],label');
    const groupName = group && typeof group !== 'string' && (references(group,'aria-labelledby')
      || group.getAttribute('aria-label') || group.querySelector('legend')?.textContent);
    const fileSection = raw === 'file' && e.closest('[data-automation-id*="resume" i],section,[role=group]');
    const uploadLabel = fileSection && (auto(fileSection).toLowerCase().includes('resume') ? 'Resume/CV'
      : fileSection.querySelector('h2,h3,h4,legend')?.textContent);
    // Prompt/select accessible names include the current selection ("Country United States ... Required").
    const own = raw === 'radio' || raw === 'prompt' || raw === 'select' ? labelText(heading) : name(e);
    const datePart = /^dateSection(Month|Day|Year)-input$/.exec(key);
    const question = datePart && labelText(heading).replace(/\s*\*\s*$/, '');
    const dateLabel = question && question !== datePart[1] && question + ' · ' + datePart[1];
    const label = disabilityChoice ? 'Disability status' : clean(dateLabel || groupName || uploadLabel || own || name(e) || labelText(heading) || key)
      .replace(/\s+(?:Select One\s+)?Required$/i, '');
    const required = !!(e.required || e.getAttribute('aria-required') === 'true' || box?.getAttribute('aria-required') === 'true'
      || widget?.querySelector('[aria-required=true],input:required') || /\*\s*$/.test(label)
      || /\*\s*$/.test(heading?.textContent || '') || heading?.querySelector('[aria-label="Required" i]'));
    const types = {select:e.multiple?'multi_select':'single_select',radio:'single_select',checkbox:'boolean',
      prompt:'single_select',tel:'phone',search:'text',text:'text',textarea:'textarea',url:'url',email:'email',
      date:'date',number:'number',file:'file'};
    const fileBox = raw === 'file' ? uploadBox(e) : null;
    const upload = raw === 'file' ? uploadIdentity(fileBox, clean([label, name(e), auto(e), e.name, e.id].join(' '))) : null;
    if (upload && fileBox && [...fileBox.querySelectorAll('[data-automation-id=file-upload-item-name]')].some(visible)) continue;
    if (upload) key = upload.key;
    let f = group && groups.get(group);
    if (!f) {
      let id = key;
      for (let i=2; ids.has(id); i++) id = key+'-'+i;
      ids.add(id);
      f = {id,name:key,raw_type:raw,type:types[raw] || 'unsupported',required:upload?.key === 'resumeUpload' || required,label:upload?.label || label.replace(/\s*\*\s*$/,''),
        file_upload:raw === 'file',options:[],description:references(e,'aria-describedby'),placeholder:e.placeholder || ''};
      fields.push(f);
      if (group) groups.set(group,f);
    }
    f.required ||= required;
    e.setAttribute('data-career-field',f.id);
    if (fileBox) fileBox.setAttribute('data-career-upload-slot',f.id);
    if (outer) covered.add(outer);
    if (raw === 'radio') f.options.push({label:name(e) || e.value,value:String(f.options.length)});
    if (raw === 'select') f.options = [...e.options].filter(o=>!o.disabled && o.value)
      .map(o=>({label:clean(o.textContent),value:o.value}));
  }
  // A full single-file slot can render the attachment in place of the input.
  for (const item of root.querySelectorAll('[data-automation-id=file-upload-item-name]')) {
    const box = uploadBox(item);
    if (!box || !visible(item)) continue;
    const section = item.closest('[data-automation-id*="resume" i],section,[role=group]');
    const heading = section?.querySelector('h2,h3,h4,legend')?.textContent;
    const labelText = box.querySelector('h2,h3,h4,legend,label')?.textContent;
    const upload = uploadIdentity(box,clean(sharedResume.test(heading) ? heading : labelText));
    if (!upload || ids.has(upload.key)) continue;
    const {key:id,label} = upload;
    ids.add(id);
    item.setAttribute('data-career-field',id);
    box.setAttribute('data-career-upload-slot',id);
    fields.push({id,name:id,raw_type:'file',type:'file',label,required:id==='resumeUpload' || box.getAttribute('aria-required') === 'true',
      file_upload:true,options:[]});
    covered.add(box);
  }
  for (const box of root.querySelectorAll('[data-automation-id^="formField-"]')) {
    if (!visible(box) || covered.has(box) || box.querySelector('[data-career-field]')) continue;
    const label = clean(box.querySelector('label,legend')?.textContent || box.getAttribute('aria-label'));
    if (box.getAttribute('aria-required') !== 'true' && !label.endsWith('*')) continue;
    const id = auto(box);
    if (!ids.has(id)) fields.push({id,name:id,label:label.replace(/\s*\*$/,'') || id,required:true,
      raw_type:'unknown',type:'unsupported'});
  }
  return fields;
}"""

# Match a candidate-supplied answer to its own visible question on the Review page.
REVIEW_ANSWER = r"""(root, {label, values}) => {
  const clean = s => (s || '').trim().replace(/\s+/g,' ').toLowerCase();
  // The wizard joins rich text paragraphs. Review renders their line breaks.
  const question = s => clean(s).replace(/([.!?]) +/g, '$1').replace(/[:* ]+$/,'');
  const visible = e => !!e.getClientRects().length;
  const nodes = [...root.querySelectorAll('*')].filter(visible);
  const labels = nodes.filter(e => question(e.innerText) === question(label) &&
    ![...e.children].some(c => visible(c) && question(c.innerText) === question(label)));
  if (labels.length !== 1) return false;
  const expected = values.map(clean);
  const matches = e => {
    if (!e || !visible(e)) return false;
    const text = e.innerText;
    if (clean(text) === expected.join(', ')) return true;
    const lines = text.split(/\n+/).map(clean).filter(Boolean);
    return expected.length > 1 && lines.length === expected.length && lines.every((v,i) => v === expected[i]);
  };
  let node = labels[0];
  // Workday can wrap the heading. Cross only wrappers containing the same question alone.
  while (node && node !== root && question(node.innerText) === question(label)) {
    if (matches(node.nextElementSibling)) return true;
    node = node.parentElement;
  }
  return false;
}"""
