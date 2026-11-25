import { useEffect, useRef, useState } from 'react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { draftSchema, messages, type Draft } from '../lib/libraryImport';
import { Button } from './ui';

const sourceSchema = z.object({ id: z.string(), name: z.string() });
const catalogSchema = z.object({
  sources: z.array(sourceSchema),
  batches: z.array(z.object({ id: z.string(), source_id: z.string(), created_at: z.string() })),
});
const filesSchema = z.object({
  ordinal: z.number(),
  path: z.string(),
  size: z.number(),
  status: z.enum(['awaiting_upload', 'queued', 'processing', 'ready', 'failed']),
  attempts: z.number(),
  error: z.string().nullable(),
  has_original: z.boolean(),
  changes: z.enum(['added', 'updated', 'unchanged']).nullable(),
  document_id: z.string(),
});
const batchSchema = z.object({
  id: z.string(),
  source_id: z.string(),
  source_name: z.string(),
  base_generation: z.number(),
  files: z.array(filesSchema),
});
type Batch = z.infer<typeof batchSchema>;
type Catalog = z.infer<typeof catalogSchema>;
type LocalFile = { path: string; file: File };
type Selection = { name: string; files: LocalFile[]; ignored: number; id: string; source: string };

const statuses = {
  awaiting_upload: '待上传',
  queued: '排队中',
  processing: '解析中',
  ready: '可预览',
  failed: '解析失败',
};
const changes = { added: '新增', updated: '更新', unchanged: '未变化' };

function newId() {
  return crypto.randomUUID().replaceAll('-', '');
}

async function request(path: string, init?: RequestInit) {
  const response = await fetch(path, { cache: 'no-store', ...init });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const code = data?.code ?? 'import_unavailable';
    const file = typeof data?.filename === 'string' ? data.filename + ' · ' : '';
    throw new ApiError(code, file + (messages[code] ?? '操作未确认，请重试。'), response.status);
  }
  return response;
}

function post(body?: unknown): RequestInit {
  return body
    ? {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      }
    : { method: 'POST' };
}

function selectionFrom(files: File[], source: string): Selection | undefined {
  if (!files.length) return undefined;
  const name = files[0].webkitRelativePath.split('/')[0];
  const supported = files
    .filter((file) => /\.(md|txt|pdf|docx|xlsx|png|jpe?g)$/i.test(file.name))
    .map((file) => ({
      path: file.webkitRelativePath.slice(name.length + 1).normalize('NFC'),
      file,
    }));
  return {
    name,
    files: supported,
    ignored: files.length - supported.length,
    id: newId(),
    source: source || newId(),
  };
}

