export const defaultSearch = 'default';

export function searchPath(path: string, searchId?: string) {
  if (!searchId || searchId === defaultSearch) return path;
  return path + (path.includes('?') ? '&' : '?') + 'search_id=' + encodeURIComponent(searchId);
}
