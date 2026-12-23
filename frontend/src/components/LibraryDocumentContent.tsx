import { useEffect, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { documentContentSchema, importRequest, type DocumentContent } from '../lib/libraryImport';
import { Button } from './ui';

export function useLibraryRead<T>(schema: z.ZodType<T>, suffix: string | undefined) {
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<{ key: string; pending: boolean; data?: T; error?: string }>();
  useEffect(() => {
    if (!suffix) return;
    const controller = new AbortController();
    setState({ key: suffix, pending: true });
    void importRequest(schema, suffix, { signal: controller.signal })
      .then((data) => {
        if (!controller.signal.aborted) setState({ key: suffix, pending: false, data });
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setState({
            key: suffix,
            pending: false,
            error: err instanceof ApiError ? err.message : '内容暂时无法读取，请重试。',
          });
      });
    return () => controller.abort();
  }, [schema, suffix, revision]);
  const current = suffix && state?.key === suffix ? state : undefined;
  return {
    data: current?.data,
    error: current?.error,
    loading: Boolean(suffix && (!current || current.pending)),
    retry: () => setRevision((value) => value + 1),
  };
}

export function documentContentPath(path: string, version: string, id: string) {
  return path + '/documents/content?' + new URLSearchParams({ version, document_id: id });
}

export function DocumentBody({ content }: { content: DocumentContent }) {
  return (
    <>
      <p className="library-content-caption muted">已发布索引正文 · {content.chunks.length} 段</p>
      <div className="library-document-text" role="region" aria-label="已发布索引正文" tabIndex={0}>
        {content.chunks.map((chunk) => (
          <section key={chunk.id}>
            <h4>{chunk.heading || `第 ${chunk.ordinal + 1} 段`}</h4>
            <pre>{chunk.text}</pre>
          </section>
        ))}
      </div>
      {(content.review_url || content.original_url) && (
        <div className="library-original-links">
          {content.review_url && (
            <a
              className="text-link"
              href={content.review_url}
              target="_blank"
              rel="noopener noreferrer"
            >
              打开版本原件 <ExternalLink size={13} />
            </a>
          )}
          {content.original_url && (
            <a
              className="text-link"
              href={content.original_url}
              target="_blank"
              rel="noopener noreferrer"
            >
              下载原件 <ExternalLink size={13} />
            </a>
          )}
        </div>
      )}
    </>
  );
}

export function ContentState({
  read,
}: {
  read: ReturnType<typeof useLibraryRead<DocumentContent>>;
}) {
  if (read.loading) return <p role="status">正在读取正文…</p>;
  if (read.error)
    return (
      <div className="library-content-error">
        <p role="alert">{read.error}</p>
        <Button variant="outline" size="sm" onClick={read.retry}>
          重试读取正文
        </Button>
      </div>
    );
  return read.data ? <DocumentBody content={read.data} /> : null;
}

export function LibraryDocumentContent({
  path,
  version,
  id,
}: {
  path: string;
  version: string;
  id: string;
}) {
  const read = useLibraryRead(documentContentSchema, documentContentPath(path, version, id));
  return (
    <div className="library-body library-content">
      <ContentState read={read} />
    </div>
  );
}
