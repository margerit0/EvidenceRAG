import type { ReactNode } from 'react';
import {
  Circle,
  CircleCheck,
  CircleDot,
  FileCode2,
  FileText,
  FileType2,
  FolderOpen,
  FolderUp,
  Image,
  Layers2,
  Sheet,
  type LucideIcon,
} from 'lucide-react';
import { Button } from './ui';

export type LibraryView =
  | 'overview'
  | 'upload'
  | 'batch'
  | 'sources'
  | 'difference'
  | 'publish'
  | 'corrections';

export function LibraryPane({
  icon: Icon,
  title,
  meta,
  inspector,
  label = title,
  children,
}: {
  icon: LucideIcon;
  title: string;
  meta?: ReactNode;
  inspector?: boolean;
  label?: string;
  children: ReactNode;
}) {
  return (
    <section className={`library-pane${inspector ? ' library-inspector' : ''}`} aria-label={label}>
      <header className="pane-heading">
        <h2>
          <Icon size={16} /> {title}
        </h2>
        {meta && <span className="muted">{meta}</span>}
      </header>
      {children}
    </section>
  );
}

export function LibraryFooter({ children }: { children: ReactNode }) {
  return <footer className="library-pane-footer">{children}</footer>;
}

export function LibraryStatus({
  children,
  tone = 'neutral',
}: {
  children: ReactNode;
  tone?: 'neutral' | 'success' | 'warning' | 'danger' | 'brand';
}) {
  return (
    <span className={`status-label tone-${tone}`}>
      <Circle size={6} fill="currentColor" aria-hidden="true" /> {children}
    </span>
  );
}

export function LibrarySteps({ current }: { current: number }) {
  return (
    <ol className="library-steps" aria-label="本地导入进度">
      {['选择资料', '检查解析', '发布预览'].map((step, index) => {
        const Icon = index < current ? CircleCheck : index === current ? CircleDot : Circle;
        return (
          <li key={step} aria-current={index === current ? 'step' : undefined}>
            <Icon size={14} aria-hidden="true" /> {step}
          </li>
        );
      })}
    </ol>
  );
}

export function DocumentIcon({ name }: { name: string }) {
  const suffix = name.split('.').at(-1)?.toLowerCase();
  const Icon =
    suffix === 'md'
      ? FileCode2
      : suffix === 'xlsx'
        ? Sheet
        : suffix === 'docx'
          ? FileType2
          : suffix === 'png' || suffix === 'jpg' || suffix === 'jpeg'
            ? Image
            : FileText;
  return (
    <span className="library-file-icon">
      <Icon size={17} aria-hidden="true" />
    </span>
  );
}

export function LibraryFacts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="library-facts">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function VersionCard({ version, pending }: { version: string | null; pending?: boolean }) {
  return (
    <div className="library-version library-dots">
      <div className="library-version-card">
        <div>
          <Layers2 size={16} aria-hidden="true" />
          <LibraryStatus tone={pending ? 'brand' : version ? 'success' : 'neutral'}>
            {pending ? '待发布' : version ? '当前生效' : '尚未发布'}
          </LibraryStatus>
        </div>
        {version && <code title={version}>{version}</code>}
      </div>
    </div>
  );
}

export function UploadPicker({
  directory,
  name,
  detail,
  disabled,
  onChoose,
}: {
  directory?: boolean;
  name?: string;
  detail: string;
  disabled: boolean;
  onChoose: () => void;
}) {
  const Icon = directory ? FolderUp : FileText;
  return (
    <div className="library-upload-picker library-dots">
      <span className="library-upload-art">
        <Icon size={40} strokeWidth={1.6} aria-hidden="true" />
      </span>
      <h3>{name || (directory ? '选择要导入的文件夹' : '选择 Markdown 或文本文件')}</h3>
      <p className="muted">{detail}</p>
      <Button variant="outline" disabled={disabled} onClick={onChoose}>
        {directory ? <FolderOpen size={15} /> : <FileText size={15} />}
        {name ? '重新选择' : '选择'}
        {directory ? '文件夹' : '文件'}
      </Button>
    </div>
  );
}
