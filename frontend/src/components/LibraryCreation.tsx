import { useEffect, useRef, useState, type FormEvent } from 'react';
import { Plus } from 'lucide-react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { importRequest } from '../lib/libraryImport';
import { Button, Dialog } from './ui';

const librarySchema = z.object({ id: z.string(), name: z.string() });
export type CreatedLibrary = z.infer<typeof librarySchema>;

export function LibraryCreation({
  disabled,
  onBusy,
  onCreated,
}: {
  disabled: boolean;
  onBusy: (busy: boolean) => void;
  onCreated: (library: CreatedLibrary) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const requestId = useRef('');
  const active = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current || disabled) return;
    const form = event.currentTarget;
    const name = String(new FormData(form).get('name') ?? '').trim();
    setError('');
    if (!name || name.length > 100 || /[\u0000-\u001f\u007f]/.test(name)) {
      setError('请填写 1–100 个字符的知识库名称。');
      return;
    }
    requestId.current ||= crypto.randomUUID().replaceAll('-', '');
    active.current = true;
    setBusy(true);
    onBusy(true);
    try {
      const library = await importRequest(librarySchema, '', {
        method: 'POST',
        body: { name, request_id: requestId.current },
      });
      if (!mounted.current) return;
      onCreated(library);
      requestId.current = '';
      form.reset();
      setOpen(false);
    } catch (err) {
      if (mounted.current)
        setError(err instanceof ApiError ? err.message : '未确认创建结果，请重试。');
    } finally {
      active.current = false;
      if (mounted.current) {
        setBusy(false);
        onBusy(false);
      }
    }
  }

  return (
    <Dialog
      title="新建知识库"
      description="新知识库仅你可访问。创建后可以上传资料或连接 GitHub 来源。"
      open={open}
      onOpenChange={(value) => {
        if (!busy) {
          setOpen(value);
          setError('');
        }
      }}
      trigger={
        <Button variant="outline" disabled={disabled || busy}>
          <Plus size={16} /> 新建知识库
        </Button>
      }
    >
      <form className="library-fields" onSubmit={(event) => void create(event)}>
        <label>
          知识库名称
          <input
            name="name"
            placeholder="例如：RagData"
            required
            maxLength={100}
            disabled={busy}
            onChange={() => {
              requestId.current = '';
              setError('');
            }}
          />
        </label>
        {error && <p role="alert">{error}</p>}
        <Button type="submit" disabled={busy}>
          {busy ? '正在创建…' : '创建知识库'}
        </Button>
      </form>
    </Dialog>
  );
}
