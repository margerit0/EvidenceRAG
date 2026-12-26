import { z } from 'zod';
import { ApiError } from './api';

const accessSchema = z.object({
  users: z.array(
    z.object({ id: z.string(), username: z.string(), enabled: z.boolean(), is_admin: z.boolean() }),
  ),
  libraries: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      all_users: z.boolean(),
      restricted_only: z.boolean(),
    }),
  ),
  memberships: z.array(z.object({ library_id: z.string(), user_id: z.string() })),
});

export type Access = z.infer<typeof accessSchema>;
export type Policy = { all_users: boolean; member_ids: string[] };

export async function loadAccess(signal: AbortSignal) {
  const response = await fetch('/api/admin/access', { signal, cache: 'no-store' });
  if (!response.ok) throw new ApiError('load_failed', '无法读取权限，请确认管理员身份后重试。');
  return accessSchema.parse(await response.json());
}

const errors: Record<string, string> = {
  stale_library_access: '该库的权限已被修改，请重新加载后再编辑。',
  disabled_library_member: '所选账号已停用，请重新加载后再编辑。',
  restricted_library_required: '已配置 GitHub 或飞书来源或凭据的知识库仅限成员访问。',
  authentication_required: '登录已失效，请重新登录。',
  access_denied: '没有权限或知识库已不可用，请重新加载。',
};

export async function saveAccess(id: string, policy: Policy, expected: Policy) {
  const response = await fetch('/api/admin/libraries/' + encodeURIComponent(id) + '/access', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...policy, expected }),
  });
  if (response.status !== 204) {
    const { code } = await response.json();
    throw new ApiError(code, errors[code] ?? '未确认保存结果，请重新加载并核对权限。');
  }
}
