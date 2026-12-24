import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { DecisionDetails } from './DecisionDetails';
import type { Invocation } from '../lib/model';

const pending: Invocation = {
  id: 'call-1',
  action: 'decide',
  node: 'agent',
  step: 1,
  start: 0,
  evidenceIds: [],
};

describe('decision availability', () => {
  it('explains regeneration without exposing a rejected decision', () => {
    const call = { ...pending, end: 1, outcome: 'output_retry' };
    const html = renderToStaticMarkup(<DecisionDetails call={call} running />);
    expect(html).toContain('模型输出未通过格式校验');
    expect(html).toContain('已请求重新生成');
    expect(html).not.toContain('选择动作');
  });

  it('explains why a repeated question was withheld', () => {
    const call = { ...pending, end: 1, outcome: 'repeated_clarification' };
    expect(renderToStaticMarkup(<DecisionDetails call={call} running />)).toContain(
      '已跳过重复追问',
    );
  });

  it('distinguishes waiting, interrupted, failed, and legacy records', () => {
    expect(renderToStaticMarkup(<DecisionDetails call={pending} running />)).toContain(
      '正在生成决策',
    );
    expect(renderToStaticMarkup(<DecisionDetails call={pending} running={false} />)).toContain(
      '调用未完成',
    );
    expect(
      renderToStaticMarkup(
        <DecisionDetails
          call={{ ...pending, end: 1, outcome: 'invalid_action' }}
          running={false}
        />,
      ),
    ).toContain('未产生有效决策');
    expect(
      renderToStaticMarkup(
        <DecisionDetails call={{ ...pending, end: 1, outcome: 'ok' }} running={false} />,
      ),
    ).toContain('此记录未提供决策详情');
  });
});
