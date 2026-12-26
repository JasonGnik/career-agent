"""Bind a single application in a rendered document to the deck's field schema."""
import json

from playwright.sync_api import Frame, Locator, Page, TimeoutError as PlaywrightTimeout

from .ats_schema import FormField, Option


_CONTROLS = (
    'input, textarea, select, button, [role=button], [role=combobox], [role=listbox], '
    '[role=checkbox], [role=radio], [contenteditable=true], [data-career-field], [data-career-final]'
)

_SCAN = r"""(nodes, markFinal) => {
    const text = value => (value || '').replace(/\s+/g, ' ').trim();
    const refs = (el, attr) => text(el.getAttribute(attr)).split(' ')
        .map(id => el.getRootNode().getElementById(id)?.textContent).filter(Boolean).join(' ');
    const aria = el => text(refs(el, 'aria-labelledby') || el.getAttribute('aria-label'));
    const labelText = (label, widgets) => {
        if (!label) return '';
        if (!label.querySelector(widgets)) return label.innerText;
        const copy = label.cloneNode(true);
        copy.querySelectorAll(widgets).forEach(child => child.remove());
        return copy.textContent;
    };
    const label = el => {
        const name = aria(el) || text(Array.from(el.labels || [], l => labelText(l, 'select, textarea')).join(' '));
        return el.type === 'file' ? name.replace(/\s+choose file$/i,'') : name;
    };
    const visible = el => el?.checkVisibility({visibilityProperty:true}) && el.getClientRects().length;
    const isButton = el => el.matches('button, input[type=submit], input[type=button], [role=button]');
    const buttonText = el => aria(el) || text(el.innerText || el.value);
    const final = el => /^(?:submit(?: (?:my |your |job )?application)?|apply(?: now| for this (?:job|position))?|send application)$/i.test(buttonText(el));
    const menus = new Set(nodes.filter(el => el.matches('[role=combobox]')).map(el => el.getAttribute('aria-controls') || el.getAttribute('aria-owns')));
    const scopes = new Map();
    for (const el of nodes) {
        if (markFinal) delete el.dataset.careerFinal;
        else delete el.dataset.careerField;
        if (el.closest('nav,[role=search],[inert]') || el.matches('input[type=hidden],input[type=reset],input[type=image]')) continue;
        if (el.matches('input[aria-hidden=true]:not([type=checkbox],[type=radio],[type=file])')) continue;
        if (el.matches('[role=listbox]') && el.id && menus.has(el.id)) continue;
        const widget = el.matches('[role=combobox],[role=checkbox],[role=radio],[role=listbox]');
        if (widget && el.querySelector('input:not([type=hidden]), textarea, select')) continue;
        if (el.matches('[role=radio],[role=checkbox]') && !el.matches('input')
                && el.closest('label')?.querySelector('input[type=radio],input[type=checkbox]')) continue;
        if (!visible(el) && !(el.type === 'file' && visible(el.parentElement))
                && !(['radio','checkbox'].includes(el.type) && Array.from(el.labels || []).some(visible))) continue;
        const owner = el.form || el.closest('form,[role=form]');
        if (!scopes.has(owner)) scopes.set(owner, {fields: [], buttons: []});
        const scope = scopes.get(owner);
        if (isButton(el) && !widget) scope.buttons.push(el);
        else if (!el.matches(':disabled') && (!el.readOnly || widget)) scope.fields.push(el);
    }
    const candidates = [];
    for (const [owner, {fields, buttons}] of scopes) {
        if (!fields.length || fields.some(el => el.type === 'password')) continue;
        if (fields.every(el => /receive an alert|alert frequency/i.test(label(el)))) continue;
        const finals = buttons.filter(final);
        const identity = owner && [owner.id, owner.getAttribute('name'), aria(owner)].join(' ');
        const application = /appl(?:y|ication)/i.test(identity) ||
            finals.some(el => /application/i.test(buttonText(el))) ||
            (fields.some(el => el.type === 'file') &&
                (fields.some(el => el.type === 'email' || /e-?mail/i.test(label(el))) ||
                 buttons.some(el => /upload resume|resume to upload/i.test(buttonText(el))))) ||
            fields.some(el => el.type === 'file' && /résumé|resume|\bcv\b/i.test(label(el) + ' ' + el.name)) ||
            fields.some(el => /cover letter|work authorization/i.test(label(el)));
        if (application) candidates.push({fields, finals});
    }
    if (candidates.length !== 1) return [];
    const {fields, finals} = candidates[0];
    if (markFinal) {
        if (finals.length === 1) finals[0].dataset.careerFinal = '';
        return [];
    }
    const groups = new Map();
    for (const el of fields) {
        const choice = ['radio','checkbox'].includes(el.type);
        const key = choice && el.name ? el.type + ':' + el.name : el;
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(el);
    }
    return Array.from(groups.values(), (group, index) => {
        const el = group[0], id = 'generic_' + index;
        group.forEach(item => item.dataset.careerField = id);
        const raw = el.matches('input:not([role=combobox]),textarea,select') ? el.type : el.role || el.localName;
        const grouped = el.type === 'radio' || group.length > 1;
        const groupsSelector = 'fieldset,[role=radiogroup],[role=group]';
        const fieldset = el.closest(groupsSelector);
        const legend = fieldset && (aria(fieldset) || text(fieldset.querySelector(':scope > legend')?.innerText)
            || (grouped && text(labelText(fieldset.closest('label'), groupsSelector))));
        const wrapper = el.closest('.form-group,.field,.question,[data-field]');
        const heading = text(wrapper?.querySelector('label:not([for]),legend,[class*=label]')?.innerText);
        const fallback = text((el.name || el.id || '').replace(/([a-z])([A-Z])/g,'$1 $2').replace(/[_-]/g,' '));
        const upload = raw === 'file' && label(el).match(/\bupload (resume|résumé|cv|cover letter)\b/i);
        const question = upload ? upload[1] : (grouped ? legend || heading : label(el) || heading) || el.placeholder || fallback;
        const marked = item => item.required || item.matches('[aria-required=true]');
        const proxy = raw === 'combobox' && el.closest('label')?.parentElement?.querySelector('input[aria-hidden=true]');
        const required = group.some(marked) || (grouped && fieldset && marked(fieldset))
            || /[*✱]|\(required\)/i.test(question) || !!wrapper?.matches('.required') || !!proxy?.required;
        const kinds = {text:'text', textarea:'textarea', email:'email', tel:'phone', url:'url',
            date:'date', number:'number', file:'file', 'select-one':'single_select',
            'select-multiple':'multi_select', radio:'single_select', checkbox:grouped?'multi_select':'boolean'};
        let type = el.matches('input,textarea,select') && kinds[raw] || 'unsupported';
        let options = [];
        if (el instanceof HTMLSelectElement) {
            options = Array.from(el.options).filter(o => o.value && !o.matches(':disabled'))
                .map(o => ({value:o.value, label:text(o.label)}));
        } else if (grouped) {
            options = group.map(item => ({
                value:group.filter(o => o.value === item.value).length === 1 ? item.value : label(item),
                label:label(item) || item.value
            }));
        }
        if (options.some(o => !o.value) || new Set(options.map(o => o.value)).size !== options.length)
            type = 'unsupported';
        return {id, name:el.name || proxy?.name || id, label:question.replace(/^[*✱]\s*|\s*(?:[*✱](?:\s*required)?|\(required\)|\(optional\))$/gi,''),
            type, raw_type:raw, required, options, file_upload:type === 'file', accept:el.accept || '',
            placeholder:el.placeholder || '', description:text(refs(el,'aria-describedby')),
            section:grouped ? '' : legend || ''};
    });
}"""


