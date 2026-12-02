import { useEffect, useRef, useState, type FormEvent } from 'react';
import { ExternalLink, FileSearch, MessageSquareWarning, RotateCw } from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { draftSchema, importRequest, messages, type Draft } from '../lib/libraryImport';
import { LibraryFacts, LibraryFooter, LibraryPane, LibraryStatus } from './LibraryLayout';
import { Button } from './ui';

const reasons = { incorrect_answer: '答错了', unsupported_citation: '引用不支持' };
const actions = { source: '更新源文件', parse: '纠正解析片段', faq: '发布有依据的 FAQ' };
const reportSchema = z.object({
  id: z.string(),
  question: z.string(),
  feedback: z.enum(['incorrect_answer', 'unsupported_citation']),
  feedback_at: z.string(),
  correction_version: z.string().nullable(),
});
const queueSchema = z.object({ items: z.array(reportSchema), has_more: z.boolean() });
const detailSchema = reportSchema.extend({
  correction_action: z.enum(['source', 'parse', 'faq']).nullable(),
  library_release: z.string().nullable(),
  library_snapshot: z.string(),
  current: z.object({ version: z.string().nullable(), generation: z.number() }),
  blocks: z.array(z.object({ text: z.string(), citations: z.array(z.number()) })),
  sources: z.array(
    z.object({
      citation_id: z.number(),
      title: z.string(),
      text: z.string(),
      source_url: z.string().nullable(),
      original_url: z.string().nullable(),
      current: z.boolean(),
      can_ground_faq: z.boolean(),
      can_edit: z.boolean(),
    }),
  ),
});
const blockSchema = z.object({ label: z.string(), text: z.string(), generation: z.number() });
const pageSize = 20;

function errorText(error: unknown) {
  return error instanceof ApiError ? error.message : '纠错记录暂时不可用，请重试。';
}

export function KnowledgeCorrections({
  path,
  onBusy,
  onDraft,
  onSourceUpdate,
  onUpload,
}: {
  path: string;
  onBusy: (busy: boolean) => void;
  onDraft: (draft: Draft) => void;
  onSourceUpdate?: (() => void) | undefined;
  onUpload: () => void;
}) {
  const [handled, setHandled] = useState(false);
  const [offset, setOffset] = useState(0);
  const [revision, setRevision] = useState(0);
  const [queue, setQueue] = useState<z.infer<typeof queueSchema>>();
  const [selected, setSelected] = useState<string>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void importRequest(queueSchema, path + '?handled=' + handled + '&offset=' + offset, {
      signal: controller.signal,
    })
      .then((result) => {
        if (!controller.signal.aborted) setQueue(result);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorText(err));
      });
    return () => controller.abort();
  }, [path, handled, offset, revision]);

  function reload(showHandled = handled, nextOffset = offset) {
    setHandled(showHandled);
    setOffset(nextOffset);
    setQueue(undefined);
    setSelected(undefined);
    setError('');
    setRevision((value) => value + 1);
  }

  return (
    <div className="library-grid correction-grid">
      <LibraryPane icon={MessageSquareWarning} title="反馈列表">
        <div className="library-toolbar">
          <nav className="library-segment" aria-label="反馈状态">
            <Button
              size="sm"
              variant="ghost"
              aria-pressed={!handled}
              disabled={busy}
              onClick={() => reload(false, 0)}
            >
              待处理
            </Button>
            <Button
              size="sm"
              variant="ghost"
              aria-pressed={handled}
              disabled={busy}
              onClick={() => reload(true, 0)}
            >
              已处理
            </Button>
          </nav>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => reload()}>
            <RotateCw size={14} /> 刷新
          </Button>
        </div>
        {error && (
          <p className="library-body" role="alert">
            {error}
          </p>
        )}
        {!queue && !error && (
          <p className="library-body" role="status">
            正在读取反馈…
          </p>
        )}
        {queue?.items.length === 0 && (
          <p className="library-body muted">此页没有{handled ? '已处理' : '待处理'}反馈。</p>
        )}
        <ul className="library-list">
          {queue?.items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                className="library-row"
                disabled={busy}
                aria-pressed={selected === item.id}
                onClick={() => setSelected(item.id)}
              >
                <span className="library-row-title">
                  <strong>{item.question}</strong>
                  <small className="muted">
                    {new Date(item.feedback_at).toLocaleString('zh-CN')}
                  </small>
                </span>
                <span className="library-row-end">
                  <LibraryStatus tone={handled ? 'success' : 'warning'}>
                    {reasons[item.feedback]}
                  </LibraryStatus>
                </span>
              </button>
            </li>
          ))}
        </ul>
        {(Boolean(offset) || queue?.has_more) && (
          <LibraryFooter>
            <Button
              variant="ghost"
              disabled={busy || offset === 0}
              onClick={() => reload(handled, offset - pageSize)}
            >
              上一页
            </Button>
            <Button
              variant="ghost"
              disabled={busy || !queue?.has_more}
              onClick={() => reload(handled, offset + pageSize)}
            >
              下一页
            </Button>
          </LibraryFooter>
        )}
      </LibraryPane>
      <LibraryPane icon={FileSearch} title="核对与处理" inspector>
        {selected ? (
          <CorrectionDetail
            key={selected}
            path={path + '/' + selected}
            onBusy={(value) => {
              setBusy(value);
              onBusy(value);
            }}
            onDraft={onDraft}
            onResolved={() => reload(true, 0)}
            onSourceUpdate={onSourceUpdate}
            onUpload={onUpload}
          />
        ) : (
          <p className="library-body muted">选择反馈，查看该轮答案及引用。</p>
        )}
      </LibraryPane>
    </div>
  );
}

