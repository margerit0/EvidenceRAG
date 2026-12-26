import { useEffect, useRef, useState } from 'react';
import { FileText, FolderOpen, Search } from 'lucide-react';
import { Dialog } from '../components/ui';
import { LibraryDocumentContent, useLibraryRead } from '../components/LibraryDocumentContent';
import { statusSchema } from '../lib/libraryImport';
import { accessLost, searchPassages } from '../lib/api';
import { safeSourceUrl } from '../lib/model';
import type { WorkbenchSession } from '../components/SessionGate';

function Catalog({ library }: { library: string }) {
  const path = '/' + encodeURIComponent(library);
  const { data, error, loading, retry } = useLibraryRead(statusSchema, path);
  const [selected, select] = useState<string>();
  if (loading) return <p role="status">正在读取目录…</p>;
  if (error)
    return (
      <p role="alert">
        {error} <button onClick={retry}>重试</button>
      </p>
    );
  if (!data?.current.version || data.isolated || !data.documents.length)
    return <p>暂无可浏览的已发布文档。</p>;
  if (selected)
    return (
      <>
        <button type="button" onClick={() => select(undefined)}>
          返回目录
        </button>
        <LibraryDocumentContent path={path} version={data.current.version} id={selected} />
      </>
    );
  return data.documents.map((doc) => (
    <button key={doc.id} type="button" className="sl-row" onClick={() => select(doc.id)}>
      <FileText size={17} />
      <span>{doc.name}</span>
      <small>{doc.chunks} 段</small>
    </button>
  ));
}

function PassageSearch({ scope }: { scope: WorkbenchSession }) {
  const [library, setLibrary] = useState(scope.libraryId);
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<Awaited<ReturnType<typeof searchPassages>>>();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  async function search() {
    if (!query.trim() || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setHits(undefined);
    setFailed(false);
    try {
      const result = await searchPassages(library, query.trim(), controller.signal);
      if (!controller.signal.aborted) setHits(result);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (accessLost(error)) scope.onAccessLost();
      else setFailed(true);
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <>
      <form
        className="sl-search"
        onSubmit={(event) => {
          event.preventDefault();
          event.stopPropagation();
          void search();
        }}
      >
        <select
          aria-label="检索知识库"
          value={library}
          disabled={busy}
          onChange={(e) => {
            setLibrary(e.target.value);
            setHits(undefined);
          }}
        >
          {scope.session.libraries.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
        <input
          aria-label="文档关键词"
          placeholder="输入文件名或关键词"
          value={query}
          maxLength={2000}
          disabled={busy}
          onChange={(e) => {
            setQuery(e.target.value);
            setHits(undefined);
          }}
        />
        <button className="sl-primary" disabled={!query.trim() || busy}>
          {busy ? '检索中…' : '检索'}
        </button>
      </form>
      {failed && <p role="alert">暂时无法检索，请重试。</p>}
      {hits?.length === 0 && <p>没有匹配的文档。</p>}
      {hits?.map(({ source_key, metadata, text, text_truncated }, idx) => {
        const href = safeSourceUrl(metadata.source_url ?? null);
        return (
          <article className="sl-passage" key={idx}>
            <b>{metadata.path || source_key}</b>
            {href && (
              <a href={href} target="_blank" rel="noopener noreferrer">
                打开原文
              </a>
            )}
            <p>
              {text}
              {text_truncated ? '…' : ''}
            </p>
          </article>
        );
      })}
    </>
  );
}

export function Documents({
  scope,
  browse = false,
}: {
  scope: WorkbenchSession;
  browse?: boolean;
}) {
  const catalog = browse && scope.session.library_imports;
  const library = scope.session.libraries.find((item) => item.id === scope.libraryId);
  return (
    <Dialog
      className="sl-dialog"
      title={catalog ? (library?.name ?? '浏览文档') : '文档检索'}
      description={catalog ? '已发布文档' : '在已授权的知识库中查找原文片段。'}
      trigger={
        browse ? (
          <button type="button" className="sl-quiet sl-browse">
            <FolderOpen size={17} />
            浏览文档
          </button>
        ) : (
          <button type="button" className="sl-row">
            <Search size={19} />
            文档检索
          </button>
        )
      }
    >
      {catalog ? (
        <Catalog library={scope.libraryId} />
      ) : (
        <PassageSearch
          key={JSON.stringify(scope.session.libraries.map((item) => item.id).sort())}
          scope={scope}
        />
      )}
    </Dialog>
  );
}
