import { useEffect, useRef, useState, type FormEvent } from 'react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { draftSchema, messages, type Draft } from '../lib/libraryImport';
import { Button } from './ui';

const sourceSchema = z.object({ id: z.string(), name: z.string() });
const githubSourceSchema = z.object({
  source_id: z.string(),
  name: z.string(),
  owner: z.string(),
  repository: z.string(),
  branch: z.string(),
  directory: z.string(),
  last_checked: z.string().nullable(),
  error: z.string().nullable(),
  isolated: z.boolean(),
  access_rechecked: z.boolean(),
  batch: z.string().nullable(),
  captured_commit: z.string().nullable(),
  published_commit: z.string().nullable(),
  pending_commit: z.string().nullable(),
  queued: z.boolean(),
});
const feishuSourceSchema = githubSourceSchema
  .pick({
    source_id: true,
    name: true,
    last_checked: true,
    error: true,
    isolated: true,
    access_rechecked: true,
    batch: true,
    queued: true,
  })
  .extend({
    kind: z.enum(['wiki', 'drive']),
    captured_revision: z.string().nullable(),
    published_revision: z.string().nullable(),
    error_step: z.string().nullable(),
    error_path: z.string().nullable(),
    in_progress: z.boolean(),
    pending_errors: z.array(z.object({ path: z.string(), step: z.string(), error: z.string() })),
  });
