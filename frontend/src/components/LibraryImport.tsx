import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  ArrowUp,
  Check,
  ChevronRight,
  Files,
  FileText,
  Folder,
  FolderCog,
  FolderUp,
  GitCompareArrows,
  GitPullRequest,
  Layers2,
  ListChecks,
  MessageSquareWarning,
  LogOut,
  Minus,
  Moon,
  Network,
  Pencil,
  Plus,
  RotateCw,
  ShieldCheck,
  SlidersHorizontal,
  Sun,
  Undo2,
} from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import {
  actionLabels,
  statusSchema,
  draftSchema,
  importRequest,
  messages,
  releaseSchema,
  type Draft,
  type LibraryRelease,
} from '../lib/libraryImport';
import { LibraryDocumentContent } from './LibraryDocumentContent';
import { LibraryRollbackPreview } from './LibraryRollbackPreview';
import { LibraryCreation, type CreatedLibrary } from './LibraryCreation';
import { LibraryPermissions } from './LibraryPermissions';
import type { WorkbenchSession } from './SessionGate';
import { DirectoryIngestion } from './DirectoryIngestion';
import { KnowledgeCorrections } from './KnowledgeCorrections';
import {
  DocumentIcon,
  LibraryFacts,
  LibraryFooter,
  LibraryPane,
  LibraryStatus,
  LibrarySteps,
  UploadPicker,
  VersionCard,
  type LibraryView,
} from './LibraryLayout';
import { useTheme } from '../lib/theme';
import { Button } from './ui';
import { Chrome } from '../shanlan/Navigation';
import { AppearanceToggle, useShanlan } from './AppearanceToggle';
import './library.css';

const librarySchema = z.object({ id: z.string(), name: z.string() });
export function LibraryAdminButton({
  scope,
  onClick,
}: {
  scope: WorkbenchSession;
  onClick: () => void;
}) {
  if (!scope.session.user.is_admin) return null;
  if (!scope.session.library_imports)
    return <LibraryPermissions library={scope.libraryId} username={scope.session.user.username} />;
  return (
    <Button variant="ghost" size="sm" onClick={onClick}>
      <FolderCog size={15} /> 资料管理
    </Button>
  );
}

export function LibraryWorkspace({
  preferredLibrary,
  username,
  onBack,
  onQuickAnswer,
  onInvestigate,
  onSignOut,
  onLibraryCreated,
}: {
  preferredLibrary?: string;
  username: string;
  onBack: () => void;
  onQuickAnswer?: () => void;
  onInvestigate?: () => void;
  onSignOut: () => void;
  onLibraryCreated?: (id: string) => void;
}) {
  const [theme, toggleTheme] = useTheme();
  const shanlan = useShanlan();
  return (
    <>
      {!shanlan && <div className="glacier-wallpaper" aria-hidden="true" />}
      <div className={shanlan ? 'sl-stage' : 'app-shell library-shell'}>
        {!shanlan && (
          <>
            <header className="topbar">
              <div className="wordmark">
                <Button
                  className="brand-home"
                  variant="ghost"
                  onClick={onBack}
                  aria-label="返回工作台"
                >
                  <span className="brand-mark">
                    <Layers2 size={22} strokeWidth={1.7} />
                  </span>
                  RAG
                </Button>
                <span className="wordmark-divider" />
                <span className="breadcrumb">
                  工作空间 <ChevronRight size={12} /> 资料管理
                </span>
              </div>
              <div className="topbar-actions">
                <AppearanceToggle />
                <span className="session-user">{username}</span>
                {onQuickAnswer && (
                  <Button variant="ghost" size="sm" onClick={onQuickAnswer}>
                    快速问答
                  </Button>
                )}
                <span className="library-current">
                  <FolderCog size={15} /> 资料管理
                </span>
                <Button variant="ghost" size="sm" onClick={onSignOut}>
                  <LogOut size={15} /> 退出登录
                </Button>
              </div>
            </header>
            <aside className="rail" aria-label="工作台导航">
              <div className="rail-top">
                {onInvestigate && (
                  <Button variant="ghost" size="icon" aria-label="文档调查" onClick={onInvestigate}>
                    <Network size={20} />
                  </Button>
                )}
                <span className="button button-icon rail-active" title="资料管理">
                  <FolderCog size={19} aria-hidden="true" />
                </span>
              </div>
              <div className="rail-bottom">
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={theme === 'light' ? '切换深色' : '切换浅色'}
                  onClick={toggleTheme}
                >
                  {theme === 'light' ? <Moon size={18} /> : <Sun size={18} />}
                </Button>
              </div>
            </aside>
          </>
        )}
        <LibraryImportForm
          username={username}
          preferredLibrary={preferredLibrary}
          onLibraryCreated={onLibraryCreated}
        />
      </div>
    </>
  );
}

