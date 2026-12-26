import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ChevronDown, ExternalLink, Layers2, LibraryBig, Search } from 'lucide-react';
import { ApiError, capabilities } from '../lib/api';
import {
  hitPath,
  readHit,
  searchLibraries,
  synthesize,
  type CrossLibraryAnswer,
  type CrossLibraryHit,
  type CrossLibraryResults,
} from '../lib/cross-library';
import { safeSourceUrl } from '../lib/model';
import { LibraryImportButton } from './LibraryImport';
import type { WorkbenchSession } from './SessionGate';
import { Button, Dialog } from './ui';
import { Chrome } from '../shanlan/Navigation';
import { SearchHome, Note, submitOnEnter } from '../shanlan/Home';
import { AppearanceToggle, useShanlan } from './AppearanceToggle';
import './quick-answers.css';
import './cross-library.css';

const MAX_LIBRARIES = 6;

function accessLost(error: unknown) {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

function HitLink({
  searchId,
  id,
  citation,
  onAccessLost,
}: {
  searchId: string;
  id: number;
  citation?: boolean;
  onAccessLost: () => void;
}) {
  const [detail, setDetail] = useState<CrossLibraryHit>();
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function changeOpen(open: boolean) {
    request.current?.abort();
    setDetail(undefined);
    setError('');
    if (!open) return;
    const controller = new AbortController();
    request.current = controller;
    try {
      const result = await readHit(searchId, id, controller.signal);
      if (!controller.signal.aborted) setDetail(result);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessLost(error)) onAccessLost();
      else setError(error instanceof ApiError ? error.message : '暂时无法读取原文片段，请重试。');
    }
  }

  const original = `${hitPath(searchId, id)}/document`;
  const href =
    detail?.original_url === original ? original : safeSourceUrl(detail?.source_url ?? null);
  return (
    <Dialog
      title={detail?.title || '原文片段'}
      description={detail?.library_name ?? '检索命中'}
      onOpenChange={(open) => void changeOpen(open)}
      trigger={
        citation ? (
          <button type="button" className="quick-citation" aria-label={`查看跨库引用 ${id}`}>
            {id}
          </button>
        ) : (
          <Button type="button" size="sm" variant="outline">
            查看原文片段
          </Button>
        )
      }
    >
      <div className="quick-excerpt">
        {href && (
          <a href={href} target="_blank" rel="noopener noreferrer">
            打开原文 <ExternalLink size={14} />
          </a>
        )}
        {detail ? (
          <p>{detail.text}</p>
        ) : error ? (
          <p role="alert">{error}</p>
        ) : (
          <p role="status">正在读取原文片段…</p>
        )}
      </div>
    </Dialog>
  );
}

