import {companySiteUrl, type PipelineItem} from './state';

export function companySiteLink(item: PipelineItem) {
  const url = companySiteUrl(item);
  return url && <a href={url} target="_blank" rel="noreferrer">Apply on the company site</a>;
}
