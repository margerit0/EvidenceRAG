import { useEffect, useRef, useState, type FormEvent } from 'react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { importFailure } from '../lib/libraryImport';
import { Button } from './ui';

const appSchema = z.object({ app_id: z.string(), updated_at: z.string() });
const appsSchema = z.object({ apps: z.array(appSchema) });
export type FeishuAppProfile = z.infer<typeof appSchema>;

export function FeishuAppSettings({
  prefix,
  disabled,
  onApps,
  source,
  onBound,
}: {
  prefix: string;
  disabled: boolean;
  onApps: (apps: FeishuAppProfile[], selected?: string) => void;
  source?: { id: string; app_id: string; use_saved_app: boolean };
  onBound?: () => void;
}) {
  const [apps, setApps] = useState<FeishuAppProfile[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState<FeishuAppProfile>();
  const [bound, setBound] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  const callbacks = useRef(onApps);
  const active = useRef(false);
  const operation = useRef(0);
  useEffect(() => {
    callbacks.current = onApps;
  }, [onApps]);

  useEffect(() => {
    const requestId = ++operation.current;
    active.current = false;
    const controller = new AbortController();
    formRef.current?.reset();
    setBusy(false);
    setApps([]);
    setSaved(undefined);
    setBound(false);
    setError('');
    callbacks.current([]);
    void fetch(prefix + '/feishu-apps', { cache: 'no-store', signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw importFailure(response, await response.json().catch(() => null));
        const result = appsSchema.parse(await response.json());
        if (!controller.signal.aborted && requestId === operation.current) {
          setApps(result.apps);
          callbacks.current(result.apps);
          setError('');
        }
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted && requestId === operation.current)
          setError(err instanceof ApiError ? err.message : '无法读取飞书应用配置。');
      });
    return () => {
      controller.abort();
      operation.current++;
    };
  }, [prefix]);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (active.current || disabled) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const appId = String(fields.get('app_id') ?? '').trim();
    const secret = String(fields.get('app_secret') ?? '').trim();
    setSaved(undefined);
    setError('');
    if (!/^[A-Za-z0-9_-]{1,128}$/.test(appId) || !/^[!-~]{1,512}$/.test(secret)) {
      setError('请填写飞书开发者后台的 App ID 和 App Secret。');
      return;
    }
    active.current = true;
    const requestId = ++operation.current;
    setBusy(true);
    try {
      const response = await fetch(prefix + '/feishu-apps/' + encodeURIComponent(appId), {
        method: 'PUT',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ app_secret: secret }),
      });
      if (!response.ok) throw importFailure(response, await response.json().catch(() => null));
      const profile = appSchema.parse(await response.json());
      if (requestId !== operation.current) return;
      const next = [...apps.filter((app) => app.app_id !== profile.app_id), profile];
      setApps(next);
      setSaved(profile);
      callbacks.current(next, profile.app_id);
      form.reset();
    } catch (err) {
      if (requestId !== operation.current) return;
      setError(err instanceof ApiError ? err.message : '应用配置未确认，请重试。');
    } finally {
      if (requestId === operation.current) {
        active.current = false;
        setBusy(false);
      }
    }
  }

  async function bind() {
    if (active.current || disabled || !source) return;
    active.current = true;
    const requestId = ++operation.current;
    setBusy(true);
    setError('');
    try {
      const response = await fetch(prefix + '/feishu/' + source.id + '/app', {
        method: 'POST',
        cache: 'no-store',
      });
      if (!response.ok) throw importFailure(response, await response.json().catch(() => null));
      if (requestId !== operation.current) return;
      setBound(true);
      onBound?.();
    } catch (err) {
      if (requestId !== operation.current) return;
      setError(err instanceof ApiError ? err.message : '未能将应用用于此来源，请重试。');
    } finally {
      if (requestId === operation.current) {
        active.current = false;
        setBusy(false);
      }
    }
  }

  return (
    <section aria-label="飞书应用配置">
      <h3>飞书应用配置</h3>
      <p className="muted">
        从飞书开发者后台「凭证与基础信息」复制 App ID 和 App
        Secret。验证后由后台加密保存，供当前知识库使用。
      </p>
      <form ref={formRef} className="library-fields" onSubmit={(event) => void save(event)}>
        <label>
          飞书 App ID
          <input
            name="app_id"
            maxLength={128}
            required
            disabled={disabled || busy}
            defaultValue={source?.app_id}
            readOnly={!!source}
          />
        </label>
        <label>
          飞书 App Secret
          <input
            name="app_secret"
            type="password"
            autoComplete="new-password"
            maxLength={512}
            required
            disabled={disabled || busy}
          />
        </label>
        <Button type="submit" disabled={disabled || busy}>
          {busy ? '正在验证应用…' : '验证并保存飞书应用'}
        </Button>
      </form>
      {error && <p role="alert">{error}</p>}
      {saved && <p role="status">已保存飞书应用 {saved.app_id}，可连接资料。</p>}
      {!!apps.length && <p className="muted">已配置：{apps.map((app) => app.app_id).join('、')}</p>}
      {source && (
        <>
          <p className="muted">
            {source.use_saved_app || bound
              ? '当前来源已使用网页保存的应用凭证。'
              : '当前来源使用后台环境配置。保存凭证后，确认将应用用于此来源，再重新核对权限。'}
          </p>
          <Button
            variant="outline"
            disabled={
              disabled ||
              busy ||
              source.use_saved_app ||
              bound ||
              !apps.some((app) => app.app_id === source.app_id)
            }
            onClick={() => void bind()}
          >
            将应用用于此来源
          </Button>
        </>
      )}
      <p className="muted">
        仍需在飞书为应用授予目标根节点的阅读权限。连接后只同步指定根节点及其子树。
      </p>
    </section>
  );
}
