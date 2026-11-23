import { useId, useRef, useState, type CSSProperties } from 'react';
import { suggestions } from './selections';

export function Chip({label, pressed, onClick}: {label: string; pressed: boolean; onClick: () => void}) {
  return <button type="button" aria-pressed={pressed} onClick={onClick}>{label}</button>;
}

export function RemovableChip({label, pressed, onToggle, onRemove}: {
  label: string; pressed?: boolean; onToggle?: () => void; onRemove: () => void;
}) {
  return <span className="finder-removable" data-selected={pressed ?? true}>
    {onToggle ? <button className="finder-chip-label" type="button" aria-pressed={pressed} onClick={onToggle}>{label}</button> :
      <span className="finder-chip-label">{label}</span>}
    <button className="finder-chip-remove" type="button" aria-label={'Remove ' + label} onClick={onRemove}>×</button>
  </span>;
}

export function AddChoice({noun, choices, selected, onAdd}: {
  noun: string; choices: string[]; selected: string[]; onAdd: (value: string) => void;
}) {
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [index, setIndex] = useState(-1);
  const rows = suggestions(choices, selected, text);
  function close(restore: boolean) {
    setOpen(false); setText(''); setIndex(-1);
    if (restore) trigger.current?.focus();
  }
  function choose(value: string) {
    onAdd(value);
    close(true);
  }
  return <div className="finder-picker" onBlur={e => {
    if (!e.currentTarget.contains(e.relatedTarget)) close(false);
  }}>
    <button type="button" className="finder-add" ref={trigger} aria-haspopup="listbox" aria-controls={open ? id : undefined} aria-expanded={open} onClick={() => open ? close(false) : setOpen(true)}>
      + Add {noun}</button>
    {open && <div className="finder-popover">
      <input autoFocus role="combobox" aria-label={'Search or add a ' + noun} aria-expanded={true} aria-autocomplete="list"
        aria-controls={id} aria-activedescendant={index >= 0 ? id + '-' + index : undefined} maxLength={120}
        placeholder={'Search or add a ' + noun} value={text}
        onChange={e => {setText(e.target.value); setIndex(-1);}}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === 'Escape') {e.preventDefault(); close(true);}
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (rows.length) setIndex(e.key === 'ArrowDown' ? (index + 1) % rows.length :
              index <= 0 ? rows.length - 1 : index - 1);
          }
          if (e.key === 'Enter') {
            e.preventDefault();
            const row = rows[index] ?? rows[0];
            if (row) choose(row.value);
          }
        }} />
      <ul id={id} role="listbox" aria-label={noun + ' suggestions'}>{rows.map((row, i) =>
        <li key={row.value} id={id + '-' + i} role="option" aria-selected={index === i}
          onMouseDown={e => e.preventDefault()} onClick={() => choose(row.value)}>
          {row.custom ? 'Add “' + row.value + '”' : row.value}</li>)}</ul>
      {!rows.length && <small>Already selected or no choices available.</small>}
    </div>}
  </div>;
}

export function Range({label, value, max, min, step, display, onChange}: {
  label: string; value: number; min: number; max: number; step: number; display: string; onChange: (value: number) => void;
}) {
  const id = useId();
  return <div className="finder-range"><div><label htmlFor={id} className="rv-kicker">{label}</label>
    <output htmlFor={id}>{display}</output></div>
    <input id={id} type="range" min={min} max={max} step={step} value={value} aria-valuetext={display}
      style={{'--range-fill': ((value - min) / (max - min) * 100) + '%'} as CSSProperties}
      onChange={e => onChange(e.target.valueAsNumber)} /></div>;
}
