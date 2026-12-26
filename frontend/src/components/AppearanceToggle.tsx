import { Mountain, Snowflake } from 'lucide-react';
import { useSyncExternalStore } from 'react';
import { Button } from './ui';
import './appearance-toggle.css';

// In shared mode several view headers can remain mounted at once.
function subscribe(notify: () => void) {
  window.addEventListener('zhrag-appearance-change', notify);
  return () => window.removeEventListener('zhrag-appearance-change', notify);
}

function isShanlan() {
  return document.documentElement.dataset.appearance === 'shanlan';
}

function toggleAppearance() {
  const root = document.documentElement;
  if (isShanlan()) delete root.dataset.appearance;
  else root.dataset.appearance = 'shanlan';

  try {
    localStorage.setItem('zhrag-appearance', root.dataset.appearance ?? 'glacier');
  } catch {
    // The current page still works without storage.
  }
  window.dispatchEvent(new Event('zhrag-appearance-change'));
}

export function useShanlan() {
  return useSyncExternalStore(subscribe, isShanlan);
}

export function AppearanceToggle() {
  const shanlan = useShanlan();
  const target = shanlan ? '冰川' : '山岚';
  const Icon = shanlan ? Snowflake : Mountain;
  return (
    <Button
      className="appearance-toggle"
      variant="outline"
      size="sm"
      aria-label={`切换到${target}主题`}
      title={`切换到${target}主题`}
      onClick={toggleAppearance}
    >
      <Icon size={16} aria-hidden="true" />
      {target}主题
    </Button>
  );
}
