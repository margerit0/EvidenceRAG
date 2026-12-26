import { useEffect, useId, useRef, useState } from 'react';
import { Check, ChevronDown, Mountain, Moon, Sun } from 'lucide-react';
import { AppearanceToggle } from '../components/AppearanceToggle';
import { useTheme } from '../lib/theme';

const landscapes = [
  ['sunrise', '云山初日'],
  ['river', '漓江帆影'],
  ['pagoda', '秋山古塔'],
  ['snow', '雪桥望月'],
];

function preference() {
  try {
    const saved = localStorage.getItem('zhrag-landscape');
    if (saved && landscapes.some(([id]) => id === saved)) return saved;
  } catch {
    /* Preferences are optional. */
  }
  return 'pagoda';
}

let chosen = preference();
document.documentElement.dataset.landscape = chosen;

export function LandscapeTools() {
  const [theme, toggle] = useTheme();
  const [selected, setSelected] = useState(chosen);
  const picker = useRef<HTMLDivElement>(null);
  const id = useId();
  useEffect(() => {
    const panel = picker.current!;
    const restore = () => {
      document.documentElement.dataset.landscape = chosen;
    };
    panel.addEventListener('toggle', restore);
    return () => {
      panel.removeEventListener('toggle', restore);
      restore();
    };
  }, []);
  return (
    <>
      <div className="sl-switch">
        <AppearanceToggle />
        <button type="button" popoverTarget={id} aria-label="切换山岚背景" title="切换山岚背景">
          <Mountain size={16} /> 山岚 <ChevronDown size={14} />
        </button>
      </div>
      <div
        popover="auto"
        id={id}
        className="sl-landscapes"
        ref={picker}
        onMouseLeave={() => {
          document.documentElement.dataset.landscape = chosen;
        }}
      >
        <div className="sl-between">
          <b>山岚背景</b>
          <small>悬停预览，点击选用</small>
        </div>
        <div>
          {landscapes.map(([key, name]) => (
            <button
              type="button"
              key={key}
              aria-pressed={key === selected}
              onMouseEnter={() => {
                document.documentElement.dataset.landscape = key;
              }}
              onClick={() => {
                chosen = key;
                setSelected(key);
                document.documentElement.dataset.landscape = key;
                try {
                  localStorage.setItem('zhrag-landscape', key);
                } catch {
                  /* Page only. */
                }
                picker.current?.hidePopover();
              }}
            >
              <span data-landscape={key} />
              <span className="sl-between">
                {name}
                {key === selected && <Check size={14} />}
              </span>
            </button>
          ))}
        </div>
      </div>
      <button
        type="button"
        className="sl-icon"
        aria-label={theme === 'light' ? '切换深色' : '切换浅色'}
        onClick={toggle}
      >
        {theme === 'light' ? <Moon size={17} /> : <Sun size={17} />}
      </button>
    </>
  );
}