const catalogSchema = z.object({
  github: z.array(githubSourceSchema).default([]),
  feishu: z.array(feishuSourceSchema).default([]),
  isolated: z.boolean().default(false),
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
  mounts: z.array(z.object({ id: z.string(), path: z.string() })).nullish(),
});
const batchSchema = z.object({
  id: z.string(),
  source_id: z.string(),
  source_name: z.string(),
  base_generation: z.number(),
  files: z.array(filesSchema),
  remote_commit: z.string().nullable().optional(),
  remote_kind: z.literal('feishu').nullish(),
  remote_skipped: z.array(z.object({ path: z.string(), reason: z.string() })).default([]),
  removals: z.array(z.object({ id: z.string(), name: z.string() })).default([]),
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
const feishuSteps: Record<string, string> = {
  list: '列目录',
  read: '读正文或表格',
  download: '下载附件',
  verify: '复核清单',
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
  isolated,
  onBusy,
  onDraft,
  onRefresh,
}: {
  library: string;
  documents: { id: string; name: string }[];
  generation: number;
  disabled: boolean;
  isolated: boolean;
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
  const githubSourceId = useRef<string | null>(null);
  const feishuSourceId = useRef<string | null>(null);
  const refreshParent = useRef(onRefresh);
  useEffect(() => {
    refreshParent.current = onRefresh;
  }, [onRefresh]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await request(prefix, { signal: controller.signal });
        const value = catalogSchema.parse(await response.json());
        if (controller.signal.aborted) return;
        setCatalog(value);
        setBatchId((former) => (value.isolated ? '' : former || value.batches[0]?.id || ''));
        if (value.isolated) {
          setBatch(undefined);
          setPreview(undefined);
        }
        if (isolated !== value.isolated) refreshParent.current();
      } catch (err: unknown) {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '无法读取资料来源。');
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void poll(), 5000);
      }
    }
    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [prefix, revision, isolated]);

  useEffect(() => {
    if (!batchId || catalog?.isolated) return;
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
  }, [prefix, batchId, revision, generation, catalog?.isolated]);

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
        post({
          base_generation: batch.base_generation,
          skip_failed: skipFailed,
          remove: batch.remote_commit ? batch.removals.map((item) => item.id) : remove,
        }),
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
  const removals = batch?.remote_commit
    ? batch.removals
    : batch
      ? documents.filter(
          (item) =>
            item.id.startsWith('directory-' + batch.source_id + ':') && !uploadedIds.has(item.id),
        )
      : [];

  async function command(
    provider: 'github' | 'feishu',
    sourceId: string,
    action: 'sync' | 'isolate' | 'restore',
  ) {
    await perform(async () => {
      await request(prefix + '/' + provider + '/' + sourceId + '/' + action, post());
      setRevision((value) => value + 1);
      if (action !== 'sync') onRefresh();
    });
  }

  async function connect(event: FormEvent<HTMLFormElement>, provider: 'github' | 'feishu') {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    await perform(async () => {
      const config = Object.fromEntries(fields);
      const sourceId = provider === 'github' ? githubSourceId : feishuSourceId;
      const githubIds =
        provider === 'github'
          ? {
              installation: Number(config.installation),
              repository_id: Number(config.repository_id),
            }
          : {};
      await request(
        prefix + '/' + provider + '/' + (sourceId.current ??= newId()),
        post({
          ...config,
          ...githubIds,
          interval_seconds: Number(config.interval_seconds),
          readers_confirmed: config.readers_confirmed === 'on',
        }),
      );
      sourceId.current = null;
      form.reset();
      setRevision((value) => value + 1);
    });
  }

  const blocked = isolated || catalog?.isolated;
  const staleRemote =
    !!batch?.remote_commit &&
    catalog?.[batch.remote_kind ?? 'github'].find((item) => item.source_id === batch.source_id)
      ?.batch !== batch.id;
  const removalCount = batch?.remote_commit ? removals.length : remove.length;
  const pendingChanges =
    removalCount +
    (batch?.files.filter((file) => file.changes === 'added' || file.changes === 'updated').length ??
      0);

  function sourceActions(
    provider: 'github' | 'feishu',
    item: z.infer<typeof githubSourceSchema> | z.infer<typeof feishuSourceSchema>,
  ) {
    return (
      <div className="library-import-actions">
        <Button
          type="button"
          disabled={unavailable || item.queued}
          onClick={() => void command(provider, item.source_id, 'sync')}
        >
          {item.isolated ? '重新核对权限' : '立即核对'}
        </Button>
        {item.batch && (
          <Button type="button" disabled={unavailable} onClick={() => chooseBatch(item.batch!)}>
            查看最新差异
          </Button>
        )}
        {!item.isolated && (
          <Button
            type="button"
            variant="ghost"
            disabled={unavailable}
            onClick={() => void command(provider, item.source_id, 'isolate')}
          >
            隔离知识库
          </Button>
        )}
        {item.isolated && item.access_rechecked && (
          <Button
            type="button"
            disabled={unavailable}
            onClick={() => {
              if (window.confirm('请确认当前知识库成员仍获准查看此来源的所有历史原件与调查。'))
                void command(provider, item.source_id, 'restore');
            }}
          >
            确认恢复访问
          </Button>
        )}
      </div>
    );
  }

  return (
    <section className="library-import-preview library-import" aria-label="知识来源">
      <section aria-label="GitHub 接入">
        <h3>GitHub 接入</h3>
        {blocked && <p role="alert">知识库已隔离。资料、历史原件和保存的调查暂不可访问。</p>}
        {!blocked && (
          <details>
            <summary>连接 GitHub 仓库</summary>
            <form className="library-import" onSubmit={(event) => void connect(event, 'github')}>
              <label>
                来源名称
                <input name="name" required maxLength={150} />
              </label>
              <label>
                安装 ID
                <input name="installation" inputMode="numeric" pattern="[0-9]+" required />
              </label>
              <label>
                仓库 ID
                <input name="repository_id" inputMode="numeric" pattern="[0-9]+" required />
              </label>
              <label>
                所有者
                <input name="owner" required />
              </label>
              <label>
                仓库名
                <input name="repository" required />
              </label>
              <label>
                分支
                <input name="branch" required />
              </label>
              <label>
                仓库内目录
                <input name="directory" placeholder="留空表示仓库根目录" />
              </label>
              <label>
                核对间隔（秒）
                <input
                  name="interval_seconds"
                  type="number"
                  min={60}
                  max={86400}
                  defaultValue={300}
                  required
                />
              </label>
              <label className="library-document-choice">
                <input name="readers_confirmed" type="checkbox" required />
                我已核对目标库成员可访问此来源及其历史原件
              </label>
              <Button type="submit" disabled={unavailable}>
                连接只读来源
              </Button>
            </form>
          </details>
        )}
        {catalog?.github.map((item) => (
          <div key={item.source_id}>
            <h4>{item.name}</h4>
            <p>
              {item.owner}/{item.repository} · {item.branch} · {item.directory || '仓库根目录'}
            </p>
            <p>
              最后成功核对{' '}
              {item.last_checked ? new Date(item.last_checked).toLocaleString() : '待核对'}
            </p>
            {item.captured_commit && (
              <p>
                已采集 <code>{item.captured_commit}</code>
              </p>
            )}
            {item.published_commit && (
              <p>
                当前库版本已发布 <code>{item.published_commit}</code>
              </p>
            )}
            {item.error && <p role="status">{messages[item.error] ?? item.error}</p>}
            {item.queued && !item.error && <p role="status">等待或正在核对</p>}
            {sourceActions('github', item)}
          </div>
        ))}
      </section>
      <section aria-label="飞书接入">
        <h3>飞书接入</h3>
        {!blocked && (
          <details>
            <summary>连接飞书资料</summary>
            <form className="library-import" onSubmit={(event) => void connect(event, 'feishu')}>
              <label>
                来源名称
                <input name="name" maxLength={150} required />
              </label>
              <label>
                入口类型
                <select name="kind">
                  <option value="wiki">Wiki 子树</option>
                  <option value="drive">云盘文件夹</option>
                </select>
              </label>
              <label>
                应用 ID
                <input name="app_id" pattern="[A-Za-z0-9_\u002D]+" maxLength={128} required />
              </label>
              <label>
                根节点或文件夹 Token
                <input name="root_token" pattern="[A-Za-z0-9_\u002D]+" maxLength={128} required />
              </label>
              <label>
                租户文档域名
                <input name="web_host" placeholder="例如 example.feishu.cn" required />
              </label>
              <label>
                核对间隔（秒）
                <input
                  name="interval_seconds"
                  type="number"
                  min={60}
                  max={86400}
                  defaultValue={300}
                  required
                />
              </label>
              <label className="library-document-choice">
                <input name="readers_confirmed" type="checkbox" required />
                我已核对目标库成员可访问此来源及其历史原件
              </label>
              <Button type="submit" disabled={unavailable}>
                连接只读来源
              </Button>
            </form>
          </details>
        )}
        {catalog?.feishu.map((item) => (
          <div key={item.source_id}>
            <h4>{item.name}</h4>
            <p>
              {item.kind === 'wiki' ? 'Wiki 子树' : '云盘文件夹'} · 最后成功核对{' '}
              {item.last_checked ? new Date(item.last_checked).toLocaleString() : '待核对'}
            </p>
            {item.captured_revision && (
              <p>
                已采集 <code>{item.captured_revision}</code>
              </p>
            )}
            {item.published_revision && (
              <p>
                当前库版本已发布 <code>{item.published_revision}</code>
              </p>
            )}
            {item.error && (
              <p role="status">
                {item.error_step && (feishuSteps[item.error_step] ?? item.error_step) + ' · '}
                {item.error_path && item.error_path + ' · '}
                {messages[item.error] ?? item.error}
              </p>
            )}
            {(item.queued || item.in_progress) && !item.error && (
              <p role="status">等待或正在核对</p>
            )}
            {item.pending_errors.length > 1 && (
              <ul aria-label="待补抓资料">
                {item.pending_errors.map(({ path, step, error }) => (
                  <li key={path + step}>
                    {path} · {feishuSteps[step] ?? step} · {messages[error] ?? error}
                  </li>
                ))}
              </ul>
            )}
            {sourceActions('feishu', item)}
          </div>
        ))}
      </section>
      {error && <p role="alert">{error}</p>}
      {!blocked && (
        <>
          <section aria-label="目录导入">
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
            {batch && (
              <>
                {batch.remote_commit && (
                  <p>
                    {batch.source_name} · 快照 <code>{batch.remote_commit}</code> · {pendingChanges}{' '}
                    项待审变更
                  </p>
                )}
                {staleRemote && <p role="status">已有较新的来源快照，请打开最新差异。</p>}
                <ul>
                  {batch.files.map((file) => (
                    <li key={file.ordinal}>
                      <div>
                        <span>{file.path}</span>
                        {file.mounts && file.mounts.length > 1 && (
                          <ul aria-label="飞书挂载位置">
                            {file.mounts.map((mount) => (
                              <li key={mount.id}>{mount.path}</li>
                            ))}
                          </ul>
                        )}
                        <div className="library-import-actions">
                          {file.has_original && (
                            <a
                              href={
                                prefix +
                                '/batches/' +
                                batch.id +
                                '/files/' +
                                file.ordinal +
                                '/review'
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
                                prefix +
                                '/batches/' +
                                batch.id +
                                '/files/' +
                                file.ordinal +
                                '/original'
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
                    <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                      {preview.text}
                    </pre>
                  </section>
                )}
                {batch.remote_skipped.length > 0 && (
                  <ul aria-label="跳过的来源资料">
                    {batch.remote_skipped.map(({ path, reason }) => (
                      <li key={path + ':' + reason}>
                        {path} · 已跳过{' '}
                        {{
                          lfs: 'Git LFS 指针',
                          symlink: '符号链接',
                          submodule: '子模块',
                        }[reason] ??
                          messages[reason] ??
                          reason.replace('feishu_unsupported:', '暂未支持的类型 ')}
                      </li>
                    ))}
                  </ul>
                )}
                {batch.remote_commit && removals.length > 0 && (
                  <ul aria-label="移除候选">
                    {removals.map((item) => (
                      <li key={item.id}>移除 {item.name}</li>
                    ))}
                  </ul>
                )}
                {!batch.remote_commit &&
                  !uploadPending &&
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
                {failed && !batch.remote_commit && (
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
                {!uploadPending && !parsing && !failed && !hasChanges && !removalCount && (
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
                      staleRemote ||
                      (failed && (!!batch.remote_commit || !skipFailed)) ||
                      (!hasChanges && !removalCount)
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
        </>
      )}
    </section>
  );
}
