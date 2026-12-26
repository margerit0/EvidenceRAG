import { useEffect, useState } from 'react';
import { Globe2, LockKeyhole, ShieldCheck } from 'lucide-react';
import { ApiError } from '../lib/api';
import { loadAccess, saveAccess, type Access, type Policy } from '../lib/libraryPermissions';
import { Button, Dialog } from './ui';
import './permissions.css';

type Props = {
  username: string;
  library: string;
  disabled?: boolean;
  onSaved?: (visibilityChanged: boolean) => void;
};

export function LibraryPermissions(props: Props) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  return (
    <Dialog
      title="知识库权限"
      description="选择知识库，设置哪些账号可以查询其中的资料。"
      open={open}
      onOpenChange={(value) => {
        if (!saving) setOpen(value);
      }}
      trigger={
        <Button variant="outline" disabled={props.disabled}>
          <ShieldCheck size={16} /> 权限管理
        </Button>
      }
    >
      {open && <Editor {...props} saving={saving} setSaving={setSaving} />}
    </Dialog>
  );
}

function policyFor(access: Access, library: Access['libraries'][number]): Policy {
  return {
    all_users: library.all_users,
    member_ids: access.memberships
      .filter((item) => item.library_id === library.id)
      .map((item) => item.user_id),
  };
}

function Editor({
  username,
  library: preferred,
  onSaved,
  saving,
  setSaving,
}: Props & { saving: boolean; setSaving: (value: boolean) => void }) {
  const [access, setAccess] = useState<Access>();
  const [id, setId] = useState(preferred);
  const [revision, setRevision] = useState(0);
  const [draft, setDraft] = useState<Policy>();
  const [search, setSearch] = useState('');
  const [error, setError] = useState('');
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void loadAccess(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setAccess(data);
      })
      .catch((err: unknown) => {
        if (!controller.signal.aborted)
          setError(err instanceof ApiError ? err.message : '暂时无法读取权限。');
      });
    return () => controller.abort();
  }, [revision]);

  function edit(next?: Policy) {
    setDraft(next);
    setError('');
    setSaved(false);
  }

  const reload = (
    <Button
      variant="outline"
      disabled={saving}
      onClick={() => {
        edit();
        setSearch('');
        setAccess(undefined);
        setRevision((value) => value + 1);
      }}
    >
      重新加载
    </Button>
  );
  if (!access)
    return error ? (
      <>
        <p role="alert">{error}</p>
        {reload}
      </>
    ) : (
      <p role="status">正在读取权限…</p>
    );
  const library = access.libraries.find((item) => item.id === id) ?? access.libraries[0];
  if (!library) return <p role="status">当前没有可管理的知识库。</p>;
  const original = policyFor(access, library);
  const policy = draft ?? original;
  const members = new Set(policy.member_ids);
  const dirty =
    policy.all_users !== original.all_users ||
    members.size !== original.member_ids.length ||
    original.member_ids.some((member) => !members.has(member));
  const me = access.users.find((user) => user.username === username);
  const visible = (value: Policy) => value.all_users || (!!me && value.member_ids.includes(me.id));
  const selected = access.users.filter((user) => user.enabled && members.has(user.id)).length;
  const users = access.users.filter((user) => user.username.includes(search.trim().toLowerCase()));

  async function save() {
    if (!access || !library || !dirty || saving) return;
    setSaving(true);
    setError('');
    try {
      await saveAccess(library.id, policy, original);
      setAccess({
        ...access,
        libraries: access.libraries.map((item) =>
          item.id === library.id ? { ...item, all_users: policy.all_users } : item,
        ),
        memberships: [
          ...access.memberships.filter((item) => item.library_id !== library.id),
          ...policy.member_ids.map((user_id) => ({ library_id: library.id, user_id })),
        ],
      });
      setDraft(undefined);
      setSaved(true);
      onSaved?.(visible(original) !== visible(policy));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : '未确认保存结果，请重新加载并核对权限。');
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="permissions">
      <label>
        知识库
        <select
          disabled={saving || dirty}
          value={library.id}
          onChange={(event) => {
            setId(event.target.value);
            setSearch('');
            edit();
          }}
        >
          {access.libraries.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
              {access.libraries.some((other) => other.name === item.name && other.id !== item.id)
                ? ' (' + item.id + ')'
                : ''}{' '}
              · {item.all_users ? '所有用户' : '仅限成员'}
            </option>
          ))}
        </select>
      </label>
      <fieldset disabled={saving}>
        <legend>访问范围</legend>
        <div className="permissions-modes">
          <label>
            <input
              type="radio"
              name="scope"
              checked={!policy.all_users}
              onChange={() => edit({ ...policy, all_users: false })}
            />
            <LockKeyhole size={15} /> 仅限成员
          </label>
          <label>
            <input
              type="radio"
              name="scope"
              disabled={library.restricted_only}
              checked={policy.all_users}
              onChange={() => edit({ ...policy, all_users: true })}
            />
            <Globe2 size={15} /> 所有用户
          </label>
        </div>
        {library.restricted_only && (
          <p className="muted">该库已配置 GitHub 或飞书来源或凭据，仅支持成员访问。</p>
        )}
        {policy.all_users ? (
          <p>
            所有已登录的有效账号均可查询，包括以后新增的账号。切回仅限成员时会沿用当前名单（
            {selected} 人）。
          </p>
        ) : (
          <>
            <label>
              成员名单 · 已选 {selected} 人
              <input
                type="search"
                placeholder="搜索用户名"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <div className="permissions-users">
              {users.map((user) => (
                <label key={user.id}>
                  <input
                    type="checkbox"
                    checked={members.has(user.id)}
                    disabled={!user.enabled && !original.member_ids.includes(user.id)}
                    onChange={(event) => {
                      const next = new Set(members);
                      if (event.target.checked) next.add(user.id);
                      else next.delete(user.id);
                      edit({ ...policy, member_ids: [...next] });
                    }}
                  />
                  <span>
                    {user.username}
                    {me?.id === user.id && '（你）'}
                  </span>
                  <small>{!user.enabled ? '已停用' : user.is_admin ? '管理员' : '用户'}</small>
                </label>
              ))}
              {!users.length && <p className="muted">没有匹配的账号。</p>}
            </div>
            {dirty && (!selected || (visible(original) && !visible(policy))) && (
              <p className="permissions-warning">
                {selected ? '保存后你将无法查询该库。' : '保存后无人可查询该库。'}
                仍可在这里编辑权限。
              </p>
            )}
          </>
        )}
      </fieldset>
      {error && <p role="alert">{error}</p>}
      <div className="permissions-footer">
        {saved && <span role="status">权限已保存</span>}
        {error
          ? reload
          : dirty && (
              <Button variant="ghost" disabled={saving} onClick={() => edit()}>
                撤销修改
              </Button>
            )}
        <Button disabled={!dirty || saving} onClick={() => void save()}>
          {saving ? '正在保存…' : '保存权限'}
        </Button>
      </div>
    </div>
  );
}
