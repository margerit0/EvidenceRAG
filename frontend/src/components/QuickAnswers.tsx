import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ArrowUp, ExternalLink, Layers2, Network, Plus, Search } from 'lucide-react';
import { ApiError, capabilities } from '../lib/api';
import { safeSourceUrl } from '../lib/model';
import {
  askQuickly,
  fetchQuickCitation,
  sendFeedback,
  type Feedback,
  type QuickAnswer,
  type QuickCitation,
} from '../lib/quick-answers';
import { LibraryImportButton } from './LibraryImport';
import type { WorkbenchSession } from './SessionGate';
import { Button, Dialog, Select } from './ui';
import { AppearanceToggle } from './AppearanceToggle';
import './quick-answers.css';

type Turn = { question: string; answer: QuickAnswer };

function lostAccess(error: unknown) {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

function AnswerFeedback({
  answer,
  onAccessLost,
}: {
  answer: QuickAnswer;
  onAccessLost: () => void;
}) {
  const [selected, setSelected] = useState<Feedback>();
  const [notice, setNotice] = useState('');
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => request.current?.abort(), []);

  async function submit(reason: Feedback) {
    if (request.current || reason === selected) return;
    const controller = new AbortController();
    request.current = controller;
    setNotice('');
    setBusy(true);
    try {
      await sendFeedback(answer.turn_id, reason, controller.signal);
      if (controller.signal.aborted) return;
      setSelected(reason);
      setNotice('反馈已保存');
    } catch (error) {
      if (controller.signal.aborted) return;
      if (lostAccess(error)) onAccessLost();
      else setNotice('反馈未保存，请重试。');
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <div className="quick-feedback" role="group" aria-label="答案反馈">
      <Button
        variant="ghost"
        size="sm"
        disabled={busy}
        aria-pressed={selected === 'incorrect_answer'}
        onClick={() => void submit('incorrect_answer')}
      >
        答错了
      </Button>
      <Button
        variant="ghost"
        size="sm"
        disabled={busy}
        aria-pressed={selected === 'unsupported_citation'}
        onClick={() => void submit('unsupported_citation')}
      >
        引用不支持
      </Button>
      <span role="status">{notice}</span>
    </div>
  );
}

function Citation({
  turnId,
  id,
  onAccessLost,
}: {
  turnId: string;
  id: number;
  onAccessLost: () => void;
}) {
  const [source, setSource] = useState<QuickCitation>();
  const [error, setError] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function changeOpen(open: boolean) {
    request.current?.abort();
    request.current = null;
    setSource(undefined);
    setError(false);
    if (!open) return;
    const controller = new AbortController();
    request.current = controller;
    try {
      const citation = await fetchQuickCitation(turnId, id, controller.signal);
      if (!controller.signal.aborted) setSource(citation);
    } catch (err) {
      if (controller.signal.aborted) return;
      if (lostAccess(err)) onAccessLost();
      else setError(true);
    }
  }

  const expected = `/api/quick-answers/${turnId}/citations/${id}/document`;
  const href =
    source?.original_url === expected ? expected : safeSourceUrl(source?.source_url ?? null);
  return (
    <Dialog
      title={source?.title || '引用原文'}
      description={`本轮引用 ${id}`}
      onOpenChange={(open) => void changeOpen(open)}
      trigger={
        <button type="button" className="quick-citation" aria-label={`查看引用 ${id}`}>
          {id}
        </button>
      }
    >
      <div className="quick-excerpt">
        {href && (
          <a href={href} target="_blank" rel="noopener noreferrer">
            打开原文 <ExternalLink size={14} />
          </a>
        )}
        {source ? (
          <p>{source.text}</p>
        ) : error ? (
          <p role="alert">暂时无法读取引用，请关闭后重试。</p>
        ) : (
          <p role="status">正在读取引用…</p>
        )}
      </div>
    </Dialog>
  );
}

export function QuickAnswers({
  scope,
  onCrossSearch,
  onInvestigate,
  onManageLibrary,
}: {
  scope: WorkbenchSession;
  onCrossSearch: () => void;
  onInvestigate: () => void;
  onManageLibrary: () => void;
}) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState('');
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const [connection, setConnection] = useState<'checking' | 'ready' | 'disabled' | 'offline'>(
    'checking',
  );
  const [attempt, setAttempt] = useState(0);
  const request = useRef<AbortController | null>(null);
  const submission = useRef<{ query: string; id: string } | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const composer = useRef<HTMLFormElement>(null);
  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    const controller = new AbortController();
    void capabilities(controller.signal)
      .then(({ generation_enabled }) => {
        if (!controller.signal.aborted) setConnection(generation_enabled ? 'ready' : 'disabled');
      })
      .catch(() => {
        if (!controller.signal.aborted) setConnection('offline');
      });
    return () => controller.abort();
  }, [attempt]);
  useEffect(() => {
    if (turns.length || pending) composer.current?.scrollIntoView({ block: 'nearest' });
  }, [turns.length, pending]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const query = question.trim();
    if (!query || request.current || connection !== 'ready') return;
    if (submission.current?.query !== query) {
      submission.current = { query, id: crypto.randomUUID() };
    }
    const controller = new AbortController();
    request.current = controller;
    setPending(query);
    setQuestion('');
    setError('');
    try {
      const answer = await askQuickly(
        scope.libraryId,
        query,
        turns.at(-1)?.answer.turn_id,
        submission.current.id,
        controller.signal,
      );
      if (controller.signal.aborted) return;
      submission.current = null;
      setTurns((previous) => [...previous, { question: query, answer }]);
    } catch (err) {
      if (controller.signal.aborted) return;
      if (lostAccess(err)) scope.onAccessLost();
      else {
        setQuestion(query);
        setError(err instanceof ApiError ? err.message : '暂时无法回答，请重试。');
      }
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setPending('');
    }
  }

  function newConversation() {
    submission.current = null;
    setTurns([]);
    setQuestion('');
    setError('');
    input.current?.focus();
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
            <Button size="sm" variant="ghost" onClick={onCrossSearch}>
              <Search size={15} /> 跨库搜索
            </Button>
            <Button size="sm" variant="ghost" onClick={onInvestigate}>
              <Network size={15} /> 文档调查
            </Button>
            {scope.session.library_imports && <LibraryImportButton onClick={onManageLibrary} />}
            <span className="session-user">{scope.session.user.username}</span>
            <Button size="sm" variant="ghost" onClick={scope.onSignOut}>
              退出登录
            </Button>
          </div>
        </header>
        <main className="quick-main">
          <div className="quick-heading">
            <h1>快速问答</h1>
            <div className="quick-tools">
              <Select
                label="知识库"
                value={scope.libraryId}
                onChange={scope.setLibraryId}
                options={scope.session.libraries.map((library) => ({
                  value: library.id,
                  label: library.name,
                }))}
              />
              <Button variant="outline" disabled={!!pending} onClick={newConversation}>
                <Plus size={15} /> 新会话
              </Button>
            </div>
          </div>
          <div className="quick-conversation">
            {!turns.length && !pending && connection === 'ready' && (
              <p className="quick-empty">从所选知识库提问，答案下方可以打开原文和提交反馈。</p>
            )}
            {turns.map(({ question: asked, answer }) => (
              <article key={answer.turn_id} className="quick-turn" aria-label={asked}>
                <h2>{asked}</h2>
                <div className="quick-response">
                  {answer.status === 'answered' ? (
                    answer.blocks.map((block, index) => (
                      <p key={index}>
                        {block.text}{' '}
                        {block.citations.map((id) => (
                          <Citation
                            key={id}
                            id={id}
                            turnId={answer.turn_id}
                            onAccessLost={scope.onAccessLost}
                          />
                        ))}
                      </p>
                    ))
                  ) : (
                    <p>{answer.message}</p>
                  )}
                  <footer className="quick-turn-footer">
                    <small>{answer.total_seconds.toFixed(1)} 秒</small>
                    {answer.status === 'answered' && (
                      <AnswerFeedback answer={answer} onAccessLost={scope.onAccessLost} />
                    )}
                  </footer>
                </div>
              </article>
            ))}
            {pending && (
              <article className="quick-turn">
                <h2>{pending}</h2>
                <div className="quick-response" role="status">
                  正在检索资料并生成答案…
                </div>
              </article>
            )}
          </div>
          <form className="quick-composer" ref={composer} onSubmit={(event) => void submit(event)}>
            {error && (
              <p role="alert" className="quick-error">
                {error}
              </p>
            )}
            {connection === 'checking' && <p role="status">正在检查问答服务…</p>}
            {connection === 'disabled' && <p role="status">服务尚未启用问答生成。</p>}
            {connection === 'offline' && (
              <p role="alert">
                暂时无法连接问答服务。{' '}
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    setConnection('checking');
                    setAttempt((value) => value + 1);
                  }}
                >
                  重新检查
                </Button>
              </p>
            )}
            <div className="input-wrap">
              <textarea
                ref={input}
                aria-label="问答问题"
                value={question}
                readOnly={!!pending}
                maxLength={2000}
                placeholder={turns.length ? '继续追问…' : '输入你想查的问题…'}
                onChange={(event) => {
                  const value = event.target.value;
                  if (submission.current?.query !== value.trim()) submission.current = null;
                  setQuestion(value);
                }}
                onKeyDown={(event) => {
                  if (
                    event.key === 'Enter' &&
                    !event.shiftKey &&
                    !event.nativeEvent.isComposing &&
                    event.keyCode !== 229
                  ) {
                    event.preventDefault();
                    event.currentTarget.form?.requestSubmit();
                  }
                }}
              />
              <Button
                type="submit"
                disabled={!question.trim() || !!pending || connection !== 'ready'}
              >
                <ArrowUp size={16} /> {turns.length ? '发送追问' : '发送问题'}
              </Button>
            </div>
          </form>
        </main>
      </div>
    </>
  );
}
