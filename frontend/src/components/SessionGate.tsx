import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Layers2 } from 'lucide-react';
import { ApiError } from '../lib/api';
import { getSession, signIn, signOut, type Session } from '../lib/session';
import { Button } from './ui';
import { AppearanceToggle } from './AppearanceToggle';
import { LibraryImportButton } from './LibraryImport';

export type WorkbenchSession = {
  session: Session;
  libraryId: string;
  setLibraryId: (id: string) => void;
  onSignOut: () => void;
  onAccessLost: () => void;
};

export function SessionGate({
  children,
  onSignIn,
}: {
  children: (scope: WorkbenchSession) => ReactNode;
  onSignIn: () => void;
}) {
  const [session, setSession] = useState<Session | null>();
  const [library, setLibrary] = useState('');
  const [busy, setBusy] = useState(false);
  const [retryLogout, setRetryLogout] = useState(false);
  const [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  const channel = useRef<BroadcastChannel | null>(null);
  const changingAccount = useRef(false);

  const refresh = useCallback(async (clear = false) => {
    if (changingAccount.current) return;
    if (clear) setSession(undefined);
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    try {
      const value = await getSession(controller.signal);
      if (!controller.signal.aborted) {
        setSession(value);
        setError('');
      }
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ApiError && err.status === 401) setSession(null);
      else if (clear) {
        setSession(null);
        setError('暂时无法验证会话。');
      }
    } finally {
      if (request.current === controller) request.current = null;
    }
  }, []);

  useEffect(() => {
    void refresh(true);
    const accountUpdates = new BroadcastChannel('zhrag-shared-session');
    channel.current = accountUpdates;
    accountUpdates.onmessage = () => void refresh(true);
    return () => {
      request.current?.abort();
      accountUpdates.close();
      channel.current = null;
    };
  }, [refresh]);

  const userId = session?.user.id;
  useEffect(() => {
    if (!userId) return;
    const poll = () => {
      if (!request.current) void refresh();
    };
    const timer = window.setInterval(poll, 1500);
    window.addEventListener('focus', poll);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', poll);
    };
  }, [refresh, userId]);

  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (changingAccount.current) return;
    changingAccount.current = true;
    request.current?.abort();
    setError('');
    setBusy(true);
    const form = event.currentTarget;
    const values = new FormData(form);
    form.reset();
    try {
      const value = await signIn(String(values.get('username')), String(values.get('password')));
      onSignIn();
      setLibrary('');
      setSession(value);
      channel.current?.postMessage('session-changed');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '暂时无法登录，请重试。');
    } finally {
      changingAccount.current = false;
      setBusy(false);
    }
  }

  async function logout() {
    if (changingAccount.current) return;
    changingAccount.current = true;
    request.current?.abort();
    setSession(null);
    setLibrary('');
    setBusy(true);
    setError('');
    setRetryLogout(false);
    try {
      await signOut();
      channel.current?.postMessage('session-changed');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        channel.current?.postMessage('session-changed');
      } else {
        setRetryLogout(true);
        setError('服务尚未确认退出。请重试。');
      }
    } finally {
      changingAccount.current = false;
      setBusy(false);
    }
  }

  const libraryId = session?.libraries.some((item) => item.id === library)
    ? library
    : (session?.libraries[0]?.id ?? '');
  if (session) {
    return children({
      session,
      libraryId,
      setLibraryId: setLibrary,
      onSignOut: () => void logout(),
      onAccessLost: () => void refresh(true),
    });
  }

  return (
    <>
      <div className="glacier-wallpaper" aria-hidden="true" />
      <main className="session-shell">
        <section className="session-panel" aria-labelledby="session-title">
          <AppearanceToggle />
          <span className="brand-mark">
            <Layers2 size={22} strokeWidth={1.7} />
          </span>
          <h1 id="session-title">登录 RAG 工作台</h1>
          {error && <p role="alert">{error}</p>}
          {session === undefined || busy ? (
            <p role="status">{session === undefined ? '正在验证会话…' : '正在处理…'}</p>
          ) : retryLogout ? (
            <Button type="button" onClick={() => void logout()}>
              重试退出
            </Button>
          ) : (
            <form onSubmit={(event) => void login(event)}>
              <label htmlFor="session-username">用户名</label>
              <input
                id="session-username"
                name="username"
                autoComplete="username"
                maxLength={64}
                required
              />
              <label htmlFor="session-password">密码</label>
              <input
                id="session-password"
                name="password"
                type="password"
                autoComplete="current-password"
                maxLength={256}
                required
              />
              <Button type="submit">登录</Button>
            </form>
          )}
        </section>
      </main>
    </>
  );
}

export function LibraryAccess({
  scope,
  onManageLibrary,
}: {
  scope: WorkbenchSession;
  onManageLibrary: () => void;
}) {
  return (
    <>
      <div className="glacier-wallpaper" aria-hidden="true" />
      <main className="session-shell">
        <section className="session-panel" aria-labelledby="access-title">
          <AppearanceToggle />
          <span className="brand-mark">
            <Layers2 size={22} strokeWidth={1.7} />
          </span>
          <h1 id="access-title">知识库访问</h1>
          <p>{scope.session.user.username} 当前没有可访问的知识库。</p>
          {scope.session.library_imports && <LibraryImportButton onClick={onManageLibrary} />}
          <Button variant="outline" onClick={scope.onSignOut}>
            退出登录
          </Button>
        </section>
      </main>
    </>
  );
}
