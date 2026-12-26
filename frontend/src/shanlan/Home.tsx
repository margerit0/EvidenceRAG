import { Documents } from './Documents';
import type { WorkbenchSession } from '../components/SessionGate';
import { useState, type ReactNode } from 'react';
import { ArrowUp, BookOpen, ArrowUpRight, RefreshCw, Search, ShieldCheck } from 'lucide-react';
import release from '../assets/release.svg';
import database from '../assets/database.svg';
import diagnosis from '../assets/diagnosis.svg';

export function HomeIntro({ title, description }: { title: string; description: string }) {
  return (
    <>
      <div className="sl-scene" aria-hidden="true" />
      <div className="sl-intro sl-narrow">
        <h1 title={title}>{title}</h1>
        <p>{description}</p>
      </div>
    </>
  );
}

export function Note() {
  return (
    <p className="sl-note">
      <ShieldCheck size={14} />
      回答由 AI 根据知识库生成，请核对重要信息
    </p>
  );
}

const examples = [
  [
    ['系统上线前，', '需要完成哪些审批流程？'],
    ['数据库的备份策略', '和保留周期是什么？'],
    ['出现线上故障时，', '如何快速定位并回滚？'],
  ],
  [
    ['新成员入职后，', '如何申请项目权限？'],
    ['恢复历史数据时，', '需要检查哪些条件？'],
    ['排查服务超时时，', '应该先查看哪些日志？'],
  ],
  [
    ['准备灰度发布时，', '如何确定发布范围？'],
    ['文档版本有冲突时，', '以哪个版本为准？'],
    ['遇到紧急问题时，', '如何联系值班人员？'],
  ],
];
const icons = [release, database, diagnosis];
export function Suggestions({ choose }: { choose: (question: string) => void }) {
  const [batch, setBatch] = useState(0);
  return (
    <section className="sl-suggest sl-narrow">
      <div className="sl-between">
        <h2>试试这样问</h2>
        <button
          type="button"
          className="sl-quiet"
          onClick={() => setBatch((batch + 1) % examples.length)}
        >
          <RefreshCw size={16} />
          换一批
        </button>
      </div>
      <div className="sl-cards">
        {examples[batch].map(([first, last], i) => (
          <button
            type="button"
            className="sl-idea"
            key={first}
            onClick={() => choose(first + last)}
          >
            <span className="sl-between">
              <img src={icons[i]} alt="" width="44" height="44" />
              <ArrowUpRight size={18} />
            </span>
            <span>
              <span>{first}</span>
              {last}
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}

export function QuickBox({
  home,
  field,
  picker,
  scope,
  disabled,
  sendLabel,
}: {
  home: boolean;
  field: ReactNode;
  picker: ReactNode;
  scope: WorkbenchSession;
  disabled: boolean;
  sendLabel: string;
}) {
  return (
    <div className={home ? 'sl-box' : 'sl-box sl-compact'}>
      {field}
      <div className="sl-between">
        <div className="sl-scope">
          <span className="sl-pick">
            <BookOpen size={17} />
            {picker}
          </span>
          <Documents scope={scope} browse />
        </div>
        <div className="sl-tools">
          {home && <small>Shift + Enter 换行</small>}
          <button className="sl-send" type="submit" disabled={disabled} aria-label={sendLabel}>
            <ArrowUp size={22} />
          </button>
        </div>
      </div>
    </div>
  );
}

export function SearchHome({
  children,
  choose,
  compact,
}: {
  children: ReactNode;
  choose: (text: string) => void;
  compact: boolean;
}) {
  return (
    <>
      {!compact && (
        <HomeIntro title="跨库搜索" description="先查看命中的原文，再决定是否生成回答。" />
      )}
      {children}
      {!compact && (
        <section className="sl-suggest sl-narrow">
          <h2>常用搜索</h2>
          <div className="sl-shortcuts">
            {['上线审批', '备份策略', '权限申请'].map((term) => (
              <button type="button" key={term} className="sl-outline" onClick={() => choose(term)}>
                <Search size={16} />
                {term}
              </button>
            ))}
          </div>
        </section>
      )}
    </>
  );
}

export function submitOnEnter(event: React.KeyboardEvent<HTMLTextAreaElement>) {
  if (
    event.key === 'Enter' &&
    !event.shiftKey &&
    !event.nativeEvent.isComposing &&
    event.keyCode !== 229
  ) {
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }
}