def menu_options(frame, key):
    control = frame.locator(f':is(input[readonly][aria-controls],div[aria-owns][tabindex])'
                            f'[role=combobox][data-career-field="{key}"]:not([aria-disabled=true])')
    if control.count() != 1:
        return []
    target = control.get_attribute('aria-controls') or control.get_attribute('aria-owns')
    if not target or len(target.split()) != 1:
        return []

    def displayed():
        return control.evaluate("e=>e.value ?? e.innerText.trim()")

    menu = frame.locator(f'[role=listbox][id={json.dumps(target)}]:not([aria-multiselectable=true])')
    before = displayed()
    opened = not menu.is_visible()
    try:
        if opened:
            control.press('Alt+ArrowDown')
        choices = menu.get_by_role('option', disabled=False)
        choices.first.wait_for(state='visible', timeout=750)
        labels = [' '.join(label.split()) for label in choices.all_inner_texts()]
    except PlaywrightTimeout:
        return []
    finally:
        if opened:
            control.press('Escape')
            control.blur()
    if opened and control.evaluate("e=>e.localName === 'div'"):
        try:
            menu.wait_for(state='hidden', timeout=1000)
        except PlaywrightTimeout:
            return []
    labels = [label for label in labels if label.strip('-–— ')]
    if not labels or len(set(labels)) != len(labels) or displayed() != before:
        return []
    return [Option(value=label, label=label) for label in labels]


def extract_fields(frame: Page | Frame) -> list[FormField]:
    rows = frame.locator(_CONTROLS).evaluate_all(_SCAN, False)
    fields = [FormField.model_validate(row) for row in rows]
    for field in fields:
        if field.raw_type == 'combobox' and (options := menu_options(frame, field.id)):
            field.type = 'single_select'
            field.options = options
    return fields


def submit_button(frame: Page | Frame) -> Locator | None:
    frame.locator(_CONTROLS).evaluate_all(_SCAN, True)
    button = frame.locator('[data-career-final]')
    return button if button.count() == 1 else None
