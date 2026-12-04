type PostingBlock = {kind: 'paragraph'; text: string} | {kind: 'list'; items: string[]};
type PostingSection = {heading: string; blocks: PostingBlock[]};

const divider = /^[-–—*_]{3,}$/;
const bullet = /^(?:[-*+•●◦·✔✓]|\d+[.)])(?:\s+(.*)|$)/;
const roleOverview = /^(?:(?:about )?(?:(?:the|this|your) )?(?:role|job|opportunity)|(?:job|role) (?:description|overview|brief|summary)|what(?:['’]s| is) the (?:role|job|opportunity))$/i;
const plainHeadings = [
  roleOverview,
  /^(?:about (?:us|the (?:company|team)|[\p{L}\d&.’'-]+(?: [\p{L}\d&.’'-]+){0,4})|(?:the|our) team|who we are)$/iu,
  /^(?:(?:key|primary|core|essential) )?(?:responsibilities|duties)(?: (?:and|&) (?:responsibilities|duties))?$/i,
  /^(?:(?:minimum|basic|required|preferred|desired|bonus) )?(?:qualifications|requirements|skills|experience)(?: (?:and|&) (?:qualifications|skills|experience))?$/i,
  /^(?:what (?:you(?:['’]ll| will| would) (?:do|bring|need|achieve|be doing)|we (?:offer|are looking for)|will (?:i|you) (?:do|be doing))|(?:what )?skills (?:you(?:['’]ll| will) need(?: to bring)?|do (?:i|you) need))$/i,
  /^(?:nice to haves?|bonus (?:points|skills(?: (?:and|&) attributes)?)|benefits(?: info| available .+)?|(?:base )?compensation(?: philosophy| range)?|additional information|how to apply|equal opportunity(?: (?:and|&) accommodations)?|education)$/i,
];
const titleWord = /^(?:[\p{Lu}\d][\p{L}\d’'-]*,?|of|and|the|in|for|to|on|or|a|&)$/u;

function headingLabel(text: string) {
  return text.replace(/[:?]$/, '').trim();
}

function titleCase(text: string) {
  const words = headingLabel(text).split(/\s+/);
  return words.length >= 2 && words.every(word => titleWord.test(word));
}

function postingHeading(line: string, next: string, startsBlock: boolean, followingText: () => string) {
  if (bullet.test(line)) return '';
  const markdown = /^#{1,6}\s+(.+?)(?:\s+#+)?$/.exec(line);
  if (markdown) return markdown[1];
  const emphasis = /^(\*\*?|__?)([^*_\s](?:.*[^*_\s])?)\1:?$/.exec(line);
  const label = emphasis ? emphasis[2] + (line.endsWith(':') ? ':' : '') : line;
  if (plainHeadings.some(pattern => pattern.test(headingLabel(label)))) return label;
  if (label.length > 90 || /[.!]$/.test(label)) return '';
  if (emphasis || divider.test(next)) return label;
  if (!startsBlock) return '';
  const body = next || followingText();
  // Some exports pad the boundary between a heading and its paragraphs or list.
  if (titleCase(label) && (bullet.test(body) || body.length > label.length)) return label;
  const introducesList = /^(?:what|who|how|we|you|your)\b.+|.+[:?]$/i;
  return bullet.test(body) && introducesList.test(label) ? label : '';
}

export function postingSections(description: string): PostingSection[] {
  const lines = description.split(/\r?\n/).map(line => line.trim());
  let section: PostingSection = {heading: '', blocks: []};
  const sections = [section];
  let continuation = false;
  let pendingBullet = false;
  let hasOpeningDivider = false;

  for (const [index, line] of lines.entries()) {
    if (!line || divider.test(line)) {
      continuation = false;
      continue;
    }
    // Some stored postings put the list marker on a line of its own.
    const previousLine = lines[index - 1] ?? '';
    const nextLine = lines[index + 1] ?? '';
    // An emphasis opener can also be split off, immediately above its closing marker.
    if (line === '*' && nextLine.endsWith('*') && titleCase(nextLine.slice(0, -1))) {
      lines[index + 1] = line + nextLine;
      continue;
    }
    const startsBlock = !previousLine || !!section.heading && !section.blocks.length;
    const heading = pendingBullet ? '' : postingHeading(line, nextLine, startsBlock,
      () => lines.slice(index + 2).find(Boolean) ?? '');
    if (heading) {
      if (sections.length === 1) hasOpeningDivider = divider.test(previousLine) && divider.test(nextLine);
      section = {heading, blocks: []};
      sections.push(section);
      continuation = false;
      continue;
    }
    const marker = bullet.exec(line);
    if (marker && !marker[1]) {
      pendingBullet = true;
      continue;
    }
    const previous = section.blocks.at(-1);
    if (marker || pendingBullet) {
      const item = marker?.[1] ?? line;
      if (previous?.kind === 'list') previous.items.push(item);
      else section.blocks.push({kind: 'list', items: [item]});
      pendingBullet = false;
    } else if (continuation && previous?.kind === 'list') {
      previous.items[previous.items.length - 1] += '\n' + line;
    } else if (continuation && previous?.kind === 'paragraph') {
      previous.text += '\n' + line;
    } else {
      section.blocks.push({kind: 'paragraph', text: line});
    }
    continuation = true;
  }

  // A role heading framed by rules marks the end of the unheaded introduction.
  // Preserve preceding lists and any named sections.
  const preamble = sections[0];
  if (hasOpeningDivider && roleOverview.test(headingLabel(sections[1].heading)) &&
      preamble.blocks.every(block => block.kind === 'paragraph')) {
    sections.shift();
  }
  return sections.filter(({heading, blocks}) => heading || blocks.length);
}