export function CrossLibrarySearch({
  scope,
  onQuickAnswer,
  onManageLibrary,
}: {
  scope: WorkbenchSession;
  onQuickAnswer: () => void;
  onManageLibrary: () => void;
}) {
  const shanlan = useShanlan();
  const input = useRef<HTMLTextAreaElement>(null);
  const [filter, setFilter] = useState('');
  const { libraries } = scope.session;
  const [selected, setSelected] = useState(() =>
    libraries.slice(0, MAX_LIBRARIES).map(({ id }) => id),
  );
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<CrossLibraryResults>();
  const [answer, setAnswer] = useState<CrossLibraryAnswer>();
  const [generationEnabled, setGenerationEnabled] = useState<boolean>();
  const [pending, setPending] = useState<'search' | 'answer'>();
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void capabilities(controller.signal)
      .then(({ generation_enabled }) => {
        if (!controller.signal.aborted) setGenerationEnabled(generation_enabled);
      })
      .catch(() => {});
    return () => {
      controller.abort();
      request.current?.abort();
    };
  }, []);

  function clearResults() {
    setResults(undefined);
    setAnswer(undefined);
    setError('');
    setFilter('');
  }
  function edit(text: string) {
    setQuery(text);
    clearResults();
  }

  async function run(kind: 'search' | 'answer') {
    if (request.current || (kind === 'answer' && !results)) return;
    const controller = new AbortController();
    request.current = controller;
    setPending(kind);
    setError('');
    setAnswer(undefined);
    if (kind === 'search') {
      setResults(undefined);
      setFilter('');
    }
    try {
      if (kind === 'answer' && results) {
        const output = await synthesize(results.search_id, controller.signal);
        if (!controller.signal.aborted) setAnswer(output);
      } else {
        const output = await searchLibraries(query.trim(), selected, controller.signal);
        if (!controller.signal.aborted) setResults(output);
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessLost(error)) scope.onAccessLost();
      else setError(error instanceof ApiError ? error.message : '暂时无法完成请求，请重试。');
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setPending(undefined);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (query.trim() && selected.length) void run('search');
  }

  const choices = (
    <fieldset disabled={!!pending}>
      <legend>搜索范围{libraries.length > MAX_LIBRARIES ? '（最多选 6 个库）' : ''}</legend>
      <div className="cross-search-libraries">
        {libraries.map(({ id, name }) => (
          <label key={id}>
            <input
              type="checkbox"
              checked={selected.includes(id)}
              disabled={selected.length === MAX_LIBRARIES && !selected.includes(id)}
              onChange={(event) => {
                setSelected(
                  event.target.checked ? [...selected, id] : selected.filter((item) => item !== id),
                );
                clearResults();
              }}
            />
            {name}
          </label>
        ))}
      </div>
    </fieldset>
  );
  const output = (
    <>
      {pending === 'search' && <p role="status">正在检索所选知识库…</p>}
      {error && (
        <p role="alert" className="quick-error">
          {error}
        </p>
      )}
      {results && (
        <section className="cross-search-results" aria-labelledby="cross-results-title">
          <div className="quick-heading">
            <h2 id="cross-results-title">原文命中（{results.hits.length}）</h2>
            {!!results.hits.length && (
              <Button
                variant="outline"
                disabled={!!pending || generationEnabled === false}
                onClick={() => void run('answer')}
              >
                生成综合回答
              </Button>
            )}
          </div>
          {results.unpublished_library_ids.length > 0 && (
            <p role="status">
              尚未发布资料：
              {libraries
                .filter(({ id }) => results.unpublished_library_ids.includes(id))
                .map(({ name }) => name)
                .join('、')}
            </p>
          )}
          {!results.hits.length && <p role="status">所选知识库没有返回原文命中。</p>}
          {!!results.hits.length && generationEnabled === false && (
            <p role="status">服务尚未启用综合回答。</p>
          )}
          {pending === 'answer' && <p role="status">正在根据原文命中生成回答…</p>}
          {answer && (
            <section className="quick-response" aria-label="综合回答">
              <h3>综合回答</h3>
              {answer.status === 'answered' ? (
                answer.blocks.map((block, index) => (
                  <p key={index}>
                    {block.text}{' '}
                    {block.citations.map((id) => (
                      <HitLink
                        key={id}
                        id={id}
                        searchId={results.search_id}
                        citation
                        onAccessLost={scope.onAccessLost}
                      />
                    ))}
                  </p>
                ))
              ) : (
                <p>{answer.message}</p>
              )}
            </section>
          )}
          {shanlan && !!results.hits.length && (
            <div className="sl-shortcuts">
              <button
                type="button"
                className="sl-quiet"
                aria-pressed={!filter}
                onClick={() => setFilter('')}
              >
                全部
              </button>
              {libraries
                .filter((item) => results.hits.some((h) => h.library_id === item.id))
                .map((item) => (
                  <button
                    type="button"
                    key={item.id}
                    className="sl-quiet"
                    aria-pressed={filter === item.id}
                    onClick={() => setFilter(item.id)}
                  >
                    {item.name}
                  </button>
                ))}
            </div>
          )}
          <ol className="cross-search-hits">
            {results.hits
              .filter((hit) => !shanlan || !filter || hit.library_id === filter)
              .map((hit) => (
                <li key={hit.id} className="quick-response">
                  <div className="cross-hit-library">{hit.library_name}</div>
                  <h3>{hit.title}</h3>
                  {hit.path && hit.path !== hit.title && (
                    <div className="cross-hit-library">{hit.path}</div>
                  )}
                  <p className="cross-hit-text">
                    {hit.text}
                    {hit.text_truncated ? '…' : ''}
                  </p>
                  <div>
                    <HitLink
                      id={hit.id}
                      searchId={results.search_id}
                      onAccessLost={scope.onAccessLost}
                    />
                  </div>
                </li>
              ))}
          </ol>
        </section>
      )}
    </>
  );
  if (shanlan) {
    const compact = !!results || !!pending;
    return (
      <div className="sl-stage">
        <Chrome page="cross-library" />
        <main className={compact ? 'sl-thread' : 'sl-home'}>
          <SearchHome
            compact={compact}
            choose={(term) => {
              edit(term);
              input.current?.focus();
            }}
          >
            <form className="sl-narrow" onSubmit={submit}>
              <div className={compact ? 'sl-box sl-compact' : 'sl-box'}>
                <textarea
                  ref={input}
                  aria-label="搜索词"
                  placeholder="输入关键词，查找多个知识库中的原文…"
                  maxLength={2000}
                  value={query}
                  readOnly={!!pending}
                  onChange={(e) => edit(e.target.value)}
                  onKeyDown={submitOnEnter}
                />
                <div className="sl-between">
                  <Dialog
                    className="sl-dialog"
                    title="搜索范围"
                    description="可选择最多 6 个已授权知识库。"
                    trigger={
                      <button type="button" className="sl-pick" disabled={!!pending}>
                        <LibraryBig size={17} />
                        已选 {selected.length} 个库
                        <ChevronDown size={14} />
                      </button>
                    }
                  >
                    {choices}
                  </Dialog>
                  <div className="sl-tools">
                    {!compact && <small>Shift + Enter 换行</small>}
                    <button
                      type="submit"
                      className="sl-send"
                      disabled={!selected.length || !query.trim() || !!pending}
                      aria-label="搜索原文"
                    >
                      <Search size={22} />
                    </button>
                  </div>
                </div>
              </div>
            </form>
          </SearchHome>
          <div className="sl-narrow sl-results">{output}</div>
          <Note />
        </main>
      </div>
    );
  }

  return (
    <>
      <div className="glacier-wallpaper" aria-hidden="true" />
      <div className="app-shell quick-shell">
        <header className="topbar">
          <a href="/workbench/" className="brand-home" aria-label="RAG 工作台首页">
            <span className="brand-mark">
              <Layers2 size={22} strokeWidth={1.7} />
            </span>
            <span>RAG</span>
          </a>
          <AppearanceToggle />
          <div className="topbar-actions">
            <Button size="sm" variant="ghost" onClick={onQuickAnswer}>
              快速问答
            </Button>
            {scope.session.library_imports && <LibraryImportButton onClick={onManageLibrary} />}
            <span className="session-user">{scope.session.user.username}</span>
            <Button size="sm" variant="ghost" onClick={scope.onSignOut}>
              退出登录
            </Button>
          </div>
        </header>
        <main className="quick-main cross-search-main">
          <div className="quick-heading">
            <h1>跨库搜索</h1>
          </div>
          <form className="cross-search-form" onSubmit={submit}>
            {choices}
            <div className="cross-search-input">
              <input
                type="search"
                aria-label="搜索词"
                placeholder="输入问题、关键词或文档名称"
                maxLength={2000}
                value={query}
                readOnly={!!pending}
                onChange={(event) => edit(event.target.value)}
              />
              <Button type="submit" disabled={!selected.length || !query.trim() || !!pending}>
                <Search size={16} /> 搜索原文
              </Button>
            </div>
          </form>
          {output}
        </main>
      </div>
    </>
  );
}
