import { z } from 'zod';
import { ApiError } from './api';

const sessionSchema = z.object({
  user: z.object({ id: z.string(), username: z.string(), is_admin: z.boolean() }),
  library_imports: z.boolean().optional(),
  libraries: z.array(z.object({ id: z.string(), name: z.string() })),
});

export type Session = z.infer<typeof sessionSchema>;

async function sessionRequest(path: string, init?: RequestInit) {
  const response = await fetch(`/api/session${path}`, { cache: 'no-store', ...init });
  if (!response.ok) {
    const message =
      response.status === 401 ? '用户名或密码无效，或账号已停用。' : '身份服务暂时不可用。';
    throw new ApiError('session_failed', message, response.status);
  }
  return response;
}

export async function getSession(signal: AbortSignal) {
  return sessionSchema.parse(await (await sessionRequest('', { signal })).json());
}

export async function signIn(username: string, password: string) {
  const response = await sessionRequest('/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  return sessionSchema.parse(await response.json());
}

export async function signOut() {
  await sessionRequest('/logout', { method: 'POST' });
}
