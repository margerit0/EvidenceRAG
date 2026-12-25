import { useEffect, useRef, useState, type FormEvent } from 'react';
import { z } from 'zod';
import { ApiError } from '../lib/api';
import { importFailure } from '../lib/libraryImport';
import { Button } from './ui';

const appSchema = z.object({
  app_id: z.number().int().positive(),
  name: z.string(),
  fingerprint: z.string(),
  updated_at: z.string(),
});
const appsSchema = z.object({ apps: z.array(appSchema) });
export type GitHubAppProfile = z.infer<typeof appSchema>;

export function GitHubAppSettings({
  prefix,
  disabled,
  onApps,
}: {
  prefix: string;
  disabled: boolean;
  onApps: (apps: GitHubAppProfile[], selected?: number) => void;
}) {
  const [apps, setApps] = useState<GitHubAppProfile[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState<GitHubAppProfile>();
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
    setBusy(false);
    setApps([]);
    setSaved(undefined);
    callbacks.current([]);
    void fetch(prefix + '/github-apps', { cache: 'no-store', signal: controller.signal })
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
          setError(err instanceof ApiError ? err.message : '无法读取 GitHub App 配置。');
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
    const appId = Number(fields.get('app_id'));
    const privateKey = fields.get('private_key');
    setSaved(undefined);
    setError('');
    if (!Number.isSafeInteger(appId) || appId <= 0) {
      setError('请填写有效的 GitHub App ID。');
      return;
    }
    if (!(privateKey instanceof File) || !privateKey.name || !/\.pem$/i.test(privateKey.name)) {
      setError('请选择 GitHub 下载的 .pem 私钥文件。');
      return;
    }
    if (!privateKey.size || privateKey.size > 16 * 1024) {
      setError('私钥文件不能为空，且不能超过 16 KiB。');
      return;
    }
    active.current = true;
    const requestId = ++operation.current;
    setBusy(true);
    try {
      const response = await fetch(prefix + '/github-apps/' + appId, {
        method: 'PUT',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ private_key: await privateKey.text() }),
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

  return (
    <section aria-label="GitHub App 配置">
      <h3>GitHub App 配置</h3>
      <p className="muted">
        填写 App ID 并选择 GitHub 下载的私钥。保存时验证应用身份，私钥由后台加密保管。
      </p>
      <form className="library-fields" onSubmit={(event) => void save(event)}>
        <label>
          GitHub App ID
          <input
            name="app_id"
            inputMode="numeric"
            pattern="[0-9]+"
            required
            disabled={disabled || busy}
          />
        </label>
        <label>
          上传私钥文件（.pem）
          <input
            name="private_key"
            type="file"
            accept=".pem"
            required
            disabled={disabled || busy}
          />
        </label>
        <Button type="submit" disabled={disabled || busy}>
          {busy ? '正在验证应用…' : '验证并保存 App'}
        </Button>
      </form>
      {error && <p role="alert">{error}</p>}
      {saved && (
        <p role="status">
          已保存 {saved.name}（App ID {saved.app_id}），可连接仓库。
        </p>
      )}
      {!!apps.length && (
        <p className="muted">
          已配置：{apps.map((app) => `${app.name} (${app.app_id})`).join('、')}
        </p>
      )}
    </section>
  );
}
