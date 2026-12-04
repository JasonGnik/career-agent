import type { Card } from './state';

type PostingBlock = {kind: 'paragraph'; text: string} | {kind: 'list'; items: string[]};
type PostingSection = {heading: string; blocks: PostingBlock[]};

const divider = /^[-–—*_]{3,}$/;
const bullet = /^(?:[-*+•●◦·✔✓]|\d+[.)])(?:\s+(.*)|$)/;
const companyHeading = /^(?:about (?:us|the (?:company|business|opportunity))|company(?: (?:overview|background|description))?|opportunity (?:overview|background)|(?:the )?opportunity|who we are|what(?:['’]s| is) the opportunity)$/i;
const teamHeading = /^(?:(?:the|our) team|meet the team|about the team)$/i;
const roleOverview = /^(?:(?:about )?(?:(?:the|this|your) )?(?:role|job)|(?:job|role) (?:description|overview|brief|summary)|what(?:['’]s| is) the (?:role|job)|what this role is)$/i;
const rolePitchHeading = /^why you(?:['’]ll| will) love this role$/i;
const dutyHeading = /^(?:(?:(?:key|primary|core|essential|job|role|your) )?(?:responsibilities|duties)(?: (?:and|&) (?:responsibilities|duties))?|what (?:you(?:['’]ll| will| would) (?:do|achieve|own|be doing)|will (?:i|you) (?:do|be doing))|as (?:an active )?member of (?:our|the) team,? you will|your (?:impact|focus)|areas of ownership|what success looks like)$/i;
const requirementHeading = /^(?:(?:(?:minimum|basic|required|role|job) )?(?:qualifications|requirements|skills|experience)(?: (?:and|&) (?:qualifications|skills|experience))?|what you(?:(?:['’]ll| will| would) (?:bring|need)| (?:bring|have))(?: to the table)?|(?:what )?skills (?:you(?:['’]ll| will) need(?: to bring)?|do (?:i|you) need)|(?:what|who) we(?:['’]re| are) looking for|we(?:['’]re| are) looking for (?:someone who brings|people who)|if you(?:['’]ve| have) got it [-–—] we want it|you should apply if|about you|who you are|ideal candidate|must[ -]haves?)$/i;
const excludedHeading = /^(?:nice to haves?|(?:preferred|desired|bonus) (?:qualifications|requirements|skills|experience)(?: (?:and|&) (?:qualifications|skills|experience|attributes))?|bonus(?: points)?|perks|benefits(?: info| available .+| of working .+| (?:and|&) perks)?|(?:base )?compensation(?: philosophy| range| (?:and|&) benefits)?|(?:base )?salary(?: range)?|(?:base )?pay range|additional information|how to apply|why you shouldn['’]t apply|policies|privacy notice|equal opportunity(?: (?:and|&) accommodations)?|what we offer)$/i;
const plainHeadings = [
  roleOverview,
  rolePitchHeading,
  companyHeading,
  teamHeading,
  dutyHeading,
  requirementHeading,
  excludedHeading,
  /^(?:about [\p{L}\d&.’'-]+(?: [\p{L}\d&.’'-]+){0,4}|education)$/iu,
];
const titleWord = /^(?:[\p{Lu}\d][\p{L}\d’'-]*,?|of|and|the|in|for|to|on|or|a|&)$/u;
const payIntro = /^(?:(?:the )?(?:(?:annual|hourly|actual|expected|starting) )?(?:base )?(?:salary|pay range|compensation|ote|on[ -]target earnings)\b|(?:comp|pay)\s*:)/i;
const payDisclosure = /\b(?:pay parity\b.*\bcompensation|expected (?:annual |hourly )?(?:base )?salary range)\b/i;
const payRange = /\b(?:salary|pay range|compensation|on[ -]target earnings)\b.+\$\s*\d|\$\s*\d.+\b(?:salary|pay range|compensation|ote)\b/i;
const bonusIntro = /^bonus(?:\s*[*_]*:| points\b)/i;
const policy = /^(?:.+?\b(?:equal (?:employment )?opportunity (?:employer|workplace)|market-based approach to pay)\b|(?:please note that )?as per .+? policy\b|(?:please note|we collect).+personal data\b)|\b(?:candidate |california )?privacy notice\b/i;

function headingLabel(text: string) {
  return text.replace(/[:?…]$|\.{3}$/, '').trim();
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
  if (payIntro.test(label)) return label;
  if (label.length > 90 || /[.!]$/.test(label)) return '';
  if (emphasis || divider.test(next)) return label;
  if (!startsBlock) return '';
  const body = next || followingText();
  // Some exports pad the boundary between a heading and its paragraphs or list.
  if (titleCase(label) && (bullet.test(body) || body.length > label.length)) return label;
  const introducesList = /^(?:what|who|how|we|you|your)\b.+|.+[:?]$/i;
  return bullet.test(body) && introducesList.test(label) ? label : '';
}

function postingSections(description: string): PostingSection[] {
  const lines = description.split(/\r?\n/).map(line => line.trim());
  let section: PostingSection = {heading: '', blocks: []};
  const sections = [section];
  let continuation = false;
  let pendingBullet = false;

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

  return sections;
}

function excerpt(text: string) {
  const lines = text.split('\n');
  const cutoff = lines.findIndex(line => {
    const content = line.replace(/^[*_]+/, '').trim();
    return payIntro.test(content) || payDisclosure.test(content) || payRange.test(content) || policy.test(content) ||
      bonusIntro.test(content) || /^(?:benefits(?:\s+include|\s*:|$)|equal opportunity\b)/i.test(content);
  });
  return cutoff < 0 ? text : lines.slice(0, cutoff).join('\n').trim();
}

function briefBlocks(blocks: PostingBlock[]) {
  const result: PostingBlock[] = [];
  for (const block of blocks) {
    if (block.kind === 'list') {
      const items: string[] = [];
      let truncated = false;
      for (const item of block.items) {
        const text = excerpt(item);
        if (text) items.push(text);
        if (text !== item) {
          truncated = true;
          break;
        }
      }
      if (items.length) result.push({kind: 'list', items});
      if (truncated) break;
    } else {
      const text = excerpt(block.text);
      if (text) result.push({kind: 'paragraph', text});
      if (text !== block.text) break;
    }
  }
  return result;
}

function paragraph(text?: string | null): PostingBlock[] {
  return text ? [{kind: 'paragraph', text}] : [];
}

function list(items: string[] = []): PostingBlock[] {
  return items.length ? [{kind: 'list', items}] : [];
}

export function postingBrief(job: Card['job']): PostingSection[] {
  const [intro, ...sections] = postingSections(job.description ?? '');
  const snapshot = job.snapshot;
  const matching = (pattern: RegExp) => {
    const section = sections.find(section => section.blocks.length && pattern.test(headingLabel(section.heading)));
    return briefBlocks(section?.blocks ?? []);
  };
  const requirements: PostingBlock[] = [];
  const includedRequirements = new Set<string>();
  for (const section of sections) {
    const heading = headingLabel(section.heading).toLowerCase().replace(/’/g, "'");
    if (includedRequirements.size && (includedRequirements.has(heading) || excludedHeading.test(heading) ||
      companyHeading.test(heading) || roleOverview.test(heading))) break;
    if (requirementHeading.test(heading)) {
      requirements.push(...briefBlocks(section.blocks));
      includedRequirements.add(heading);
    }
  }

  const companyName = job.company.trim().toLowerCase();
  const introduction = intro.blocks.find(block => block.kind === 'paragraph' && companyName &&
    block.text.replace(/[*_]/g, '').replace(/^at\s+/i, '').toLowerCase().startsWith(companyName + ' '));
  const namedCompany = sections.find(section => headingLabel(section.heading).toLowerCase() === 'about ' + companyName)
    ?? sections.find(section => {
      const heading = headingLabel(section.heading).toLowerCase();
      return heading.startsWith('about ') && companyName.startsWith(heading.slice('about '.length) + ' ');
    });
  const company = matching(companyHeading);
  const introText = introduction?.kind === 'paragraph' ? introduction.text.split(/(?<=[.!?])\s+/).slice(0, 2).join(' ') : '';
  const background = company.length ? company : briefBlocks(namedCompany?.blocks.length ? namedCompany.blocks :
    snapshot?.company_about || introText ? paragraph(snapshot?.company_about || introText) : matching(teamHeading));

  const overview = matching(roleOverview);
  const duties = matching(dutyHeading);
  const roleIntro = overview.length ? overview : matching(rolePitchHeading).filter(block => block.kind === 'paragraph');
  const work = [...roleIntro, ...duties];
  const experience = snapshot?.experience;
  const desiredExperience = requirements.length ? [] : matching(/^desired experience$/i);

  return [
    {heading: 'What the company does', blocks: background},
    {heading: 'What the job expects', blocks: work.length ? work :
      briefBlocks([...paragraph(snapshot?.role_overview), ...list(snapshot?.duties)])},
    {heading: 'Requirements', blocks: requirements.length ? requirements : desiredExperience.length ? desiredExperience :
      briefBlocks(list(snapshot?.required.length ? snapshot.required :
        experience && experience !== 'Experience not listed' ? [experience] : []))},
  ].filter(section => section.blocks.length);
}
