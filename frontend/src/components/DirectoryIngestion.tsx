import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import {
  ArrowRight,
  ArrowUp,
  ChevronRight,
  Clock3,
  Download,
  ExternalLink,
  FileText,
  FileWarning,
  Files,
  FolderUp,
  Github,
  GitCompareArrows,
  GitPullRequest,
  ListChecks,
  Plus,
  RotateCw,
  ScanText,
  ShieldCheck,
  SlidersHorizontal,
  Waypoints,
} from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { draftSchema, importFailure, messages, type Draft } from '../lib/libraryImport';
import {
  DocumentIcon,
  LibraryFacts,
  LibraryFooter,
  LibraryPane,
  LibraryStatus,
  LibrarySteps,
  UploadPicker,
  type LibraryView,
} from './LibraryLayout';
import { Button } from './ui';
import { GitHubAppSettings, type GitHubAppProfile } from './GitHubAppSettings';
import { FeishuAppSettings, type FeishuAppProfile } from './FeishuAppSettings';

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
    app_id: z.string().optional(),
    use_saved_app: z.boolean().default(false),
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
    throw importFailure(response, data);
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

function selectionFrom(files: File[], source: string, folder = true): Selection | undefined {
  if (!files.length) return undefined;
  const name = folder ? files[0].webkitRelativePath.split('/')[0] : '本地文件';
  if (!folder) {
    const unsupported = files.find(
      (file) => !/\.(md|txt|pdf|docx|xlsx|png|jpe?g)$/i.test(file.name),
    );
    if (unsupported)
      throw new ApiError(
        'unsupported_file',
        unsupported.name + ' · 支持 MD、TXT、PDF、DOCX、XLSX、PNG 和 JPEG。',
      );
  }
  const supported = files
    .filter((file) => /\.(md|txt|pdf|docx|xlsx|png|jpe?g)$/i.test(file.name))
    .map((file) => ({
      path: (folder ? file.webkitRelativePath.slice(name.length + 1) : file.name).normalize('NFC'),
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
  libraryName,
  documents,
  generation,
  disabled,
  isolated,
  view,
  showFolder,
  tabs,
  uploadTabs,
  onView,
  onBatchContext,
  onIsolate,
  onBusy,
  onDraft,
  onRefresh,
}: {
  library: string;
  libraryName: string;
  documents: { id: string; name: string; chunks: number }[];
  generation: number;
  disabled: boolean;
  isolated: boolean;
  view: LibraryView;
  showFolder: boolean;
  tabs: ReactNode;
  uploadTabs: ReactNode;
  onView: (view: LibraryView) => void;
  onBatchContext: (context: string) => void;
  onIsolate: () => void;
  onBusy: (busy: boolean) => void;
  onDraft: (draft: Draft) => void;
  onRefresh: () => void;
}) {
  const prefix = '/api/admin/directory-ingestion/' + encodeURIComponent(library);
  const [catalog, setCatalog] = useState<Catalog>();
  const [source, setSource] = useState('');
  const [selectedSource, setSelectedSource] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [githubApps, setGitHubApps] = useState<GitHubAppProfile[]>([]);
  const [githubAppId, setGitHubAppId] = useState('');
  const [feishuApps, setFeishuApps] = useState<FeishuAppProfile[]>([]);
  const [feishuAppId, setFeishuAppId] = useState('');
  const [selection, setSelection] = useState<Selection>();
  useEffect(() => {
    setSelection(undefined);
    if (input.current) input.current.value = '';
  }, [showFolder]);
  const [batchId, setBatchId] = useState('');
  const [batch, setBatch] = useState<Batch>();
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [resume, setResume] = useState(false);
  const [skipFailed, setSkipFailed] = useState(false);
  const [remove, setRemove] = useState<string[]>([]);
  const [preview, setPreview] = useState<{ path: string; text: string }>();
  const [fileOrdinal, setFileOrdinal] = useState<number>();
  const [snapshot, setSnapshot] = useState<Batch>();
  const [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const active = useRef(false);
  const githubSourceId = useRef<string | null>(null);
  const feishuSourceId = useRef<string | null>(null);
  const parentActions = useRef({ onRefresh, onIsolate });
  useEffect(() => {
    parentActions.current = { onRefresh, onIsolate };
  }, [onRefresh, onIsolate]);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const response = await request(prefix, { signal: controller.signal });
        const value = catalogSchema.parse(await response.json());
        if (controller.signal.aborted) return;
        setCatalog(value);
        if (value.isolated) {
          setBatchId('');
          setBatch(undefined);
          setPreview(undefined);
          setSelection(undefined);
          setResume(false);
          setConnecting(false);
        }
        if (isolated !== value.isolated) {
          if (value.isolated) parentActions.current.onIsolate();
          parentActions.current.onRefresh();
        }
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

  useEffect(() => {
    if (!batch) return;
    const finished = batch.files.filter(
      (file) => file.status === 'ready' || file.status === 'failed',
    ).length;
    onBatchContext(
      batch.remote_commit
        ? batch.source_name + ' · 快照 ' + batch.remote_commit.slice(0, 10)
        : batch.source_name + ' · ' + finished + ' / ' + batch.files.length + ' 个文件处理完毕',
    );
  }, [batch, onBatchContext]);

  function chooseBatch(id: string) {
    if (id !== batchId) setBatch(undefined);
    setBatchId(id);
    setResume(false);
    setSelection(undefined);
    setSkipFailed(false);
    setRemove([]);
    setPreview(undefined);
    setFileOrdinal(undefined);
    onBatchContext('');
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
    if (!selection || !selection.files.length || blocked) return;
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
            setFileOrdinal(undefined);
          }
          setBatchId(id);
          setSource(selected.source);
        }
        onView('batch');
        onBatchContext(selected.name);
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
    if (!batch || blocked) return;
    await perform(async () => {
      await request(prefix + '/batches/' + batch.id + '/retry', post());
      setSkipFailed(false);
      setRevision((value) => value + 1);
    });
  }

  async function prepare() {
    if (!batch || blocked) return;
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
      if (action === 'isolate') onIsolate();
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
              app_id: config.app_id ? Number(config.app_id) : null,
            }
          : { use_saved_app: true };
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
      setConnecting(false);
      setRevision((value) => value + 1);
    });
  }

  const blocked = isolated || catalog?.isolated;
  const staleRemote =
    !!batch?.remote_commit &&
    catalog?.[batch.remote_kind ?? 'github'].find((item) => item.source_id === batch.source_id)
      ?.batch !== batch.id;
  const removalCount = batch?.remote_commit ? removals.length : remove.length;

  const sources = [
    ...(catalog?.github.map((item) => ({
      provider: 'github' as const,
      item,
      detail: item.owner + '/' + item.repository,
      scope: item.branch + ' / ' + (item.directory || '仓库根目录'),
      captured: item.captured_commit,
      published: item.published_commit,
      running: item.queued,
    })) ?? []),
    ...(catalog?.feishu.map((item) => ({
      provider: 'feishu' as const,
      item,
      detail: item.kind === 'wiki' ? 'Wiki 子树' : '云盘文件夹',
      scope: item.kind === 'wiki' ? 'Wiki 子树' : '云盘文件夹',
      captured: item.captured_revision,
      published: item.published_revision,
      running: item.queued || item.in_progress,
    })) ?? []),
  ];
  const inspected = sources.find(({ item }) => item.source_id === selectedSource) ?? sources[0];
  const snapshotId = view === 'sources' && !blocked && !connecting ? inspected?.item.batch : null;
  useEffect(() => {
    if (!snapshotId) return;
    const controller = new AbortController();
    void request(prefix + '/batches/' + snapshotId, { signal: controller.signal })
      .then(async (response) => {
        const value = batchSchema.parse(await response.json());
        if (!controller.signal.aborted) setSnapshot(value);
      })
      .catch(() => {
        if (!controller.signal.aborted) setSnapshot(undefined);
      });
    return () => controller.abort();
  }, [prefix, generation, snapshotId]);
  const snapshotChanges = snapshotId && snapshot?.id === snapshotId ? snapshot : undefined;
  const localBatches = catalog?.batches ?? [];
  const file =
    batch?.files.find((item) => item.ordinal === fileOrdinal) ??
    batch?.files.find((item) => item.status === 'failed') ??
    batch?.files[0];
  const failedCount = batch?.files.filter((item) => item.status === 'failed').length ?? 0;
  const readyCount = batch?.files.filter((item) => item.status === 'ready').length ?? 0;
  const comparing = view === 'difference';
  const date = (value: string) => new Date(value).toLocaleString('zh-CN');

  function openBatch(id: string, remote = false) {
    setError('');
    chooseBatch(id);
    onView(remote ? 'difference' : 'batch');
  }

  if (view === 'sources') {
    return (
      <>
        {error && (
          <p className="library-message" role="alert">
            {error}
          </p>
        )}
        <div className="library-grid">
          <LibraryPane icon={GitPullRequest} title="知识来源" meta={sources.length + ' 个来源'}>
            <div className="library-toolbar">
              {tabs}
              <Button
                variant="outline"
                disabled={unavailable || blocked || !catalog}
                onClick={() => setConnecting(!connecting)}
              >
                <Plus size={15} /> 连接来源
              </Button>
            </div>
            {!catalog && !error && (
              <p className="library-body muted" role="status">
                正在读取来源…
              </p>
            )}
            {catalog && !sources.length && <p className="library-body muted">暂无已连接的来源。</p>}
            <ul className="library-list library-sources">
              {sources.map((entry) => {
                const { item } = entry;
                const Icon = entry.provider === 'github' ? Github : Waypoints;
                const label = entry.provider === 'github' ? 'GitHub' : '飞书';
                return (
                  <li key={item.source_id}>
                    <button
                      className="library-row"
                      type="button"
                      disabled={unavailable}
                      aria-pressed={!connecting && inspected === entry}
                      onClick={() => {
                        setSelectedSource(item.source_id);
                        setConnecting(false);
                        setError('');
                      }}
                    >
                      <span className="library-file-icon">
                        <Icon size={20} />
                      </span>
                      <span className="library-row-title">
                        <strong>{item.name}</strong>
                        <small>
                          {label} / {entry.detail}
                        </small>
                      </span>
                      <span className="library-row-end">
                        <LibraryStatus
                          tone={
                            item.isolated ||
                            item.error ||
                            (item.batch && entry.captured !== entry.published)
                              ? 'warning'
                              : 'neutral'
                          }
                        >
                          {item.isolated
                            ? '已隔离'
                            : item.error
                              ? '核对异常'
                              : entry.running
                                ? '正在核对'
                                : item.batch && entry.captured !== entry.published
                                  ? '有待审差异'
                                  : entry.captured
                                    ? '已采集'
                                    : '尚无快照'}
                        </LibraryStatus>
                        <ChevronRight size={14} />
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
            <LibraryFooter>
              <span className="library-inline muted">
                <ShieldCheck size={16} /> 来源只读。确认发布后，新调查开始使用更新。
              </span>
            </LibraryFooter>
          </LibraryPane>
          {connecting && !blocked ? (
            <LibraryPane icon={Plus} title="连接来源" inspector>
              <div className="library-body library-source-forms">
                <section aria-label="GitHub 接入">
                  <details>
                    <summary>连接 GitHub 仓库</summary>
                    <GitHubAppSettings
                      prefix={prefix}
                      disabled={unavailable}
                      onApps={(apps, selected) => {
                        setGitHubApps(apps);
                        if (selected !== undefined) setGitHubAppId(String(selected));
                        else if (!apps.some((app) => String(app.app_id) === githubAppId))
                          setGitHubAppId('');
                      }}
                    />
                    <form
                      className="library-fields"
                      onSubmit={(event) => void connect(event, 'github')}
                    >
                      <label>
                        使用的 GitHub App
                        <select
                          name="app_id"
                          value={githubAppId}
                          onChange={(event) => setGitHubAppId(event.target.value)}
                        >
                          <option value="">使用后台默认 App</option>
                          {githubApps.map((app) => (
                            <option key={app.app_id} value={app.app_id}>
                              {app.name} ({app.app_id})
                            </option>
                          ))}
                        </select>
                      </label>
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
                      <label className="library-check">
                        <input name="readers_confirmed" type="checkbox" required />
                        我已核对目标库成员可访问此来源及其历史原件
                      </label>
                      <Button type="submit" disabled={unavailable}>
                        连接只读来源
                      </Button>
                    </form>
                  </details>
                </section>
                <section aria-label="飞书接入">
                  <details>
                    <summary>连接飞书资料</summary>
                    <FeishuAppSettings
                      prefix={prefix}
                      disabled={unavailable}
                      onApps={(apps, selected) => {
                        setFeishuApps(apps);
                        if (selected !== undefined) setFeishuAppId(selected);
                        else if (!apps.some((app) => app.app_id === feishuAppId))
                          setFeishuAppId('');
                      }}
                    />
                    <form
                      className="library-fields"
                      onSubmit={(event) => void connect(event, 'feishu')}
                    >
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
                        使用的飞书应用
                        <select
                          name="app_id"
                          value={feishuAppId}
                          onChange={(event) => setFeishuAppId(event.target.value)}
                          required
                          disabled={unavailable}
                        >
                          <option value="">请选择已保存的应用</option>
                          {feishuApps.map((app) => (
                            <option key={app.app_id} value={app.app_id}>
                              {app.app_id}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        根节点或文件夹 Token
                        <input
                          name="root_token"
                          pattern="[A-Za-z0-9_\u002D]+"
                          maxLength={128}
                          required
                        />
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
                      <label className="library-check">
                        <input name="readers_confirmed" type="checkbox" required />
                        我已核对目标库成员可访问此来源及其历史原件
                      </label>
                      <Button type="submit" disabled={unavailable}>
                        连接只读来源
                      </Button>
                    </form>
                  </details>
                </section>
              </div>
            </LibraryPane>
          ) : inspected ? (
            <LibraryPane
              icon={GitCompareArrows}
              title="快照检查器"
              label={inspected.provider === 'github' ? 'GitHub 接入' : '飞书接入'}
              meta={inspected.provider === 'github' ? 'GitHub' : '飞书'}
              inspector
            >
              <div className="library-body">
                {!blocked && (
                  <div className="library-snapshots">
                    <div>
                      <span className="muted">当前库已发布</span>
                      <code title={inspected.published ?? undefined}>
                        {inspected.published?.slice(0, 10) ?? '尚未发布'}
                      </code>
                    </div>
                    <div>
                      <span className="muted">最新采集</span>
                      <code title={inspected.captured ?? undefined}>
                        {inspected.captured?.slice(0, 10) ?? '尚无快照'}
                      </code>
                      {snapshotChanges && (
                        <p className="muted">
                          更新{' '}
                          {
                            snapshotChanges.files.filter((file) => file.changes === 'updated')
                              .length
                          }{' '}
                          项 · 新增{' '}
                          {snapshotChanges.files.filter((file) => file.changes === 'added').length}{' '}
                          项 · 移除 {snapshotChanges.removals.length} 项
                        </p>
                      )}
                    </div>
                  </div>
                )}
                <LibraryFacts
                  items={[
                    [inspected.provider === 'github' ? '分支 / 路径' : '入口类型', inspected.scope],
                    ['来源', inspected.item.name],
                  ]}
                />
                <p className="library-inline muted">
                  <Clock3 size={14} /> 最后成功核对{' '}
                  {inspected.item.last_checked ? date(inspected.item.last_checked) : '待核对'}
                </p>
                {inspected.item.error && (
                  <p role="status" className="library-message">
                    {inspected.provider === 'feishu' &&
                      inspected.item.error_step &&
                      (feishuSteps[inspected.item.error_step] ?? inspected.item.error_step) + ' · '}
                    {inspected.provider === 'feishu' &&
                      !blocked &&
                      inspected.item.error_path &&
                      inspected.item.error_path + ' · '}
                    {messages[inspected.item.error] ?? inspected.item.error}
                  </p>
                )}
                {inspected.provider === 'feishu' && inspected.item.app_id && (
                  <FeishuAppSettings
                    key={prefix + '/' + inspected.item.source_id}
                    prefix={prefix}
                    disabled={unavailable}
                    source={{
                      id: inspected.item.source_id,
                      app_id: inspected.item.app_id,
                      use_saved_app: inspected.item.use_saved_app,
                    }}
                    onApps={() => {}}
                    onBound={() => setRevision((value) => value + 1)}
                  />
                )}
                {inspected.provider === 'feishu' &&
                  !blocked &&
                  inspected.item.pending_errors.length > 1 && (
                    <ul aria-label="待补抓资料">
                      {inspected.item.pending_errors.map(({ path, step, error }) => (
                        <li key={path + step}>
                          {path} · {feishuSteps[step] ?? step} · {messages[error] ?? error}
                        </li>
                      ))}
                    </ul>
                  )}
                <details className="library-source-detail">
                  <summary>来源详情</summary>
                  {!blocked && (
                    <LibraryFacts
                      items={[
                        ['已采集', inspected.captured ?? '尚无快照'],
                        ['当前库版本已发布', inspected.published ?? '尚未发布'],
                      ]}
                    />
                  )}
                  {!inspected.item.isolated && !blocked && (
                    <Button
                      variant="outline"
                      disabled={unavailable}
                      onClick={() =>
                        void command(inspected.provider, inspected.item.source_id, 'isolate')
                      }
                    >
                      隔离知识库
                    </Button>
                  )}
                  {inspected.item.isolated && inspected.item.access_rechecked && (
                    <Button
                      variant="outline"
                      disabled={unavailable}
                      onClick={() => {
                        if (
                          window.confirm(
                            '请确认当前知识库成员仍获准查看此来源的所有历史原件与调查。',
                          )
                        )
                          void command(inspected.provider, inspected.item.source_id, 'restore');
                      }}
                    >
                      确认恢复访问
                    </Button>
                  )}
                </details>
              </div>
              <LibraryFooter>
                <Button
                  variant="ghost"
                  disabled={unavailable || inspected.item.queued}
                  onClick={() => void command(inspected.provider, inspected.item.source_id, 'sync')}
                >
                  <RotateCw size={15} /> {inspected.item.isolated ? '重新核对权限' : '立即核对'}
                </Button>
                {!blocked && inspected.item.batch && (
                  <Button
                    disabled={unavailable}
                    onClick={() => openBatch(inspected.item.batch!, true)}
                  >
                    <ArrowRight size={15} /> 查看最新差异
                  </Button>
                )}
              </LibraryFooter>
            </LibraryPane>
          ) : (
            <LibraryPane icon={GitCompareArrows} title="快照检查器" inspector>
              <p className="library-body muted">连接来源后可在这里核对快照。</p>
            </LibraryPane>
          )}
        </div>
      </>
    );
  }

  if (blocked || !(view === 'batch' || comparing || view === 'upload')) return null;

  if (view === 'upload') {
    const activeLocal = localBatches.some((item) => item.id === batchId)
      ? batchId
      : localBatches[0]?.id;
    return (
      <>
        {error && (
          <p className="library-message" role="alert">
            {error}
          </p>
        )}
        <div className="library-grid">
          <LibraryPane
            icon={FolderUp}
            title="本地上传"
            label={showFolder ? '目录导入' : '文件导入'}
          >
            <div className="library-toolbar">{uploadTabs}</div>
            <input
              ref={(element) => {
                input.current = element;
                if (showFolder) element?.setAttribute('webkitdirectory', '');
                else element?.removeAttribute('webkitdirectory');
              }}
              className="library-file-input"
              tabIndex={-1}
              type="file"
              aria-label={showFolder ? (resume ? '重新选择原文件夹' : '选择文件夹') : '选择文件'}
              multiple
              accept=".md,.txt,.pdf,.docx,.xlsx,.png,.jpg,.jpeg"
              disabled={!catalog || unavailable}
              onChange={(event) => {
                setError('');
                try {
                  setSelection(
                    selectionFrom(Array.from(event.target.files ?? []), source, showFolder),
                  );
                } catch (err) {
                  setSelection(undefined);
                  setError(err instanceof ApiError ? err.message : '无法读取所选文件。');
                }
              }}
            />
            <UploadPicker
              directory={showFolder}
              name={selection?.name}
              detail={
                selection
                  ? selection.name +
                    ' · ' +
                    selection.files.length +
                    ' 个支持的文件' +
                    (selection.ignored
                      ? ' · 跳过 ' + selection.ignored + ' 个其他格式（.doc/.xls 请先转换）'
                      : '')
                  : resume
                    ? '请选择原来的文件夹，以补传缺少的原件。'
                    : showFolder
                      ? '支持文档、表格和图片，保留目录中的相对路径。'
                      : '支持 MD、TXT、PDF、DOCX、XLSX、PNG 和 JPEG。'
              }
              disabled={!catalog || unavailable}
              onChoose={() => input.current?.click()}
            />
            {!!selection?.files.length && (
              <div className="library-selection">
                <span className="library-file-icon">
                  <Files size={18} />
                </span>
                <div>
                  <strong>本次选择</strong>
                  <p className="muted">
                    {selection.files
                      .slice(0, 2)
                      .map((item) => item.path)
                      .join('、')}
                    {selection.files.length > 2 && ' 等'}
                  </p>
                </div>
                <span className="muted library-row-end">{selection.files.length} 项</span>
              </div>
            )}
            <LibraryFooter>
              <LibrarySteps current={0} />
              <Button
                disabled={!selection?.files.length || unavailable}
                onClick={() => void upload()}
              >
                <ArrowUp size={15} />{' '}
                {busy ? '正在上传…' : resume ? '补传待上传文件' : '上传并解析'}
              </Button>
            </LibraryFooter>
          </LibraryPane>
          <LibraryPane icon={SlidersHorizontal} title="导入设置" inspector>
            <div className="library-body library-fields">
              <div>
                <h3>目录来源</h3>
                <p className="muted">以同一来源下的相对路径匹配文件更新。</p>
              </div>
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
              <LibraryFacts
                items={[
                  ['目标知识库', libraryName],
                  ['单批上限', '50 个文件 · 64 MiB'],
                  ['PDF、Office、图片', '单个最多 16 MiB'],
                  ['MD、TXT', '单个最多 128 KiB'],
                ]}
              />
              <p className="muted">
                支持 MD、TXT、PDF、DOCX、XLSX、PNG 和 JPEG。图片识别需在库内启用并授权。
              </p>
              {resume ? (
                <Button
                  variant="ghost"
                  disabled={unavailable}
                  onClick={() => {
                    setResume(false);
                    setSelection(undefined);
                    if (input.current) input.current.value = '';
                  }}
                >
                  新建上传批次
                </Button>
              ) : (
                activeLocal && (
                  <Button
                    variant="outline"
                    disabled={unavailable}
                    onClick={() => openBatch(activeLocal)}
                  >
                    查看目录批次
                  </Button>
                )
              )}
            </div>
            <LibraryFooter>
              <span className="library-inline muted">
                <ShieldCheck size={16} /> 资料解析后需经管理员确认才会生效。
              </span>
            </LibraryFooter>
          </LibraryPane>
        </div>
      </>
    );
  }

  const filePath = file && batch ? prefix + '/batches/' + batch.id + '/files/' + file.ordinal : '';
  return (
    <>
      {error && (
        <p className="library-message" role="alert">
          {error}
        </p>
      )}
      <div className="library-grid">
        <LibraryPane
          icon={comparing ? GitCompareArrows : ListChecks}
          title={comparing ? '文件差异' : '批次文件'}
          label={comparing ? '来源差异' : '目录批次'}
          meta={batch ? batch.files.length + ' 项' : undefined}
        >
          <div className="library-toolbar">
            {comparing ? (
              <LibraryStatus tone="warning">待审差异</LibraryStatus>
            ) : (
              <LibrarySteps current={1} />
            )}
            {batch &&
              (uploadPending || parsing ? (
                <LibraryStatus>{uploadPending ? '等待上传' : '正在解析'}</LibraryStatus>
              ) : (
                <LibraryStatus tone={failed ? 'warning' : 'success'}>
                  {readyCount} 项成功{failedCount ? ' · ' + failedCount + ' 项失败' : ''}
                </LibraryStatus>
              ))}
          </div>
          {!comparing && localBatches.length > 1 && (
            <label className="library-body library-fields">
              目录批次
              <select
                value={batchId}
                disabled={unavailable}
                onChange={(event) => openBatch(event.target.value)}
              >
                {localBatches.map((item) => (
                  <option key={item.id} value={item.id}>
                    {catalog?.sources.find((entry) => entry.id === item.source_id)?.name} ·{' '}
                    {date(item.created_at)}
                  </option>
                ))}
              </select>
            </label>
          )}
          {!batch && !error && (
            <p className="library-body muted" role="status">
              正在读取批次…
            </p>
          )}
          {batch && (
            <>
              <ul className="library-list">
                {batch.files.map((item) => (
                  <li key={item.ordinal}>
                    <button
                      className="library-row"
                      type="button"
                      aria-pressed={file?.ordinal === item.ordinal}
                      disabled={unavailable}
                      onClick={() => {
                        setFileOrdinal(item.ordinal);
                        setPreview(undefined);
                      }}
                    >
                      <DocumentIcon name={item.path} />
                      <span className="library-row-title">
                        <strong>{item.path}</strong>
                        {item.changes && <small>{changes[item.changes]}</small>}
                      </span>
                      <span className="library-row-end">
                        <LibraryStatus
                          tone={
                            item.status === 'ready'
                              ? 'success'
                              : item.status === 'failed'
                                ? 'warning'
                                : 'neutral'
                          }
                        >
                          {statuses[item.status]}
                        </LibraryStatus>
                        <ChevronRight size={14} />
                      </span>
                    </button>
                  </li>
                ))}
                {comparing &&
                  removals.map((item) => (
                    <li key={item.id} className="library-row">
                      <DocumentIcon name={item.name} />
                      <strong>{item.name}</strong>
                      <span className="library-row-end">
                        <LibraryStatus tone="danger">移除</LibraryStatus>
                      </span>
                    </li>
                  ))}
              </ul>
              {batch.remote_skipped.length > 0 && (
                <ul className="library-notes" aria-label="跳过的来源资料">
                  {batch.remote_skipped.map(({ path, reason }) => (
                    <li key={path + ':' + reason}>
                      {path} · 已跳过{' '}
                      {{ lfs: 'Git LFS 指针', symlink: '符号链接', submodule: '子模块' }[reason] ??
                        messages[reason] ??
                        reason.replace('feishu_unsupported:', '暂未支持的类型 ')}
                    </li>
                  ))}
                </ul>
              )}
              {!comparing && !uploadPending && !parsing && removals.length > 0 && (
                <div className="library-body library-fields">
                  {removals.map((item) => (
                    <label key={item.id} className="library-check">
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
                </div>
              )}
              {staleRemote && (
                <p className="library-body muted" role="status">
                  已有较新的来源快照，请打开最新差异。
                </p>
              )}
              {stale && !staleRemote && (
                <p className="library-body muted" role="status">
                  此批次基于较早的版本，请重新上传或核对来源后准备发布。
                </p>
              )}
              {!uploadPending && !parsing && !failed && !hasChanges && !removalCount && (
                <p className="library-body muted" role="status">
                  这批文件与当前版本相同。
                </p>
              )}
              <LibraryFooter>
                {failed && !comparing ? (
                  <label className="library-check">
                    <input
                      type="checkbox"
                      checked={skipFailed}
                      disabled={unavailable}
                      onChange={(event) => setSkipFailed(event.target.checked)}
                    />{' '}
                    只准备成功项，保留失败项的旧版
                  </label>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={unavailable}
                    onClick={() => {
                      setError('');
                      setRevision((value) => value + 1);
                      onRefresh();
                    }}
                  >
                    <RotateCw size={14} /> 刷新批次与版本
                  </Button>
                )}
                {uploadPending && !comparing ? (
                  <Button
                    disabled={unavailable}
                    onClick={() => {
                      setSelection(undefined);
                      setResume(true);
                      setSource(batch.source_id);
                      onView('upload');
                    }}
                  >
                    继续上传
                  </Button>
                ) : (
                  <Button
                    disabled={
                      unavailable ||
                      stale ||
                      uploadPending ||
                      parsing ||
                      staleRemote ||
                      (failed && (comparing || !skipFailed)) ||
                      (!hasChanges && !removalCount)
                    }
                    onClick={() => void prepare()}
                  >
                    <ArrowRight size={15} /> 准备发布
                  </Button>
                )}
              </LibraryFooter>
            </>
          )}
        </LibraryPane>
        <LibraryPane icon={ScanText} title="文件检查器" inspector>
          {file && batch ? (
            <>
              <div className="library-body">
                {file.status === 'failed' ? (
                  <span className="library-file-icon">
                    <FileWarning size={20} />
                  </span>
                ) : (
                  <DocumentIcon name={file.path} />
                )}
                <h3>{file.path}</h3>
                <LibraryStatus
                  tone={
                    file.status === 'failed'
                      ? 'warning'
                      : file.status === 'ready'
                        ? 'success'
                        : 'neutral'
                  }
                >
                  {statuses[file.status]}
                </LibraryStatus>
                {file.error && (
                  <p className="library-file-error" role="status">
                    {messages[file.error] ?? file.error}
                  </p>
                )}
                <LibraryFacts
                  items={[
                    [comparing ? '来源' : '目录来源', batch.source_name],
                    ['原件', file.has_original ? '已留存' : '未留存'],
                  ]}
                />
                {file.mounts && file.mounts.length > 1 && (
                  <ul aria-label="飞书挂载位置">
                    {file.mounts.map((mount) => (
                      <li key={mount.id}>{mount.path}</li>
                    ))}
                  </ul>
                )}
                <div className="library-actions library-file-actions">
                  {file.status === 'ready' && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={unavailable}
                      onClick={() =>
                        void perform(async () => {
                          const response = await request(filePath + '/preview');
                          setPreview({ path: file.path, text: await response.text() });
                        })
                      }
                    >
                      <FileText size={14} aria-hidden="true" /> 查看解析文本
                    </Button>
                  )}
                  {file.has_original && (
                    <>
                      <a
                        className="button button-ghost button-sm"
                        href={filePath + '/review'}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        核对原件与解析结果 <ExternalLink size={14} aria-hidden="true" />
                      </a>
                      <a className="button button-ghost button-sm" href={filePath + '/original'}>
                        <Download size={14} aria-hidden="true" /> 下载原件
                      </a>
                    </>
                  )}
                </div>
                {preview?.path === file.path && (
                  <section aria-label="解析文本">
                    <pre className="library-parsed-text">{preview.text}</pre>
                  </section>
                )}
              </div>
              {failed && (
                <LibraryFooter>
                  <span className="muted">重新处理批次中的失败文件</span>
                  <Button variant="outline" disabled={unavailable} onClick={() => void retry()}>
                    <RotateCw size={15} /> 重试失败项
                  </Button>
                </LibraryFooter>
              )}
            </>
          ) : (
            <p className="library-body muted">选择批次文件以查看处理结果。</p>
          )}
        </LibraryPane>
      </div>
    </>
  );
}
