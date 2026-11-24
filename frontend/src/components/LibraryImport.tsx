import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Upload } from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { Button, Dialog } from './ui';

const librarySchema = z.object({ id: z.string(), name: z.string() });
const releaseSchema = z.object({
  version: z.string().nullable(),
  generation: z.number(),
});
const draftSchema = z.object({
  version: z.string(),
  base_version: z.string().nullable(),
  summary: z.object({
    files: z.array(
      z.object({
        name: z.string(),
        action: z.enum(['added', 'updated', 'unchanged']),
        chunks: z.number(),
      }),
    ),
    documents: z.number(),
    chunks: z.number(),
  }),
});
const statusSchema = z.object({ current: releaseSchema, drafts: z.array(draftSchema) });
type Draft = z.infer<typeof draftSchema>;

const messages: Record<string, string> = {
  authentication_required: '登录已过期，请重新登录。',
  access_denied: '只有管理员可以导入和发布资料。',
  unsupported_file: '请选择文件名有效的 .md 或 .txt 文件。',
  duplicate_filename: '同一批次中有重复的文件名。',
  invalid_text: '文件须为 UTF-8 文本，且正文不能为空。',
  empty_document: '文件中没有可建立索引的正文。',
  file_too_large: '单个文件不能超过 128 KiB。',
  import_too_large: '一批资料不能超过 512 KiB。',
  too_many_chunks: '这批资料产生的段落太多，请分批导入。',
  nothing_changed: '选中的资料与当前版本相同。',
  import_busy: '这个库正在准备另一批资料，请稍后重试。',
  stale_library_release: '知识库已切换版本，请刷新版本后重新准备。',
  idempotency_conflict: '这次导入的内容已改变，请重新选择文件。',
  embedding_failed: '嵌入服务未返回完整结果。请检查服务后重试。',
  import_failed: '索引准备失败。请检查嵌入服务和向量数据库后重试。',
};
const actionLabels = { added: '新增', updated: '更新', unchanged: '未变化' };

