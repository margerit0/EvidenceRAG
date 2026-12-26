import type { ReactNode } from 'react';
import { AppearanceToggle, useShanlan } from '../components/AppearanceToggle';
import { Layers2 } from 'lucide-react';
import { Logo } from './Navigation';
import { LandscapeTools } from './Landscape';

export function SessionLayout({ label, children }: { label: string; children: ReactNode }) {
  const shanlan = useShanlan();
  return (
    <>
      {!shanlan && <div className="glacier-wallpaper" aria-hidden="true" />}
      <main className={shanlan ? 'sl-login' : 'session-shell'}>
        {shanlan && (
          <div className="sl-welcome">
            <Logo />
            <div className="sl-scene" aria-hidden="true" />
            <div>
              <h1>让答案有据可查</h1>
              <p>搜索文档、追踪证据，在一处完成调查。</p>
            </div>
          </div>
        )}
        <section className="session-panel" aria-labelledby={label}>
          {shanlan ? (
            <div className="sl-between">
              <Logo />
              <div className="sl-tools">
                <LandscapeTools />
              </div>
            </div>
          ) : (
            <>
              <AppearanceToggle />
              <span className="brand-mark">
                <Layers2 size={22} strokeWidth={1.7} />
              </span>
            </>
          )}
          {children}
        </section>
      </main>
    </>
  );
}