function LibraryImportForm({
  username,
  preferredLibrary,
  onLibraryCreated,
}: {
  username: string;
  preferredLibrary?: string;
  onLibraryCreated?: (id: string) => void;
}) {
  const shanlan = useShanlan();
  const [libraries, setLibraries] = useState<z.infer<typeof librarySchema>[]>();
  const [library, setLibrary] = useState('');
  const [canCreateLibrary, setCanCreateLibrary] = useState(false);
  const [creatingLibrary, setCreatingLibrary] = useState(false);
  const catalogGeneration = useRef(0);
  const [catalogRevision, setCatalogRevision] = useState(0);
  const [status, setStatus] = useState<z.infer<typeof statusSchema>>();
  const [statusPending, setStatusPending] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [files, setFiles] = useState<File[]>([]);
  const [view, setView] = useState<LibraryView>('overview');
  const [uploadMode, setUploadMode] = useState<'folder' | 'text'>('folder');
  const [draftReturn, setDraftReturn] = useState<LibraryView>('overview');
  const [batchContext, setBatchContext] = useState('');
  const [selectedDocument, setSelectedDocument] = useState<string>();
  const [selecting, setSelecting] = useState(false);
  const [version, setVersion] = useState('');
  const [removal, setRemoval] = useState<{ ids: string[]; version: string }>({
    ids: [],
    version: '',
  });
  const [rollbackId, setRollbackId] = useState<string>();
  const [busy, setBusy] = useState<'prepare' | 'remove' | 'publish' | 'rollback'>();
  const [directoryBusy, setDirectoryBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState<string>();
  const [revision, setRevision] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const active = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }, [view]);

  useEffect(() => {
    const controller = new AbortController();
    const generation = ++catalogGeneration.current;
    void importRequest(
      z.object({
        libraries: z.array(librarySchema),
        create_library: z.boolean().optional(),
      }),
      '',
      {
        signal: controller.signal,
      },
    )
      .then(({ libraries: choices, create_library }) => {
        if (controller.signal.aborted || generation !== catalogGeneration.current) return;
        setCanCreateLibrary(Boolean(create_library));
        setLibraries(choices);
        setStatusPending(choices.length > 0);
        setLibrary(
          choices.find((item) => item.id === preferredLibrary)?.id ?? choices[0]?.id ?? '',
        );
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted && generation === catalogGeneration.current)
          setError(err instanceof ApiError ? err.message : '知识库列表暂时不可用。');
      });
    return () => controller.abort();
  }, [preferredLibrary, catalogRevision]);

  const path = '/' + encodeURIComponent(library);
  useEffect(() => {
    if (!library) return;
    const controller = new AbortController();
    void importRequest(statusSchema, path, { signal: controller.signal })
      .then((value) => {
        if (controller.signal.aborted) return;
        setStatus(value);
        setDraft(value.drafts[0]);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '知识库版本暂时不可用。');
      })
      .finally(() => {
        if (!controller.signal.aborted) setStatusPending(false);
      });
    return () => controller.abort();
  }, [library, path, revision]);

  function refresh() {
    setStatusPending(true);
    setStatus((value) => value && { ...value, drafts: [] });
    setDraft(undefined);
    setError('');
    setVersion(newVersion());
    setRemoval({ ids: [], version: '' });
    setRollbackId(undefined);
    setSelectedDocument(undefined);
    setSelecting(false);
    setRevision((value) => value + 1);
  }

  function showDraft(result: Draft, back: LibraryView) {
    setNotice(undefined);
    setDraft(result);
    setDraftReturn(back);
    setView('publish');
    setRollbackId(undefined);
    setStatus((current) =>
      current && !current.isolated
        ? {
            ...current,
            drafts: [result, ...current.drafts.filter((item) => item.version !== result.version)],
          }
        : current,
    );
  }

  function markIsolated() {
    setStatus((value) => value && { ...value, isolated: true, documents: [], drafts: [] });
    setFiles([]);
    setBatchContext('');
    setView((value) => (value === 'sources' ? value : 'overview'));
  }

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!status || !files.length || active.current) return;
    setError('');
    setNotice(undefined);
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
      showDraft(result, 'upload');
      setFiles([]);
      if (fileInput.current) fileInput.current.value = '';
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认导入结果，请重试或刷新版本。');
    } finally {
      active.current = false;
      setBusy(undefined);
    }
  }

  async function prepareRemoval(ids = removal.ids, requestVersion = removal.version) {
    if (!status || status.isolated || !ids.length || active.current) return;
    active.current = true;
    setBusy('remove');
    setError('');
    setNotice(undefined);
    try {
      const result = await importRequest(draftSchema, path + '/' + requestVersion + '/remove', {
        method: 'POST',
        body: { base_generation: status.current.generation, document_ids: ids },
      });
      showDraft(result, 'overview');
      setRemoval({ ids: [], version: '' });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认移除草稿，请重试或刷新版本。');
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
      setNotice('已发布 ' + (receipt.version ?? draft.version) + '。');
      setView(draft.summary.correction ? 'corrections' : 'overview');
      refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认发布结果，请重试或刷新版本。');
    } finally {
      active.current = false;
      setBusy(undefined);
    }
  }

  async function rollback(expected: LibraryRelease) {
    if (!status || !rollbackId || active.current) return;
    active.current = true;
    setBusy('rollback');
    setError('');
    setNotice(undefined);
    try {
      const receipt = await importRequest(releaseSchema, path + '/rollback', {
        method: 'POST',
        body: { ...expected, request_id: rollbackId },
      });
      setNotice('已回滚到 ' + receipt.version + '。');
      refresh();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认回滚结果，请重试或刷新版本。');
    } finally {
      active.current = false;
      setBusy(undefined);
    }
  }

  const locked = Boolean(busy || directoryBusy || creatingLibrary);
  const unavailable = locked || statusPending;
  const isolated = Boolean(status?.isolated);
  const libraryName = libraries?.find((item) => item.id === library)?.name;
  const document = status?.documents.find((item) => item.id === selectedDocument);
  const section = isolated && view !== 'sources' ? 'overview' : view;
  const current = status?.current;
  const totalChunks = status?.documents.reduce((total, item) => total + item.chunks, 0) ?? 0;
  const removing = draft?.summary.files.some((file) => file.action === 'removed');
  const removalOnly = draft?.summary.files.every((file) => file.action === 'removed');
  const canUseDirectory = Boolean(status?.directory_ingestion);
  const folder = uploadMode === 'folder' && canUseDirectory;
  const titles = {
    overview: libraryName ?? '知识库资料管理',
    upload: '上传资料',
    batch: '检查解析结果',
    sources: '来源更新',
    difference: '来源差异',
    publish: '发布预览',
    corrections: '问答纠错',
  };

  function navigate(next: LibraryView) {
    setError('');
    setNotice(undefined);
    if (next !== 'publish') setRollbackId(undefined);
    setView(next);
  }

  function showUpload() {
    setUploadMode(canUseDirectory ? 'folder' : 'text');
    navigate('upload');
  }

  function selectLibrary(id: string) {
    setStatus(undefined);
    setLibrary(id);
    setFiles([]);
    setBatchContext('');
    setNotice(undefined);
    setDraftReturn('overview');
    refresh();
  }

  function libraryCreated(created: CreatedLibrary) {
    catalogGeneration.current++;
    setLibraries((choices) =>
      [...(choices ?? []).filter((item) => item.id !== created.id), created].sort((left, right) =>
        left.name.localeCompare(right.name),
      ),
    );
    selectLibrary(created.id);
    setNotice(`已创建 ${created.name}，仅你可访问。`);
    onLibraryCreated?.(created.id);
  }

  const tabs = (
    <nav className="library-segment" aria-label="知识库资料">
      <Button
        size="sm"
        variant="ghost"
        aria-current={section === 'overview' ? 'page' : undefined}
        disabled={locked}
        onClick={() => navigate('overview')}
      >
        <Files size={15} /> 已发布文档
      </Button>
      <Button
        size="sm"
        variant="ghost"
        aria-current={section === 'sources' ? 'page' : undefined}
        disabled={locked || !canUseDirectory}
        onClick={() => navigate('sources')}
      >
        <GitPullRequest size={15} /> 来源更新
      </Button>
      <Button
        size="sm"
        variant="ghost"
        aria-current={section === 'corrections' ? 'page' : undefined}
        disabled={locked || isolated}
        onClick={() => navigate('corrections')}
      >
        <MessageSquareWarning size={15} /> 问答纠错
      </Button>
    </nav>
  );
  const uploadTabs = canUseDirectory && (
    <nav className="library-segment" aria-label="上传方式">
      <Button
        size="sm"
        variant="ghost"
        aria-pressed={folder}
        disabled={locked}
        onClick={() => setUploadMode('folder')}
      >
        <Folder size={15} /> 文件夹
      </Button>
      <Button
        size="sm"
        variant="ghost"
        aria-pressed={!folder}
        disabled={locked}
        onClick={() => setUploadMode('text')}
      >
        <FileText size={15} /> 单个文件
      </Button>
    </nav>
  );

  const tabBar = shanlan ? null : tabs;
  const upload = (
    <Button disabled={!status || unavailable || isolated} onClick={showUpload}>
      <FolderUp size={16} /> 上传资料
    </Button>
  );
  const content = (
    <main className={shanlan ? 'sl-library' : 'library-main'} aria-label="资料管理">
      <div className={shanlan ? 'sl-library-title' : 'page-heading library-heading'}>
        <div>
          {!shanlan && (
            <div className="section-kicker">
              {section === 'overview'
                ? '知识库资料管理'
                : libraryName +
                  ' / ' +
                  (section === 'sources' ||
                  section === 'difference' ||
                  (section === 'publish' && draftReturn === 'difference')
                    ? '来源更新'
                    : '资料管理')}
            </div>
          )}
          <h1 ref={heading} tabIndex={-1}>
            {titles[section]}
          </h1>
          {!shanlan && section === 'overview' && (
            <p>新调查使用当前生效版本，历史调查与引用保留当时的版本。</p>
          )}
          {section === 'upload' && <p>选择资料后，先检查解析结果，再决定是否发布。</p>}
          {(section === 'batch' || section === 'difference') && batchContext && (
            <p>{batchContext}</p>
          )}
          {section === 'sources' && <p>查看已连接的来源，核对采集快照与当前生效版本的差异。</p>}
          {section === 'publish' &&
            (draftReturn === 'difference' || draftReturn === 'batch') &&
            batchContext && <p>{batchContext}</p>}
        </div>
        <div className="library-actions">
          {shanlan && current && section === 'overview' && (
            <span className="sl-release">
              {current.version ? '生效版本 ' + current.version : '尚未发布'}
            </span>
          )}
          {section === 'overview' && (
            <LibraryPermissions
              library={library}
              username={username}
              disabled={locked}
              onSaved={(visibilityChanged) => {
                setNotice(undefined);
                if (!visibilityChanged) return;
                selectLibrary('');
                setLibraries(undefined);
                setCatalogRevision((value) => value + 1);
              }}
            />
          )}
          {section === 'overview' && canCreateLibrary && (
            <LibraryCreation
              disabled={Boolean(busy || directoryBusy)}
              onBusy={setCreatingLibrary}
              onCreated={libraryCreated}
            />
          )}
          {section === 'overview' && libraries?.length ? (
            <>
              <select
                aria-label="切换知识库"
                value={library}
                disabled={locked}
                onChange={(event) => selectLibrary(event.target.value)}
              >
                {libraries.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
              {!shanlan && upload}
            </>
          ) : (
            section !== 'overview' && (
              <Button
                variant="ghost"
                disabled={locked}
                onClick={() =>
                  navigate(
                    section === 'publish'
                      ? draftReturn
                      : section === 'difference'
                        ? 'sources'
                        : section === 'batch'
                          ? 'upload'
                          : 'overview',
                  )
                }
              >
                <ArrowLeft size={16} />
                {section === 'publish' && draftReturn === 'difference'
                  ? '返回差异'
                  : section === 'publish' && draftReturn === 'batch'
                    ? '返回解析结果'
                    : section === 'publish' && draftReturn === 'upload'
                      ? '返回上传'
                      : section === 'difference'
                        ? '返回来源更新'
                        : section === 'publish' && draftReturn === 'corrections'
                          ? '返回问答纠错'
                          : section === 'batch'
                            ? '返回上传'
                            : '返回资料库'}
              </Button>
            )
          )}
        </div>
      </div>
      {shanlan && status && ['overview', 'sources', 'corrections'].includes(section) && (
        <div className="sl-tabs">{tabs}</div>
      )}
      {notice && (
        <p className="library-message" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="library-message" role="alert">
          {error}
        </p>
      )}
      {isolated && (
        <p className="library-message" role="alert">
          知识库已隔离。资料、历史原件和保存的调查暂不可访问。
        </p>
      )}
      {!libraries && !error && <p role="status">正在读取知识库…</p>}
      {libraries?.length === 0 && (
        <p>{canCreateLibrary ? '点击“新建知识库”开始管理资料。' : '请先配置一个受控知识库。'}</p>
      )}
      {library && statusPending && !error && (
        <p className="library-message" role="status">
          正在读取版本…
        </p>
      )}
      {library && !statusPending && !status && error && (
        <Button variant="outline" onClick={refresh}>
          重新读取版本
        </Button>
      )}
      {status && section === 'corrections' && (
        <KnowledgeCorrections
          key={'corrections-' + library}
          path={path + '/corrections'}
          onBusy={setDirectoryBusy}
          onDraft={(result) => showDraft(result, 'corrections')}
          onSourceUpdate={canUseDirectory ? () => navigate('sources') : undefined}
          onUpload={showUpload}
        />
      )}
      {status && current && section === 'overview' && rollbackId && !isolated && (
        <LibraryRollbackPreview
          key={rollbackId}
          path={path}
          current={current}
          disabled={unavailable}
          busy={busy === 'rollback'}
          onCancel={() => setRollbackId(undefined)}
          onConfirm={(expected) => void rollback(expected)}
        />
      )}
      {status && current && section === 'overview' && (!rollbackId || isolated) && (
        <div className="library-grid">
          <LibraryPane
            icon={Files}
            title={shanlan ? '已发布文档' : '文档目录'}
            label="已发布资料"
            meta={isolated ? undefined : status.documents.length + ' 份文档'}
          >
            <div className="library-toolbar">
              {tabBar}
              <Button size="sm" variant="ghost" disabled={locked} onClick={refresh}>
                <RotateCw size={14} /> 刷新
              </Button>
            </div>
            {isolated ? (
              <p className="library-body muted">恢复来源访问后可查看文档。</p>
            ) : status.documents.length ? (
              <ul className="library-list library-documents">
                {status.documents.map((item) => (
                  <li key={item.id}>
                    {selecting && (
                      <input
                        type="checkbox"
                        aria-label={item.name}
                        checked={removal.ids.includes(item.id)}
                        disabled={unavailable}
                        onChange={(event) =>
                          setRemoval({
                            ids: event.target.checked
                              ? [...removal.ids, item.id]
                              : removal.ids.filter((id) => id !== item.id),
                            version: newVersion(),
                          })
                        }
                      />
                    )}
                    <button
                      className="library-row"
                      type="button"
                      aria-pressed={selectedDocument === item.id && !rollbackId}
                      onClick={() => {
                        setRollbackId(undefined);
                        setSelectedDocument(selectedDocument === item.id ? undefined : item.id);
                      }}
                    >
                      <DocumentIcon name={item.name} />
                      <strong>{item.name}</strong>
                      <span className="library-row-end muted">{item.chunks} 段</span>
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="library-body muted">暂无已发布资料。</p>
            )}
            <LibraryFooter>
              <span className="library-inline muted">
                <Layers2 size={15} /> 当前版本 {current.version ?? '尚未发布'}
              </span>
              {!isolated && status.documents.length > 0 && (
                <div className="library-actions">
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={unavailable}
                    onClick={() => {
                      setSelecting(!selecting);
                      setRemoval({ ids: [], version: '' });
                    }}
                  >
                    <ListChecks size={15} /> {selecting ? '取消选择' : '选择文档'}
                  </Button>
                  {selecting && (
                    <Button
                      variant="outline"
                      disabled={!removal.ids.length || unavailable}
                      onClick={() => void prepareRemoval()}
                    >
                      {busy === 'remove' ? '正在准备…' : '准备移除'}
                    </Button>
                  )}
                </div>
              )}
            </LibraryFooter>
          </LibraryPane>
          <LibraryPane
            icon={Layers2}
            title={document && !rollbackId && !isolated ? '文档检查器' : '版本检查器'}
            inspector
          >
            {isolated ? (
              <div className="library-body">
                <LibraryStatus tone="warning">访问已隔离</LibraryStatus>
              </div>
            ) : document ? (
              <>
                <div className="library-body">
                  <DocumentIcon name={document.name} />
                  <h3>{document.name}</h3>
                  <LibraryFacts
                    items={[
                      ['索引段落', document.chunks + ' 段'],
                      ['生效版本', current.version ?? '尚未发布'],
                    ]}
                  />
                </div>
                {current.version && !statusPending && (
                  <LibraryDocumentContent
                    key={path + current.version + document.id}
                    path={path}
                    version={current.version}
                    id={document.id}
                  />
                )}
                <LibraryFooter>
                  <Button variant="ghost" onClick={() => setSelectedDocument(undefined)}>
                    查看版本
                  </Button>
                  {!selecting && (
                    <Button
                      variant="outline"
                      disabled={unavailable}
                      onClick={() => {
                        const version =
                          removal.ids[0] === document.id ? removal.version : newVersion();
                        setRemoval({ ids: [document.id], version });
                        void prepareRemoval([document.id], version);
                      }}
                    >
                      {busy === 'remove' ? '正在准备…' : '准备移除'}
                    </Button>
                  )}
                </LibraryFooter>
              </>
            ) : (
              <>
                {!shanlan && <VersionCard version={current.version} />}
                <div className="library-body">
                  <h3>
                    {current.version
                      ? shanlan
                        ? '当前版本 ' + current.version
                        : '已发布版本'
                      : '等待首次发布'}
                  </h3>
                  <p className="muted">{libraryName}</p>
                  <LibraryFacts
                    items={[
                      ['知识库内容', status.documents.length + ' 份文档 · ' + totalChunks + ' 段'],
                      ['上一生效版本', current.previous_version ?? '暂无'],
                    ]}
                  />
                </div>
                <LibraryFooter>
                  {status.drafts.length > 0 && (
                    <Button
                      variant="ghost"
                      disabled={unavailable}
                      onClick={() => {
                        setDraftReturn('overview');
                        navigate('publish');
                      }}
                    >
                      待发布草稿（{status.drafts.length}）
                    </Button>
                  )}
                  {current.previous_version && (
                    <Button
                      variant="outline"
                      disabled={unavailable}
                      onClick={() => {
                        setRollbackId('rollback-' + crypto.randomUUID().replaceAll('-', ''));
                        setError('');
                      }}
                    >
                      <Undo2 size={15} /> 预览回滚
                    </Button>
                  )}
                </LibraryFooter>
              </>
            )}
          </LibraryPane>
        </div>
      )}
      {status && libraryName && canUseDirectory && (
        <DirectoryIngestion
          key={library}
          library={library}
          libraryName={libraryName}
          documents={status.documents}
          generation={status.current.generation}
          disabled={!!busy || statusPending}
          isolated={isolated}
          onBusy={setDirectoryBusy}
          view={section}
          showFolder={folder}
          tabs={tabBar}
          uploadTabs={uploadTabs}
          onView={navigate}
          onBatchContext={setBatchContext}
          onIsolate={markIsolated}
          onDraft={(result) => {
            setNotice(undefined);
            showDraft(result, section === 'difference' ? 'difference' : 'batch');
          }}
          onRefresh={refresh}
        />
      )}
      {status && section === 'upload' && !canUseDirectory && (
        <form className="library-grid" onSubmit={(event) => void prepare(event)}>
          <LibraryPane icon={FolderUp} title="本地上传">
            {uploadTabs && <div className="library-toolbar">{uploadTabs}</div>}
            <input
              ref={fileInput}
              className="library-file-input"
              tabIndex={-1}
              type="file"
              aria-label="选择文件"
              multiple
              accept=".md,.txt"
              disabled={unavailable}
              onChange={(event) => {
                setFiles(Array.from(event.target.files ?? []));
                setVersion(newVersion());
                setError('');
              }}
            />
            <UploadPicker
              name={files.length === 1 ? files[0].name : files.length ? '已选文本文件' : undefined}
              detail={files.length ? files.length + ' 个文件' : '支持 UTF-8 的 .md 和 .txt'}
              disabled={unavailable}
              onChoose={() => fileInput.current?.click()}
            />
            {files.length > 0 && (
              <ul className="library-list library-compact-list" aria-label="本次选择">
                {files.map((file, index) => (
                  <li key={index}>
                    <DocumentIcon name={file.name} />
                    <span>{file.name}</span>
                  </li>
                ))}
              </ul>
            )}
            <LibraryFooter>
              <LibrarySteps current={0} />
              <Button type="submit" disabled={!files.length || unavailable || isolated}>
                <ArrowUp size={15} /> {busy === 'prepare' ? '正在准备…' : '准备导入'}
              </Button>
            </LibraryFooter>
          </LibraryPane>
          <LibraryPane icon={SlidersHorizontal} title="导入设置" inspector>
            <div className="library-body">
              <h3>文本文件</h3>
              <LibraryFacts
                items={[
                  ['目标知识库', libraryName],
                  ['单批上限', '10 个文件 · 512 KiB'],
                  ['单个文件', '最多 128 KiB'],
                ]}
              />
              <p className="muted">准备时会把新增和更新文件的正文发送给设置的嵌入服务。</p>
            </div>
            <LibraryFooter>
              <span className="library-inline muted">
                <ShieldCheck size={16} /> 草稿需确认发布后才会生效。
              </span>
            </LibraryFooter>
          </LibraryPane>
        </form>
      )}
      {status && section === 'publish' && draft && (
        <div className="library-grid">
          <LibraryPane
            icon={GitCompareArrows}
            title="文件差异"
            label={removalOnly ? '移除预览' : '导入预览'}
            meta={
              draft.summary.files.filter((file) => file.action !== 'unchanged').length + ' 项变更'
            }
          >
            <div className="library-toolbar">
              <LibraryStatus tone="brand">草稿已准备</LibraryStatus>
              {status.drafts.length > 1 && (
                <select
                  aria-label="待发布版本"
                  value={draft.version}
                  disabled={unavailable}
                  onChange={(event) => {
                    setDraft(status.drafts.find((item) => item.version === event.target.value));
                    setDraftReturn('overview');
                    setError('');
                  }}
                >
                  {status.drafts.map((item) => (
                    <option key={item.version} value={item.version}>
                      {item.summary.files[0]?.name} · {item.version}
                    </option>
                  ))}
                </select>
              )}
            </div>
            <div className="library-table">
              <table>
                <thead>
                  <tr>
                    <th>操作</th>
                    <th>文件名称</th>
                    <th>段落变化</th>
                  </tr>
                </thead>
                <tbody>
                  {draft.summary.files.map((file, index) => {
                    const icons = {
                      added: Plus,
                      updated: Pencil,
                      unchanged: Files,
                      removed: Minus,
                    };
                    const Icon = icons[file.action];
                    const matches = status.documents.filter((item) => item.name === file.name);
                    const before =
                      file.action === 'added' ? 0 : matches.length === 1 ? matches[0].chunks : null;
                    const after = file.action === 'removed' ? 0 : file.chunks;
                    return (
                      <tr key={index}>
                        <td>
                          <span
                            className={
                              'library-inline tone-' +
                              {
                                added: 'success',
                                updated: 'brand',
                                unchanged: 'neutral',
                                removed: 'danger',
                              }[file.action]
                            }
                          >
                            <Icon size={14} /> {actionLabels[file.action]}
                          </span>
                        </td>
                        <td>{file.name}</td>
                        <td>{before !== null ? before + ' → ' + after : '— → ' + after} 段</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {!!draft.summary.skipped?.length && (
                <p className="muted">
                  本次跳过失败文件，保留原有版本：{draft.summary.skipped.join('、')}
                </p>
              )}
              {draft.summary.correction && (
                <section className="correction-detail" aria-label="纠错内容">
                  <h3>{draft.summary.correction.action === 'faq' ? 'FAQ 草稿' : '解析纠错草稿'}</h3>
                  <div>
                    <strong>{draft.summary.correction.action === 'faq' ? '依据' : '修改前'}</strong>
                    <p className="correction-text">{draft.summary.correction.before}</p>
                  </div>
                  <div>
                    <strong>
                      {draft.summary.correction.action === 'faq' ? '待发布正文' : '修改后'}
                    </strong>
                    <p className="correction-text">{draft.summary.correction.after}</p>
                  </div>
                </section>
              )}
              {removing && <p className="muted">发布后，新调查将无法检索本次移除的文档。</p>}
            </div>
            <LibraryFooter>
              {draftReturn === 'upload' || draftReturn === 'batch' ? (
                <LibrarySteps current={2} />
              ) : (
                <span className="muted">基于 {draft.base_version ?? '空库'}</span>
              )}
              <LibraryStatus tone="warning">待确认</LibraryStatus>
            </LibraryFooter>
          </LibraryPane>
          <LibraryPane icon={Layers2} title="发布检查器" inspector>
            <VersionCard version={draft.version} pending />
            <div className="library-body">
              <h3>生效范围</h3>
              <LibraryFacts
                items={[
                  ['知识库文档', status.documents.length + ' → ' + draft.summary.documents + ' 份'],
                  ['索引段落', totalChunks + ' → ' + draft.summary.chunks + ' 段'],
                ]}
              />
              <p className="muted">新调查使用此版，历史调查与引用保留当时的版本。</p>
              {draft.base_version !== current?.version && (
                <p role="status">草稿基于其他版本，请重新准备。</p>
              )}
            </div>
            <LibraryFooter>
              <span />
              <Button
                disabled={unavailable || draft.base_version !== current?.version}
                onClick={() => void publish()}
              >
                <Check size={15} /> {busy === 'publish' ? '正在发布…' : '确认发布'}
              </Button>
            </LibraryFooter>
          </LibraryPane>
        </div>
      )}
      {status && section === 'publish' && !draft && !statusPending && (
        <p role="status">当前没有待发布草稿。</p>
      )}
    </main>
  );
  return (
    <>
      {shanlan && (
        <Chrome page="library" action={section === 'overview' && !!libraries?.length && upload} />
      )}
      {content}
    </>
  );
}
function newVersion() {
  return 'import-' + crypto.randomUUID().replaceAll('-', '');
}
