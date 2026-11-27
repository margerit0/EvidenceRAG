import { useEffect, useRef, useState } from 'react';
import { Search, X } from 'lucide-react';
import { accessLost, findInvestigationSources, type InvestigationSource } from '../lib/api';
import { Button, Dialog } from './ui';

export function InvestigationSourcePicker({
  libraryId,
  selected,
  disabled,
  onSelect,
  onAccessLost,
}: {
  libraryId: string;
  selected?: InvestigationSource;
  disabled: boolean;
  onSelect: (source?: InvestigationSource) => void;
  onAccessLost: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<InvestigationSource[]>();
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  function setDialogOpen(next: boolean) {
    if (!next) {
      request.current?.abort();
      request.current = null;
      setQuery('');
      setResults(undefined);
      setSearching(false);
      setError('');
    }
    setOpen(next);
  }

  async function search() {
    const term = query.trim();
    if (!term || request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setSearching(true);
    setResults(undefined);
    setError('');
    try {
      const sources = await findInvestigationSources(libraryId, term, controller.signal);
      if (!controller.signal.aborted) setResults(sources);
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (accessLost(cause)) {
        onAccessLost();
        return;
      }
      setError('查找来源失败，请重试。');
    } finally {
      if (request.current === controller) {
        request.current = null;
        setSearching(false);
      }
    }
  }

  return (
    <div className="investigation-source">
      <Dialog
        open={open}
        onOpenChange={setDialogOpen}
        title="选择调查来源"
        description="按文件名、编号或关键词查找当前知识库中的来源。"
        trigger={
          <Button type="button" size="sm" variant="outline" disabled={disabled}>
            <Search size={14} /> {selected ? '更换来源' : '选择来源'}
          </Button>
        }
      >
        <form
          className="source-search"
          onSubmit={(event) => {
            event.preventDefault();
            event.stopPropagation();
            void search();
          }}
        >
          <label className="sr-only" htmlFor="source-query">
            来源关键词
          </label>
          <input
            id="source-query"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="文件名、编号或关键词"
            maxLength={2000}
            disabled={searching}
          />
          <Button type="submit" disabled={searching || !query.trim()}>
            {searching ? '查找中…' : '查找'}
          </Button>
        </form>
        {error && <p role="alert">{error}</p>}
        {results?.length === 0 && <p role="status">没有找到来源。</p>}
        {!!results?.length && (
          <ul className="source-options" aria-label="匹配的来源">
            {results.map((source) => (
              <li key={source.key}>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => {
                    onSelect(source);
                    setDialogOpen(false);
                  }}
                >
                  {source.label}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </Dialog>
      {selected && (
        <>
          <span className="source-selected" title={selected.label}>
            {selected.label}
          </span>
          <Button
            type="button"
            size="icon"
            variant="ghost"
            aria-label="清除来源"
            disabled={disabled}
            onClick={() => onSelect(undefined)}
          >
            <X size={14} />
          </Button>
        </>
      )}
    </div>
  );
}
