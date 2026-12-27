import './list-page.css';
import { useState } from 'react';

const size = 20;

export function useListPage<T>(items: T[]) {
  const [offset, setOffset] = useState(0);
  const start = Math.min(offset, Math.max(0, Math.floor((items.length - 1) / size) * size));
  const end = Math.min(start + size, items.length);
  const pager = items.length > size && <div className="list-pages" role="group" aria-label="Pages">
    <span role="status">{start + 1}–{end} of {items.length}</span>
    <button disabled={!start} onClick={() => setOffset(start - size)}>Previous</button>
    <button disabled={end === items.length} onClick={() => setOffset(end)}>Next</button>
  </div>;
  return { page: items.slice(start, end), pager, reset: () => setOffset(0) };
}