function CorrectionDetail({
  path,
  onBusy,
  onDraft,
  onResolved,
  onSourceUpdate,
  onUpload,
}: {
  path: string;
  onBusy: (busy: boolean) => void;
  onDraft: (draft: Draft) => void;
  onResolved: () => void;
  onSourceUpdate?: (() => void) | undefined;
  onUpload: () => void;
}) {
  const [detail, setDetail] = useState<z.infer<typeof detailSchema>>();
  const [citationId, setCitationId] = useState(0);
  const [action, setAction] = useState<keyof typeof actions>('source');
  const [block, setBlock] = useState<z.infer<typeof blockSchema>>();
  const [blockError, setBlockError] = useState('');
  const [question, setQuestion] = useState('');
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const pending = useRef<{ payload: string; version: string } | undefined>(undefined);

  useEffect(() => {
    const controller = new AbortController();
    void importRequest(detailSchema, path, { signal: controller.signal })
      .then((result) => {
        if (controller.signal.aborted) return;
        setDetail(result);
        setCitationId(result.sources[0]?.citation_id ?? 0);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorText(err));
      });
    return () => controller.abort();
  }, [path, revision]);

  const citation = detail?.sources.find((item) => item.citation_id === citationId);
  const generation = detail?.current.generation;
  useEffect(() => {
    if (action !== 'parse' || !citation?.can_edit) return;
    const controller = new AbortController();
    void importRequest(blockSchema, path + '/citations/' + citationId + '/block', {
      signal: controller.signal,
    })
      .then((value) => {
        if (controller.signal.aborted) return;
        if (value.generation !== generation) {
          setBlockError(messages.stale_library_release);
          return;
        }
        setBlock(value);
        setText(value.text);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setBlockError(errorText(err));
      });
    return () => controller.abort();
  }, [action, citation, citationId, generation, path]);

  function selectAction(next: keyof typeof actions) {
    setBlock(undefined);
    setBlockError('');
    setText('');
    setError('');
    setAction(next);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !detail) return;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      const base = { feedback_at: detail.feedback_at, base_generation: detail.current.generation };
      if (action === 'source') {
        await importRequest(z.null(), path + '/source', { method: 'POST', body: base });
        onResolved();
      } else {
        const body = {
          change: {
            ...base,
            action,
            citation_id: citationId,
            text,
            ...(action === 'faq' ? { question } : {}),
          },
        };
        const payload = JSON.stringify(body);
        if (pending.current?.payload !== payload) {
          pending.current = {
            payload,
            version: 'import-' + crypto.randomUUID().replaceAll('-', ''),
          };
        }
        onDraft(
          await importRequest(draftSchema, path + '/drafts/' + pending.current.version, {
            method: 'POST',
            body,
          }),
        );
      }
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
      onBusy(false);
    }
  }

  const refresh = () => {
    selectAction('source');
    setDetail(undefined);
    setRevision((value) => value + 1);
  };
  if (!detail) {
    return (
      <div className="library-body">
        {error ? (
          <>
            <p role="alert">{error}</p>
            <Button variant="ghost" onClick={refresh}>
              重新读取
            </Button>
          </>
        ) : (
          <p role="status">正在读取反馈详情…</p>
        )}
      </div>
    );
  }
  const original =
    citation?.original_url ??
    (citation?.source_url && /^https?:\/\//i.test(citation.source_url)
      ? citation.source_url
      : null);
  const canRecord = detail.current.version && detail.current.version !== detail.library_release;
  return (
    <div className="library-body correction-detail">
      <LibraryFacts
        items={[
          ['反馈', reasons[detail.feedback]],
          ['回答版本', detail.library_release ?? detail.library_snapshot],
          ['当前版本', detail.current.version ?? '尚未发布'],
        ]}
      />
      {detail.correction_action && (
        <p>
          <LibraryStatus tone="success">已处理</LibraryStatus> {actions[detail.correction_action]} ·{' '}
          {detail.correction_version}
        </p>
      )}
      <section>
        <h3>问题</h3>
        <p className="correction-text">{detail.question}</p>
      </section>
      <section>
        <h3>当时的答案</h3>
        {detail.blocks.map((item, index) => (
          <p key={index} className="correction-text">
            {item.text}{' '}
            {item.citations.map((id) => (
              <button
                type="button"
                className="correction-reference"
                disabled={busy}
                key={id}
                onClick={() => {
                  if (id !== citationId) {
                    setCitationId(id);
                    selectAction('source');
                  }
                }}
                aria-label={'查看引用 ' + id}
              >
                [{id}]
              </button>
            ))}
          </p>
        ))}
      </section>
      <section>
        <h3>
          <label htmlFor="correction-citation">当时的引用</label>
        </h3>
        {citation ? (
          <>
            <select
              id="correction-citation"
              value={citationId}
              disabled={busy}
              onChange={(event) => {
                setCitationId(Number(event.target.value));
                selectAction('source');
              }}
            >
              {detail.sources.map((item) => (
                <option key={item.citation_id} value={item.citation_id}>
                  [{item.citation_id}] {item.title}
                </option>
              ))}
            </select>
            <p className="correction-text">{citation.text}</p>
            {original && (
              <a className="library-inline" href={original} target="_blank" rel="noreferrer">
                <ExternalLink size={14} />{' '}
                {citation.original_url ? '打开版本原件' : '在来源中打开文档'}
              </a>
            )}
            {!citation.current && <p className="muted">无法在当前版本定位这条历史引用。</p>}
          </>
        ) : (
          <p className="muted">当时的回答没有保存引用。</p>
        )}
      </section>
      {!detail.correction_action && (
        <form className="correction-detail" onSubmit={(event) => void submit(event)}>
          <label>
            处理方式
            <select
              value={action}
              disabled={busy}
              onChange={(event) => selectAction(event.target.value as keyof typeof actions)}
            >
              <option value="source">{actions.source}</option>
              <option value="parse" disabled={!citation?.can_edit}>
                {actions.parse}
              </option>
              <option value="faq" disabled={!citation?.can_ground_faq}>
                {actions.faq}
              </option>
            </select>
          </label>
          {action === 'source' ? (
            <>
              <p className="muted">修正源文件并确认发布，再用同一问题核对新版引用。</p>
              <div className="library-actions">
                {onSourceUpdate && (
                  <Button type="button" variant="outline" disabled={busy} onClick={onSourceUpdate}>
                    去来源更新
                  </Button>
                )}
                <Button type="button" variant="outline" disabled={busy} onClick={onUpload}>
                  去上传资料
                </Button>
              </div>
            </>
          ) : action === 'parse' ? (
            block ? (
              <label>
                {block.label}
                <textarea
                  required
                  maxLength={4000}
                  value={text}
                  disabled={busy}
                  onChange={(event) => setText(event.target.value)}
                />
              </label>
            ) : blockError ? (
              <p role="alert">{blockError}</p>
            ) : (
              <p role="status">正在读取当前解析片段…</p>
            )
          ) : (
            <>
              <label>
                FAQ 问题
                <input
                  required
                  maxLength={500}
                  value={question}
                  disabled={busy}
                  onChange={(event) => setQuestion(event.target.value)}
                />
              </label>
              <label>
                FAQ 答案
                <textarea
                  required
                  maxLength={4000}
                  value={text}
                  disabled={busy}
                  onChange={(event) => setText(event.target.value)}
                />
              </label>
              <p className="muted">
                所选引用会随 FAQ 发布。请核对引用是否支持答案，并确认库内读者可以看到这些内容。
              </p>
            </>
          )}
          {error && <p role="alert">{error}</p>}
          <div className="library-actions">
            <Button
              type="submit"
              disabled={
                busy ||
                (action === 'source'
                  ? !canRecord
                  : !text.trim() ||
                    (action === 'parse' ? !block || text.trim() === block.text : !question.trim()))
              }
            >
              {busy ? '正在处理…' : action === 'source' ? '记录已处理' : '准备发布预览'}
            </Button>
            <Button type="button" variant="ghost" disabled={busy} onClick={refresh}>
              刷新详情
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
