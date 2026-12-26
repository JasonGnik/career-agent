import { useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Search, X } from 'lucide-react';

const shortcuts = [
  ['Commands', '⌘ / Ctrl K'], ['Keyboard shortcuts', '?'], ['Close', 'Esc'],
  ['Previous / next card', '← →'], ['Application answers', 'A'], ['Needs review', 'M'],
  ['Job posting', 'J'], ['Skip options', 'N'], ['Approve current application', 'Y'],
];
type Command = { name: string; run: () => void };

export function Palette({ routes }: { routes: Record<string, string> }) {
  const router = useRouter();
  const dialog = useRef<HTMLDialogElement>(null);
  const [visible, setVisible] = useState(false);
  const [help, setHelp] = useState(false);
  const [query, setQuery] = useState('');
  const [index, setIndex] = useState(0);
  const [actions, setActions] = useState<Command[]>([]);

  function open(showHelp: boolean) {
    if (document.querySelector('dialog[open]')) return;
    setHelp(showHelp);
    setQuery('');
    setIndex(0);
    const buttons = document.querySelectorAll<HTMLButtonElement>('button[data-command]:enabled');
    setActions(Array.from(buttons).filter(button => button.checkVisibility()).map(button => ({
      name: button.dataset.command!, run: () => button.click(),
    })));
    setVisible(true);
    dialog.current?.showModal();
    requestAnimationFrame(() => dialog.current?.querySelector<HTMLElement>(showHelp ? 'button' : 'input')?.focus());
  }
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.repeat || event.altKey) return;
      const command = event.metaKey || event.ctrlKey;
      if (!command && event.target instanceof HTMLElement && event.target.closest('input,select,textarea,[contenteditable]')) return;
      if (command ? !['k', '/'].includes(event.key.toLowerCase()) : !['?', '/'].includes(event.key)) return;
      event.preventDefault();
      open(event.key === '?' || command && event.key === '/');
    }
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, []);

  const matches = [
    ...actions,
    ...Object.entries(routes).map(([name, path]) => ({ name, run: () => router.push(path) })),
    { name: 'Keyboard shortcuts', run: () => setHelp(true) },
  ].filter(item => item.name.toLowerCase().includes(query.trim().toLowerCase()));
  function choose(item: Command) {
    if (item.name !== 'Keyboard shortcuts') dialog.current?.close();
    item.run();
  }
  return <>
    <button className="command-trigger" aria-label="Commands" aria-keyshortcuts="Meta+k Control+k" onClick={() => open(false)}>
      <Search size={16}/><kbd>⌘K</kbd>
    </button>
    <dialog className="palette" ref={dialog} onClose={event => { if (!event.currentTarget.open) setVisible(false); }} aria-label={help ? 'Keyboard shortcuts' : 'Commands'}
      onClick={event => { if (event.target === event.currentTarget) dialog.current?.close(); }}>
      {visible && <div>
        <header>
          {help ? <h2>Keyboard shortcuts</h2> :
            <input type="text" aria-label="Search commands" placeholder="Search commands or go to…"
              value={query} onChange={event => {setQuery(event.target.value); setIndex(0);}}
              role="combobox" aria-expanded="true" aria-controls="commands" aria-autocomplete="list"
              aria-activedescendant={matches[index] ? 'command-' + index : undefined}
              onKeyDown={event => {
                if (!matches.length || event.nativeEvent.isComposing) return;
                if (event.key === 'Enter') { event.preventDefault(); choose(matches[index]); }
                if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
                event.preventDefault();
                const next = (index + (event.key === 'ArrowUp' ? -1 : 1) + matches.length) % matches.length;
                setIndex(next);
                document.getElementById('command-' + next)?.scrollIntoView({block:'nearest'});
              }}/>}
          <button aria-label="Close" onClick={() => dialog.current?.close()}><X size={16}/></button>
        </header>
        {help ? <dl>{shortcuts.map(([name, keys]) => <div key={name}><dt>{name}</dt><dd><kbd>{keys}</kbd></dd></div>)}</dl> :
          <div id="commands" role="listbox" aria-label="Commands">
            {matches.map((item, i) => <button key={item.name} role="option" id={'command-' + i} tabIndex={-1}
              aria-selected={i === index} onClick={() => choose(item)}>{item.name}</button>)}
          </div>}
        {!help && !matches.length && <p role="status">No matching commands</p>}
      </div>}
    </dialog>
  </>;
}
