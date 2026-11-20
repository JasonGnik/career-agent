import type { PacketAnswer, ReviewPacket } from '../types';
import { criterionSummary } from './summary';

export type Section = NonNullable<ReviewPacket['review_focus']>;
export const sections: Section[] = ['resume', 'cover_letter', 'answers', 'job'];
export const labels: Record<Section, string> = {
  resume: 'Resume', cover_letter: 'Cover letter', answers: 'Form answers', job: 'Job',
};

type PacketSignals = Pick<ReviewPacket, 'resume' | 'cover_letter' | 'criteria' | 'form' | 'answers' |
  'answer_coverage' | 'review_focus' | 'review_focus_reason'>;

function hasValue(answer: PacketAnswer) {
  return answer.value !== null && answer.value.length > 0;
}

export function deriveReviewStatus(packet: PacketSignals) {
  const answers = Object.entries(packet.answers);
  const coveredGroups = new Set(answers.filter(([, answer]) =>
    answer.required && hasValue(answer) && !answer.needs_review && answer.confidence >= 0.8,
  ).map(([key, answer]) => answer.alternative_group || key));
  const flaggedAnswers = new Set(answers.filter(([key, answer]) =>
    (hasValue(answer) && (answer.needs_review || answer.confidence < 0.8)) ||
    (answer.required && !coveredGroups.has(answer.alternative_group || key)),
  ).map(([key]) => key));

  const resume = packet.resume;
  const changed = resume.diff.filter(line => line.status !== 'unchanged');
  const resumeFlag = resume.flags[0] || resume.diff.find(line => line.flags.length)?.flags[0] ||
    (resume.diff.some(line => !line.grounded) ? 'Check the evidence for a resume line.' : null);
  const letter = packet.cover_letter;
  const letterFlag = letter.flags[0] || letter.sentences.find(line => line.flags.length)?.flags[0] ||
    (letter.sentences.some(line => !line.grounded) ? 'Check the evidence for a letter sentence.' : null);
  const coverage = packet.answer_coverage;
  const missed = packet.criteria.items.find(item => item.status === 'miss');
  const needsReview: Record<Section, boolean> = {
    resume: !!resumeFlag || changed.length >= 3,
    cover_letter: !!letterFlag,
    answers: !packet.form || !coverage || coverage.answered_required < coverage.required_fields || flaggedAnswers.size > 0,
    job: !!missed,
  };
  if (packet.review_focus) needsReview[packet.review_focus] = true;
  // PR4 owns the first section. Older packets without a focus still expose their warnings.
  const focus = packet.review_focus || (resumeFlag ? 'resume' : letterFlag ? 'cover_letter' :
    needsReview.answers ? 'answers' : missed ? 'job' : needsReview.resume ? 'resume' : null);
  let flag = null;
  if (focus === 'resume') flag = resumeFlag;
  if (focus === 'cover_letter') flag = letterFlag;
  if (focus === 'job' && missed) flag = criterionSummary(missed).flag || missed.detail;
  if (focus === 'answers') {
    const key = flaggedAnswers.values().next().value;
    flag = packet.review_focus === 'answers' && packet.review_focus_reason ||
      (key ? 'Check the answer for ' + packet.answers[key].label + '.' : 'Check the employer form coverage.');
  }
  return { needsReview, focus, flag, flaggedAnswers };
}