async function importRequest<T>(
  schema: z.ZodType<T>,
  suffix = '',
  options: { method?: 'POST'; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await fetch('/api/admin/imports' + suffix, {
    method: options.method,
    signal: options.signal,
    cache: 'no-store',
    ...(options.body
      ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.body) }
      : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const code = data?.code ?? 'import_unavailable';
    const file = typeof data?.filename === 'string' ? data.filename + ' · ' : '';
    throw new ApiError(
      code,
      file + (messages[code] ?? '操作未确认，请刷新状态或重试。'),
      response.status,
    );
  }
  return schema.parse(data);
}

export function LibraryImportButton({ preferredLibrary }: { preferredLibrary?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      title="导入资料"
      description="选择知识库和文件，查看准备结果后再确认发布。"
      className="library-import-dialog"
      trigger={
        <Button variant="ghost" size="sm">
          <Upload size={15} /> 导入资料
        </Button>
      }
    >
      {open && <LibraryImportForm preferredLibrary={preferredLibrary} />}
    </Dialog>
  );
}

function LibraryImportForm({ preferredLibrary }: { preferredLibrary?: string }) {
  const [libraries, setLibraries] = useState<z.infer<typeof librarySchema>[]>();
  const [library, setLibrary] = useState('');
  const [status, setStatus] = useState<z.infer<typeof statusSchema>>();
  const [draft, setDraft] = useState<Draft>();
  const [files, setFiles] = useState<File[]>([]);
  const [version, setVersion] = useState('');
  const [busy, setBusy] = useState<'prepare' | 'publish'>();
  const [error, setError] = useState('');
  const [published, setPublished] = useState<string>();
  const [revision, setRevision] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const active = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    void importRequest(z.object({ libraries: z.array(librarySchema) }), '', {
      signal: controller.signal,
    })
      .then(({ libraries: choices }) => {
        setLibraries(choices);
        setLibrary(
          choices.find((item) => item.id === preferredLibrary)?.id ?? choices[0]?.id ?? '',
        );
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '知识库列表暂时不可用。');
      });
    return () => controller.abort();
  }, [preferredLibrary]);

  const path = '/' + encodeURIComponent(library);
  useEffect(() => {
    if (!library) return;
    const controller = new AbortController();
    void importRequest(statusSchema, path, { signal: controller.signal })
      .then((value) => {
        setStatus(value);
        setDraft(value.drafts[0]);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '知识库版本暂时不可用。');
      });
    return () => controller.abort();
  }, [library, path, revision]);

  function refresh() {
    setStatus(undefined);
    setDraft(undefined);
    setError('');
    setVersion(newVersion());
    setRevision((value) => value + 1);
  }

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!status || !files.length || active.current) return;
    setError('');
    setPublished(undefined);
    if (files.length > 10 || files.reduce((total, file) => total + file.size, 0) > 512 * 1024) {
      setError('单批最多 10 个文件，合计不超过 512 KiB。');
      return;
    }
    if (files.some((file) => file.size > 128 * 1024)) {
      setError(messages.file_too_large);
      return;
    }
    active.current = true;
    setBusy('prepare');
    try {
      const inputs = [];
      for (const file of files) {
        const bytes = await file.arrayBuffer();
        let text;
        try {
          text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
        } catch {
          throw new ApiError('invalid_text', file.name + ' · ' + messages.invalid_text);
        }
        inputs.push({ name: file.name, text });
      }
      const result = await importRequest(draftSchema, path + '/' + version, {
        method: 'POST',
        body: { base_generation: status.current.generation, files: inputs },
      });
      setDraft(result);
      setStatus({
        ...status,
        drafts: [result, ...status.drafts.filter((d) => d.version !== result.version)],
      });
      setFiles([]);
      if (fileInput.current) fileInput.current.value = '';
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认导入结果，请重试或刷新版本。');
    } finally {
      active.current = false;
      setBusy(undefined);
    }
  }

  async function publish() {
    if (!draft || active.current) return;
    active.current = true;
    setBusy('publish');
    setError('');
    try {
      const receipt = await importRequest(releaseSchema, path + '/' + draft.version + '/publish', {
        method: 'POST',
      });
      setPublished(receipt.version ?? draft.version);
      refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认发布结果，请重试或刷新版本。');
    } finally {
      active.current = false;
      setBusy(undefined);
    }
  }

  return (
    <div className="library-import">
      {libraries?.length ? (
        <label>
          知识库
          <select
            value={library}
            disabled={!!busy}
            onChange={(event) => {
              setLibrary(event.target.value);
              setFiles([]);
              setPublished(undefined);
              if (fileInput.current) fileInput.current.value = '';
              refresh();
            }}
          >
            {libraries.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
      ) : libraries ? (
        <p>请先配置一个受控知识库。</p>
      ) : !error ? (
        <p role="status">正在读取知识库…</p>
      ) : null}
      {published && <p role="status">已发布 {published}。</p>}
      {error && <p role="alert">{error}</p>}
      {library && !status && !error && <p role="status">正在读取版本…</p>}
      {status && (
        <>
          <p className="muted">当前版本 {status.current.version ?? '尚未发布'}</p>
          <form className="library-import" onSubmit={(event) => void prepare(event)}>
            <label htmlFor="library-import-files">选择文件</label>
            <input
              ref={fileInput}
              type="file"
              id="library-import-files"
              multiple
              accept=".md,.txt"
              disabled={!!busy}
              aria-describedby="library-import-file-help"
              onChange={(event) => {
                setFiles(Array.from(event.target.files ?? []));
                setVersion(newVersion());
                setError('');
              }}
            />
            <p id="library-import-file-help" className="muted">
              UTF-8 的 .md 或 .txt。准备时会把新增和更新文件的正文发送给设置的嵌入服务。
            </p>
            <div className="library-import-actions">
              <Button type="submit" disabled={!files.length || !!busy}>
                {busy === 'prepare' ? '正在准备…' : '准备导入'}
              </Button>
              <Button variant="ghost" type="button" onClick={refresh} disabled={!!busy}>
                刷新版本
              </Button>
            </div>
          </form>
          {status.drafts.length > 1 && (
            <label>
              待发布版本
              <select
                value={draft?.version ?? ''}
                disabled={!!busy}
                onChange={(event) => {
                  setDraft(status.drafts.find((item) => item.version === event.target.value));
                  setError('');
                }}
              >
                {status.drafts.map((item) => (
                  <option key={item.version} value={item.version}>
                    {item.summary.files[0]?.name} · {item.version}
                  </option>
                ))}
              </select>
            </label>
          )}
          {draft && (
            <section className="library-import-preview" aria-label="导入预览">
              <h3>导入预览</h3>
              <ul>
                {draft.summary.files.map((file) => (
                  <li key={file.name}>
                    <span>{file.name}</span>
                    <span>
                      {actionLabels[file.action]} · {file.chunks} 段
                    </span>
                  </li>
                ))}
              </ul>
              <p>
                发布后的知识库共有 {draft.summary.documents} 份文档、{draft.summary.chunks} 个段落。
              </p>
              <Button type="button" disabled={!!busy} onClick={() => void publish()}>
                {busy === 'publish' ? '正在发布…' : '确认发布'}
              </Button>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function newVersion() {
  return 'import-' + crypto.randomUUID().replaceAll('-', '');
}
