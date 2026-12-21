import { useId, useState, type ReactNode } from 'react';
import type { RuleOption } from '../types';
import { locationChoices } from './locations';

export function LocationSearch({places, selected, onAdd, children}: {
  places: RuleOption[]; selected: string[]; onAdd: (place: string) => void; children: ReactNode;
}) {
  const [text, setText] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const id = useId();
  const {matches, message} = locationChoices(places, selected, text);
  const index = active >= 0 ? active : text.trim() && !message ? 0 : -1;
  const expanded = open && matches.length > 0;
  function add(place: string) {
    onAdd(place);
    setOpen(false); setText(''); setActive(-1);
  }
  return <>
    <div className="finder-location-search">
      <div className="finder-city">
        <input role="combobox" aria-label="Search or add a city or remote" placeholder="Type any city or Remote"
          autoComplete="off" maxLength={120} value={text} aria-expanded={expanded} aria-autocomplete="list"
          aria-controls={expanded ? id : undefined} aria-activedescendant={expanded && matches[index] ? id + '-' + index : undefined}
          onFocus={() => setOpen(true)} onClick={() => setOpen(true)} onBlur={() => setOpen(false)}
          onChange={e => {setText(e.target.value); setActive(-1); setOpen(true);}}
          onKeyDown={e => {
            if (e.nativeEvent.isComposing) return;
            if (e.key === 'Escape') {e.preventDefault(); setOpen(false); setActive(-1);}
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault(); setOpen(true);
              if (matches.length) setActive(e.key === 'ArrowDown' ? (index + 1) % matches.length :
                index <= 0 ? matches.length - 1 : index - 1);
            }
            if (e.key === 'Enter') {
              e.preventDefault();
              if (matches[index]) add(matches[index].const);
            }
          }} />
        {expanded && <ul className="finder-popover" role="listbox" id={id} aria-label="Location suggestions">
          {matches.map((place, i) => <li role="option" key={place.const} id={id + '-' + i}
            aria-selected={index === i} onMouseDown={e => e.preventDefault()} onClick={() => add(place.const)}>
            {place.const.startsWith('city:') ? 'Add “' + place.title + '”' : place.title}
          </li>)}
        </ul>}
      </div>
      {children}
      <button type="button" disabled={!matches[index]} onClick={() => add(matches[index].const)}>Add</button>
    </div>
    {message && <small role="status">{message}</small>}
  </>;
}
