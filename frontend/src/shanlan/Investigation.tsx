import type { ReactNode } from 'react';
import { LibraryBig, Play, Plus, WandSparkles } from 'lucide-react';
import { AllHistory, Chrome, HistoryList, type Timeline } from './Navigation';
import { submitOnEnter } from './Home';
import type { Run } from '../lib/model';

export function InvestigationHome({
  history,
  query,
  edit,
  mode,
  scenario,
  library,
  source,
  model,
  connection,
  demo,
  busy,
  disabled,
  error,
  start,
  fresh,
}: {
  history: Timeline;
  query: string;
  edit: (value: string) => void;
  mode?: ReactNode;
  scenario?: ReactNode;
  library?: ReactNode;
  source?: ReactNode;
  model?: ReactNode;
  connection: ReactNode;
  demo: boolean;
  busy: boolean;
  disabled: boolean;
  error: string;
  start: () => void;
  fresh: () => void;
}) {
  return (
    <div className="sl-stage">
      <Chrome
        page="investigation"
        history={history}
        mode={mode}
        action={
          <button type="button" className="sl-outline" disabled={busy} onClick={fresh}>
            <Plus size={16} />
            新调查
          </button>
        }
      />
      <main className="sl-investigation sl-narrow">
        <div className="sl-between">
          <div>
            <h1>文档调查</h1>
            <p>逐步检索、读取原文并核对证据。</p>
          </div>
          {scenario}
        </div>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            start();
          }}
        >
          <div className="sl-box">
            <textarea
              id="query"
              value={query}
              onChange={(e) => edit(e.target.value)}
              disabled={busy}
              maxLength={2000}
              placeholder="描述你想调查的问题…"
              aria-label="调查问题"
              onKeyDown={submitOnEnter}
            />
            <div className="sl-between">
              <div className="sl-scope">
                {library && (
                  <span className="sl-pick">
                    <LibraryBig size={17} />
                    {library}
                  </span>
                )}
                {model}
                {!library && connection}
              </div>
              <button className="sl-primary" disabled={disabled}>
                <Play size={16} />
                {demo ? '运行演示' : '开始调查'}
              </button>
            </div>
          </div>
          {source}
        </form>
        {error && <p role="alert">{error}</p>}
        {library && connection}
        {demo ? (
          <p>按所选脚本演示交互，不分析输入问题。</p>
        ) : (
          <button
            type="button"
            disabled={busy}
            className="sl-quiet"
            onClick={() => {
              edit('梳理版本发布审批流程');
              document.getElementById('query')?.focus();
            }}
          >
            <WandSparkles size={16} />
            试试「梳理版本发布审批流程」
          </button>
        )}
        <div className="sl-between">
          <h2>调查记录</h2>
          <AllHistory history={history} label="查看全部" />
        </div>
        <div className="sl-records">
          <HistoryList history={history} short />
        </div>
      </main>
    </div>
  );
}

export function RunBanner({
  run,
  library,
  status,
  busy,
  fresh,
  stop,
}: {
  run: Run;
  library?: string;
  status: ReactNode;
  busy: boolean;
  fresh: () => void;
  stop: () => void;
}) {
  return (
    <div className="sl-banner">
      <div className="sl-scene" aria-hidden="true" />
      <div>
        <h1 title={run.query}>{run.query}</h1>
        <div className="sl-scope">
          {status}
          {library && <span>{library}</span>}
          <span>{run.demo ? '模拟演示' : (run.modelName ?? '连接服务')}</span>
        </div>
      </div>
      <div className="sl-tools">
        {busy && !run.durable && (
          <button type="button" className="sl-outline" onClick={stop}>
            停止
          </button>
        )}
        <button type="button" className="sl-primary" disabled={busy} onClick={fresh}>
          <Plus size={16} />
          新调查
        </button>
      </div>
    </div>
  );
}
