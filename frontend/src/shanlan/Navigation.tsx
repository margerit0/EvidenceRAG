import { createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import * as Drawer from '@radix-ui/react-dialog';
import {
  ChevronRight,
  CircleHelp,
  CirclePause,
  Ellipsis,
  FileText,
  History,
  LibraryBig,
  MessageSquareText,
  PanelLeft,
  Search,
  Workflow,
} from 'lucide-react';
import { Dialog, DialogClose } from '../components/ui';
import { LibraryPermissions } from '../components/LibraryPermissions';
import { useMediaQuery } from '../lib/useMediaQuery';
import type { WorkbenchSession } from '../components/SessionGate';
import { listRuns } from '../lib/api';
import { statusLabels } from '../lib/model';
import { Documents } from './Documents';
import { LandscapeTools } from './Landscape';

export type Page = '' | 'cross-library' | 'investigation' | 'library';
type RecordItem = { id: string; query: string; state: string; started: number; library?: string };
export type Timeline = {
  items: RecordItem[];
  select: (item: RecordItem) => void;
  disabled?: boolean;
  error?: boolean;
};
export const Navigation = createContext<{
  scope: WorkbenchSession;
  active: Page;
  go: (page: Page, run?: RecordItem) => void;
  folded: boolean;
  fold: (value: boolean) => void;
} | null>(null);

const links = [
  ['', '快速问答', MessageSquareText],
  ['cross-library', '跨库搜索', Search],
  ['investigation', '文档调查', Workflow],
  ['library', '资料管理', LibraryBig],
] as const;

export function Logo() {
  return (
    <span className="sl-logo">
      <span aria-hidden="true" /> RAG
    </span>
  );
}

export function HistoryList({
  history,
  short = false,
  sidebar = false,
}: {
  history: Timeline;
  short?: boolean;
  sidebar?: boolean;
}) {
  const items = short ? history.items.slice(0, 5) : history.items;
  if (!items.length)
    return <p className="sl-empty">{history.error ? '暂时无法读取调查记录' : '暂无调查记录'}</p>;
  return items.map((item) => {
    const Icon = item.state === 'paused' ? CirclePause : FileText;
    const row = (
      <button
        type="button"
        key={item.id}
        className="sl-row"
        disabled={history.disabled}
        title={item.query}
        onClick={() => history.select(item)}
      >
        <Icon size={16} />
        <span>{item.query}</span>
        {!sidebar && (
          <small>
            {new Date(item.started).toLocaleDateString('zh-CN')} ·{' '}
            {statusLabels[item.state] ?? item.state}
          </small>
        )}
      </button>
    );
    return short ? (
      row
    ) : (
      <DialogClose key={item.id} asChild>
        {row}
      </DialogClose>
    );
  });
}

export function AllHistory({ history, label }: { history: Timeline; label?: string }) {
  return (
    <Dialog
      className="sl-dialog"
      title="调查历史"
      description="选择一条记录查看调查进度和证据。"
      trigger={
        <button type="button" className="sl-quiet" aria-label={label || '全部调查'}>
          <History size={16} />
          {label}
        </button>
      }
    >
      <HistoryList history={history} />
    </Dialog>
  );
}

function Recent({ history, close }: { history?: Timeline; close: () => void }) {
  const nav = useContext(Navigation);
  const [items, setItems] = useState<RecordItem[]>([]);
  const [failed, setFailed] = useState(false);
  const ids = JSON.stringify(nav?.scope.session.libraries.map((item) => item.id).sort());
  const remote = !history && !!nav?.scope.libraryId;
  useEffect(() => {
    if (!remote) return;
    const controller = new AbortController();
    const allowed = new Set<string>(JSON.parse(ids));
    setItems([]);
    setFailed(false);
    void listRuns(controller.signal)
      .then((runs) => {
        if (!controller.signal.aborted)
          setItems(
            runs
              .filter((r) => r.all_libraries || allowed.has(r.library_id ?? ''))
              .map((r) => ({
                id: r.id,
                query: r.query,
                state: r.status,
                started: r.created_at * 1000,
                library: r.all_libraries ? '__all__' : r.library_id,
              })),
          );
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [remote, ids]);
  if (!remote && !history) return null;
  const source = history ?? {
    items,
    error: failed,
    select: (item: RecordItem) => nav?.go('investigation', item),
  };
  const records: Timeline = {
    ...source,
    select: (item) => {
      close();
      source.select(item);
    },
  };
  return (
    <section className="sl-history">
      <div className="sl-between">
        最近调查
        <AllHistory history={records} />
      </div>
      <HistoryList history={records} short sidebar />
    </section>
  );
}

export function Chrome({
  page,
  action,
  history,
  mode,
  flow = false,
}: {
  page: Page;
  action?: ReactNode;
  history?: Timeline;
  mode?: ReactNode;
  flow?: boolean;
}) {
  const nav = useContext(Navigation);
  const [collapsed, setCollapsed] = useState(false);
  const [open, setOpen] = useState(false);
  const mobile = useMediaQuery('(max-width: 900px)');
  const folded = nav?.folded ?? collapsed;
  const fold = nav?.fold ?? setCollapsed;
  if (nav && nav.active !== page) return null;
  const scope = nav?.scope;
  const user = scope?.session.user;
  const available = links.filter(([id]) =>
    id === 'library'
      ? scope?.session.library_imports
      : scope
        ? !!scope.libraryId
        : id === 'investigation',
  );
  const menu = (
    <nav aria-label="工作台导航" className="sl-nav">
      {available.map(([id, title, Icon]) => (
        <button
          className="sl-row"
          type="button"
          key={id}
          aria-current={page === id ? 'page' : undefined}
          onClick={() => {
            setOpen(false);
            if (id !== page) nav?.go(id);
          }}
        >
          <Icon size={19} />
          {title}
        </button>
      ))}
      {scope?.libraryId && <Documents scope={scope} />}
      {scope && user?.is_admin && !scope.session.library_imports && (
        <LibraryPermissions library={scope.libraryId} username={user.username} />
      )}
    </nav>
  );
  const account =
    scope && user ? (
      <Dialog
        title={user.username}
        description={user.is_admin ? '知识库管理员' : '团队成员'}
        trigger={
          <button className="sl-profile" type="button" aria-label="账户菜单">
            <span className="sl-avatar">{Array.from(user.username)[0]}</span>
            <span>
              <b>{user.username}</b>
              <small>{user.is_admin ? '知识库管理员' : '团队成员'}</small>
            </span>
            <Ellipsis size={17} />
          </button>
        }
      >
        <button type="button" className="sl-outline" onClick={scope.onSignOut}>
          退出登录
        </button>
      </Dialog>
    ) : null;
  const sidebar = (
    <>
      <div className="sl-brandbar">
        <Logo />
        <button
          type="button"
          className="sl-icon"
          aria-label="收起侧栏"
          onClick={() => (mobile ? setOpen(false) : fold(true))}
        >
          <PanelLeft size={17} />
        </button>
      </div>
      {menu}
      <Recent history={history} close={() => setOpen(false)} />
      <div className="sl-profile-area">
        {mode || (
          <div className="sl-status">
            <i />
            连接服务
          </div>
        )}
        {account}
      </div>
    </>
  );
  const reveal = (
    <button type="button" className="sl-icon" aria-label="展开侧栏">
      <PanelLeft size={18} />
    </button>
  );
  return (
    <>
      {!mobile && !flow && !folded && <aside className="sl-sidebar">{sidebar}</aside>}
      <header className="sl-top">
        <div className="sl-crumb">
          {mobile ? (
            <Drawer.Root open={open} onOpenChange={setOpen}>
              <Drawer.Trigger asChild>{reveal}</Drawer.Trigger>
              <Drawer.Portal>
                <Drawer.Overlay className="dialog-overlay" />
                <Drawer.Content className="sl-sidebar sl-drawer" aria-describedby={undefined}>
                  <Drawer.Title className="sr-only">工作台菜单</Drawer.Title>
                  {sidebar}
                </Drawer.Content>
              </Drawer.Portal>
            </Drawer.Root>
          ) : flow ? (
            <>
              <Logo />
              {menu}
            </>
          ) : folded ? (
            <button
              type="button"
              className="sl-icon"
              aria-label="展开侧栏"
              onClick={() => fold(false)}
            >
              <PanelLeft size={18} />
            </button>
          ) : null}
          {(!flow || mobile) && (
            <>
              <span>工作台</span>
              <ChevronRight size={14} />
              <b>{links.find(([id]) => id === page)?.[1]}</b>
            </>
          )}
        </div>
        <div className="sl-tools">
          <LandscapeTools />
          {flow && history && <AllHistory history={history} />}
          <Dialog
            title="工作台指南"
            description="RAG · 文档与证据"
            trigger={
              <button className="sl-icon sl-help" type="button" aria-label="工作台指南">
                <CircleHelp size={17} />
              </button>
            }
          >
            {scope && <p>快速问答使用所选知识库。跨库搜索可以先阅读命中，再生成综合回答。</p>}
            <p>文档调查会记录每次搜索与读取。选择时间线上的步骤查看详情，点击引用核对原文。</p>
            {!scope && <p>模拟演示按合成脚本播放。连接服务后，点击开始调查会发起真实请求。</p>}
          </Dialog>
          {flow && !mobile && account}
          {action}
        </div>
      </header>
    </>
  );
}
