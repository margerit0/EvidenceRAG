import { useEffect, useState } from 'react';
import { Files, GitCompareArrows } from 'lucide-react';
import { z } from 'zod';
import {
  actionLabels,
  documentContentSchema,
  rollbackPreviewSchema,
  type LibraryRelease,
} from '../lib/libraryImport';
import { ContentState, documentContentPath, useLibraryRead } from './LibraryDocumentContent';
import { DocumentIcon, LibraryFooter, LibraryPane, LibraryStatus } from './LibraryLayout';
import { Button } from './ui';

type PreviewFile = z.infer<typeof rollbackPreviewSchema>['files'][number];

function Comparison({
  path,
  current,
  file,
  onReady,
}: {
  path: string;
  current: LibraryRelease;
  file: PreviewFile;
  onReady: (id: string | undefined) => void;
}) {
  const before = useLibraryRead(
    documentContentSchema,
    file.action !== 'added' && current.version
      ? documentContentPath(path, current.version, file.id)
      : undefined,
  );
  const after = useLibraryRead(
    documentContentSchema,
    file.action !== 'removed' && current.previous_version
      ? documentContentPath(path, current.previous_version, file.id)
      : undefined,
  );
  useEffect(() => {
    const ready =
      (file.action === 'added' || Boolean(before.data)) &&
      (file.action === 'removed' || Boolean(after.data)) &&
      !before.loading &&
      !after.loading;
    onReady(ready ? file.id : undefined);
  }, [before.data, after.data, before.loading, after.loading, file.action, file.id, onReady]);
  return (
    <div className="library-content-comparison">
      <section aria-label="当前版本正文">
        <h4>当前版本</h4>
        <p className="muted library-content-version">{current.version}</p>
        {file.action === 'added' ? (
          <p className="library-content-absent">当前版本不存在此文件，回滚后将恢复。</p>
        ) : (
          <ContentState read={before} />
        )}
      </section>
      <section aria-label="回滚后正文">
        <h4>回滚后</h4>
        <p className="muted library-content-version">{current.previous_version}</p>
        {file.action === 'removed' ? (
          <p className="library-content-absent">回滚后不存在此文件，将从生效资料中移除。</p>
        ) : (
          <ContentState read={after} />
        )}
      </section>
    </div>
  );
}

export function LibraryRollbackPreview({
  path,
  current,
  disabled,
  busy,
  onCancel,
  onConfirm,
}: {
  path: string;
  current: LibraryRelease;
  disabled: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (current: LibraryRelease) => void;
}) {
  const suffix =
    current.version && current.previous_version
      ? path +
        '/rollback-preview?' +
        new URLSearchParams({
          version: current.version,
          previous_version: current.previous_version,
          generation: String(current.generation),
        })
      : undefined;
  const read = useLibraryRead(rollbackPreviewSchema, suffix);
  const [selected, setSelected] = useState<string>();
  const [readyFile, setReadyFile] = useState<string>();
  const preview = read.data;
  const valid =
    preview &&
    preview.current.version === current.version &&
    preview.current.previous_version === current.previous_version &&
    preview.current.generation === current.generation;
  const file =
    preview?.files.find((item) => item.id === selected) ??
    preview?.files.find((item) => item.action !== 'unchanged') ??
    preview?.files[0];
  return (
    <section className="library-rollback-workspace" aria-label="回滚预览">
      <div className="library-message">
        <h2>回滚预览</h2>
        <p>
          当前版本 {current.version}，将切回 {current.previous_version}。
        </p>
        <p className="muted">以下变化以回滚后的版本为准。确认后，新调查将使用切回的版本。</p>
      </div>
      {read.loading && <p role="status">正在读取回滚文件变化…</p>}
      {(read.error || (preview && !valid)) && (
        <div className="library-content-error library-message">
          <p role="alert">{read.error || '知识库已切换版本，请刷新后再操作。'}</p>
          <Button variant="outline" onClick={read.retry}>
            重试读取回滚预览
          </Button>
        </div>
      )}
      {valid && preview && (
        <div className="library-grid library-comparison-grid">
          <LibraryPane
            icon={Files}
            title="文件变化"
            label="回滚文件"
            meta={preview.files.length + ' 份文档'}
          >
            <div className="library-body library-change-summary">
              {Object.entries(actionLabels).map(([action, label]) => (
                <span key={action}>
                  {label} {preview.files.filter((item) => item.action === action).length}
                </span>
              ))}
            </div>
            <ul className="library-list">
              {preview.files.map((item) => (
                <li key={item.id}>
                  <button
                    type="button"
                    className="library-row"
                    aria-pressed={file?.id === item.id}
                    disabled={disabled}
                    onClick={() => setSelected(item.id)}
                  >
                    <DocumentIcon name={item.name} />
                    <strong>{item.name}</strong>
                    <span className="library-row-end">
                      <LibraryStatus tone={item.action === 'unchanged' ? 'neutral' : 'brand'}>
                        {actionLabels[item.action]}
                      </LibraryStatus>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            {!preview.files.length && <p className="library-body muted">两个版本均没有文件。</p>}
          </LibraryPane>
          <LibraryPane
            icon={GitCompareArrows}
            title={file?.name ?? '文件内容对照'}
            label="回滚内容对照"
            inspector
          >
            <div className="library-body">
              {file && (
                <>
                  <LibraryStatus tone="brand">{actionLabels[file.action]}</LibraryStatus>
                  <Comparison
                    key={file.id}
                    path={path}
                    current={preview.current}
                    file={file}
                    onReady={setReadyFile}
                  />
                </>
              )}
            </div>
            <LibraryFooter>
              <Button variant="ghost" disabled={disabled} onClick={onCancel}>
                取消回滚
              </Button>
              <Button
                disabled={disabled || !valid || Boolean(file && readyFile !== file.id)}
                onClick={() => onConfirm(preview.current)}
              >
                {busy ? '正在回滚…' : '确认回滚'}
              </Button>
            </LibraryFooter>
          </LibraryPane>
        </div>
      )}
      {!valid && (
        <LibraryFooter>
          <Button variant="ghost" disabled={disabled} onClick={onCancel}>
            取消回滚
          </Button>
          <Button disabled>确认回滚</Button>
        </LibraryFooter>
      )}
    </section>
  );
}