export function DirectoryIngestion({
  library,
  documents,
  generation,
  disabled,
  onBusy,
  onDraft,
  onRefresh,
}: {
  library: string;
  documents: { id: string; name: string }[];
  generation: number;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
  onDraft: (draft: Draft) => void;
  onRefresh: () => void;
}) {
  const prefix = '/api/admin/directory-ingestion/' + encodeURIComponent(library);
  const [catalog, setCatalog] = useState<Catalog>();
  const [source, setSource] = useState('');
  const [selection, setSelection] = useState<Selection>();
  const [batchId, setBatchId] = useState('');
  const [batch, setBatch] = useState<Batch>();
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [resume, setResume] = useState(false);
  const [skipFailed, setSkipFailed] = useState(false);
  const [remove, setRemove] = useState<string[]>([]);
  const [preview, setPreview] = useState<{ path: string; text: string }>();
  const [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const active = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    void request(prefix, { signal: controller.signal })
      .then(async (response) => catalogSchema.parse(await response.json()))
      .then((value) => {
        setCatalog(value);
        setBatchId((former) => former || value.batches[0]?.id || '');
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '无法读取目录来源。');
      });
    return () => controller.abort();
  }, [prefix, revision]);

  useEffect(() => {
    if (!batchId) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await request(prefix + '/batches/' + batchId, {
          signal: controller.signal,
        });
        const value = batchSchema.parse(await response.json());
        if (controller.signal.aborted) return;
        setBatch(value);
        if (
          value.files.some((file) =>
            ['awaiting_upload', 'queued', 'processing'].includes(file.status),
          )
        )
          timer = setTimeout(() => void poll(), 1000);
      } catch (err) {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '无法读取目录批次。');
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [prefix, batchId, revision, generation]);

  function chooseBatch(id: string) {
    if (id !== batchId) setBatch(undefined);
    setBatchId(id);
    setResume(false);
    setSelection(undefined);
    setSkipFailed(false);
    setRemove([]);
    setPreview(undefined);
    if (input.current) input.current.value = '';
  }

  async function perform(operation: () => Promise<void>) {
    if (active.current || disabled) return;
    active.current = true;
    setBusy(true);
    onBusy(true);
    setError('');
    try {
      await operation();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '操作未确认，请重试。');
    } finally {
      active.current = false;
      setBusy(false);
      onBusy(false);
    }
  }

  async function upload() {
    if (!selection || !selection.files.length) return;
    const selected = selection;
    await perform(async () => {
      let id = selected.id;
      let pending = selected.files.map(({ path, file }, ordinal) => ({ path, file, ordinal }));
      try {
        if (resume && batch) {
          id = batch.id;
          const chosen = new Map(pending.map(({ path, file }) => [path, file]));
          pending = batch.files
            .filter((file) => file.status === 'awaiting_upload')
            .map(({ ordinal, path, size }) => {
              const file = chosen.get(path);
              if (!file || file.size !== size)
                throw new ApiError('upload_size_mismatch', path + ' · 请重新选择原来的文件夹。');
              return { ordinal, path, file };
            });
        } else {
          if (!source)
            await request(prefix + '/sources/' + selected.source, post({ name: selected.name }));
          await request(
            prefix + '/batches/' + id,
            post({
              source_id: selected.source,
              files: pending.map(({ path, file }) => ({ path, size: file.size })),
            }),
          );
          if (id !== batchId) {
            setBatch(undefined);
            setRemove([]);
            setSkipFailed(false);
            setPreview(undefined);
          }
          setBatchId(id);
          setSource(selected.source);
        }
        for (const { file, ordinal } of pending)
          await request(prefix + '/batches/' + id + '/files/' + ordinal, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/octet-stream' },
            body: file,
          });
        setResume(false);
        setSelection(undefined);
        if (input.current) input.current.value = '';
      } finally {
        setRevision((value) => value + 1);
      }
    });
  }

  async function retry() {
    if (!batch) return;
    await perform(async () => {
      await request(prefix + '/batches/' + batch.id + '/retry', post());
      setSkipFailed(false);
      setRevision((value) => value + 1);
    });
  }

  async function prepare() {
    if (!batch) return;
    await perform(async () => {
      const response = await request(
        prefix + '/batches/' + batch.id + '/prepare',
        post({ base_generation: batch.base_generation, skip_failed: skipFailed, remove }),
      );
      onDraft(draftSchema.parse(await response.json()));
    });
  }

  const unavailable = disabled || busy;
  const stale = batch?.base_generation !== generation;
  const uploadPending = batch?.files.some((file) => file.status === 'awaiting_upload');
  const parsing = batch?.files.some((file) => ['queued', 'processing'].includes(file.status));
  const failed = batch?.files.some((file) => file.status === 'failed');
  const hasChanges = batch?.files.some((file) => file.changes && file.changes !== 'unchanged');
  const uploadedIds = new Set(batch?.files.map((file) => file.document_id));
  const removals = batch
    ? documents.filter(
        (item) =>
          item.id.startsWith('directory-' + batch.source_id + ':') && !uploadedIds.has(item.id),
      )
    : [];

  return (
    <section className="library-import-preview library-import" aria-label="目录导入">
      <h3>目录导入</h3>
      <label>
        目录来源
        <select
          value={source}
          disabled={unavailable || resume}
          onChange={(event) => {
            setSource(event.target.value);
            setSelection(undefined);
            if (input.current) input.current.value = '';
          }}
        >
          <option value="">新目录来源</option>
          {catalog?.sources.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        {resume ? '重新选择原文件夹' : '选择文件夹'}
        <input
          ref={(element) => {
            input.current = element;
            element?.setAttribute('webkitdirectory', '');
          }}
          type="file"
          disabled={!catalog || unavailable}
          onChange={(event) => {
            setError('');
            setSelection(selectionFrom(Array.from(event.target.files ?? []), source));
          }}
        />
      </label>
      {selection && (
        <p className="muted">
          {selection.name} · {selection.files.length} 个支持的文件
          {selection.ignored > 0 && '（旧版 .doc/.xls 请转换为 .docx/.xlsx）'}
          {selection.ignored > 0 && ' · 跳过 ' + selection.ignored + ' 个其他格式'}
        </p>
      )}
      <div className="library-import-actions">
        <Button
          type="button"
          disabled={!selection?.files.length || unavailable}
          onClick={() => void upload()}
        >
          {resume ? '补传待上传文件' : '上传文件夹'}
        </Button>
        {resume && (
          <Button
            type="button"
            variant="ghost"
            disabled={unavailable}
            onClick={() => setResume(false)}
          >
            新建上传批次
          </Button>
        )}
      </div>
      {catalog?.batches.length ? (
        <label>
          目录批次
          <select
            value={batchId}
            disabled={unavailable}
            onChange={(event) => chooseBatch(event.target.value)}
          >
            {catalog.batches.map((item) => (
              <option key={item.id} value={item.id}>
                {catalog.sources.find((source) => source.id === item.source_id)?.name}
                {' · ' + new Date(item.created_at).toLocaleString()}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {error && <p role="alert">{error}</p>}
      {batch && (
        <>
          <ul>
            {batch.files.map((file) => (
              <li key={file.ordinal}>
                <div>
                  <span>{file.path}</span>
                  <div className="library-import-actions">
                    {file.has_original && (
                      <a
                        href={
                          prefix + '/batches/' + batch.id + '/files/' + file.ordinal + '/review'
                        }
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        核对原件与解析结果
                      </a>
                    )}
                    {file.has_original && (
                      <a
                        href={
                          prefix + '/batches/' + batch.id + '/files/' + file.ordinal + '/original'
                        }
                      >
                        下载原件
                      </a>
                    )}
                    {file.status === 'ready' && (
                      <Button
                        variant="ghost"
                        size="sm"
                        type="button"
                        disabled={unavailable}
                        onClick={() =>
                          void perform(async () => {
                            const response = await request(
                              prefix +
                                '/batches/' +
                                batch.id +
                                '/files/' +
                                file.ordinal +
                                '/preview',
                            );
                            setPreview({ path: file.path, text: await response.text() });
                          })
                        }
                      >
                        查看解析文本
                      </Button>
                    )}
                  </div>
                </div>
                <span>
                  {file.changes ? changes[file.changes] : statuses[file.status]}
                  {file.error && ' · ' + (messages[file.error] ?? file.error)}
                </span>
              </li>
            ))}
          </ul>
          {preview && (
            <section aria-label="解析文本">
              <h4>{preview.path}</h4>
              <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{preview.text}</pre>
            </section>
          )}
          {!uploadPending &&
            !parsing &&
            removals.map((item) => (
              <label key={item.id} className="library-document-choice">
                <input
                  type="checkbox"
                  checked={remove.includes(item.id)}
                  disabled={unavailable}
                  onChange={(event) =>
                    setRemove((items) =>
                      event.target.checked
                        ? [...items, item.id]
                        : items.filter((id) => id !== item.id),
                    )
                  }
                />
                移除 {item.name}
              </label>
            ))}
          {failed && (
            <label className="library-document-choice">
              <input
                type="checkbox"
                checked={skipFailed}
                disabled={unavailable}
                onChange={(event) => setSkipFailed(event.target.checked)}
              />
              只准备成功项，保留失败项的旧版
            </label>
          )}
          {!uploadPending && !parsing && !failed && !hasChanges && !remove.length && (
            <p role="status">这批文件与当前版本相同。</p>
          )}
          <div className="library-import-actions">
            {uploadPending && !resume && (
              <Button
                type="button"
                disabled={unavailable}
                onClick={() => {
                  setSelection(undefined);
                  if (input.current) input.current.value = '';
                  setResume(true);
                }}
              >
                继续上传
              </Button>
            )}
            {failed && (
              <Button type="button" disabled={unavailable} onClick={() => void retry()}>
                重试失败项
              </Button>
            )}
            <Button
              type="button"
              disabled={
                unavailable ||
                stale ||
                uploadPending ||
                parsing ||
                (failed && !skipFailed) ||
                (!hasChanges && !remove.length)
              }
              onClick={() => void prepare()}
            >
              准备发布
            </Button>
            <Button
              type="button"
              variant="ghost"
              disabled={unavailable}
              onClick={() => {
                setRevision((value) => value + 1);
                onRefresh();
              }}
            >
              刷新批次与版本
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
