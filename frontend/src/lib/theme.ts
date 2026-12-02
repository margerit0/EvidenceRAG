import { useSyncExternalStore } from 'react';

type Theme = 'light' | 'dark';

function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function subscribe(callback: () => void) {
  window.addEventListener('zhrag-theme-change', callback);
  return () => window.removeEventListener('zhrag-theme-change', callback);
}

function toggleTheme() {
  const theme = currentTheme() === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem('zhrag-theme', theme);
  } catch {
    // Theme switching is still available when browser storage is disabled.
  }
  window.dispatchEvent(new Event('zhrag-theme-change'));
}

export function useTheme() {
  return [useSyncExternalStore(subscribe, currentTheme), toggleTheme] as const;
}
