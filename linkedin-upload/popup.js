function attachCoverLetter(base64, optional) {
  const matches = [];
  for (const input of document.querySelectorAll('input[type=file]:enabled')) {
    const dialog = input.closest('[role=dialog], dialog, .jobs-easy-apply-modal');
    if (!dialog?.checkVisibility() || !input.parentElement.checkVisibility()
        || input.parentElement.closest('[aria-hidden=true]')) continue;
    if (!dialog.closest('.jobs-easy-apply-modal') && !dialog.querySelector('.jobs-easy-apply-content')
        && !/easy apply|apply to /i.test(dialog.getAttribute('aria-label') || dialog.querySelector('h2')?.innerText)) continue;

    const group = input.closest('fieldset, .jobs-document-upload, .fb-dash-form-element');
    const heading = group?.querySelectorAll('input[type=file]').length === 1
      ? group.querySelector('legend, h3, h4, .fb-dash-form-element__label')?.textContent : '';
    const references = input.ariaLabelledByElements ?? [];
    const label = [input.name, input.id, input.getAttribute('aria-label'), heading,
      ...references.map(item => item.textContent),
      ...Array.from(input.labels, item => item.textContent)].join(' ').replace(/[_-]/g, ' ');
    if (!/cover\s*letter/i.test(label) || /résumé|resume|\bcv\b/i.test(label)) continue;
    const marked = /\*|\brequired\b/i.test(label) && !/\b(optional|not required)\b/i.test(label);
    matches.push({ input, required: input.required || input.getAttribute('aria-required') === 'true' || marked });
  }
  if (matches.length !== 1) return 'Open a single Easy Apply cover letter upload.';
  const { input, required } = matches[0];
  if (input.files.length) return 'A file is already attached.';
  if (!required && !optional) return 'Skipped. This field is not marked as required.';

  const files = new DataTransfer();
  files.items.add(new File([Uint8Array.fromBase64(base64)], 'cover-letter.pdf', { type: 'application/pdf' }));
  input.files = files.files;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return 'PDF selected. Check the upload on LinkedIn.';
}

const choose = document.querySelector('input[type=file]');
const optional = document.querySelector('input[type=checkbox]');
const attach = document.querySelector('#attach');
const forget = document.querySelector('#forget');
const message = document.querySelector('[role=status]');

async function refresh() {
  const { pdf, includeOptional } = await chrome.storage.local.get(['pdf', 'includeOptional']);
  document.querySelector('#file').textContent = pdf ? `Saved in Chrome · ${pdf.name}` : 'Chrome will remember the file you choose.';
  optional.checked = !!includeOptional;
  attach.disabled = forget.disabled = !pdf;
}

choose.onchange = async () => {
  const [file] = choose.files;
  if (!file) return;
  choose.disabled = attach.disabled = forget.disabled = true;
  message.textContent = '';
  try {
    if (file.size > 5_000_000 || await file.slice(0, 5).text() !== '%PDF-') {
      message.textContent = 'Choose a PDF up to 5 MB.';
      return;
    }
    const base64 = new Uint8Array(await file.arrayBuffer()).toBase64();
    await chrome.storage.local.set({ pdf: { name: file.name, base64 } });
  } catch {
    message.textContent = 'Could not save this file.';
  } finally {
    choose.disabled = false;
    choose.value = '';
    await refresh();
    if (message.textContent) attach.disabled = true;
  }
};

optional.onchange = () => chrome.storage.local.set({ includeOptional: optional.checked });
forget.onclick = async () => {
  await chrome.storage.local.clear();
  message.textContent = '';
  await refresh();
};

attach.onclick = async () => {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!/^https:\/\/(www\.)?linkedin\.com\//.test(tab.url)) {
      message.textContent = 'Open Easy Apply on LinkedIn.';
      return;
    }
    const { pdf } = await chrome.storage.local.get('pdf');
    const [response] = await chrome.scripting.executeScript({
      target: { tabId: tab.id }, func: attachCoverLetter, args: [pdf.base64, optional.checked],
    });
    message.textContent = response.result;
  } catch {
    message.textContent = 'Could not attach the PDF. Choose the file on LinkedIn.';
  }
};

refresh();
