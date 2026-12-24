import { describe, expect, it } from 'vitest';
import {
  durableRunSchema,
  persistentRun,
  batchProgress,
  invocations,
  progressSchema,
  resultSchema,
  safeSourceUrl,
  retryStatus,
} from './model';
import { demoScript, scenarios, resumableDemo, advanceDemo } from './demo';

describe('execution records', () => {
  it('keeps retries within the original invocation without completing it or resetting its start', () => {
    const start = demoScript('answered', 'run').events[0];
    const waiting = progressSchema.parse({
      ...start,
      seq: 2,
      phase: 'retrying',
      elapsed_seconds: 60,
      retry: {
        number: 1,
        max_retries: 5,
        stage: 'waiting',
        delay_seconds: 5,
        failure_kind: 'timeout',
      },
    });
    const attempt = progressSchema.parse({
      ...waiting,
      seq: 3,
      elapsed_seconds: 65,
      retry: { ...waiting.retry!, stage: 'attempt', delay_seconds: 0 },
    });
    const active = invocations([start, waiting, attempt]);
    expect(active).toHaveLength(1);
    expect(active[0].start).toBe(start.elapsed_seconds);
    expect(active[0].end).toBeUndefined();
    expect(active[0].retryHistory).toHaveLength(2);
    const snapshot = resumableDemo('run', '合成问题').durable!;
    const restored = persistentRun(
      durableRunSchema.parse({
        ...snapshot,
        status: 'running',
        progress: [start, waiting, attempt],
      }),
    );
    expect(invocations(restored.progress)[0].retry).toEqual(attempt.retry);
    expect(retryStatus(waiting.retry!)).toContain('第 1/5 次重试 · 等待 5 秒后重试');
    expect(retryStatus(attempt.retry!)).toContain('重试请求进行中');
    const completed = progressSchema.parse({
      ...start,
      seq: 4,
      phase: 'completed',
      elapsed_seconds: 70,
      outcome: 'ok',
    });
    const [finished] = invocations([start, waiting, attempt, completed]);
    expect(finished.end! - finished.start!).toBe(70 - start.elapsed_seconds);
    expect(finished.retryHistory).toHaveLength(2);
  });
  it.each([
    undefined,
    { number: 6, max_retries: 5, stage: 'waiting', delay_seconds: 5, failure_kind: 'timeout' },
    { number: 1, max_retries: 5, stage: 'waiting', delay_seconds: -1, failure_kind: 'timeout' },
    {
      number: 1,
      max_retries: 5,
      stage: 'waiting',
      delay_seconds: 5,
      failure_kind: 'private payload',
    },
  ])('rejects malformed retry progress %#', (retry) => {
    expect(
      progressSchema.safeParse({
        ...demoScript('answered', 'run').events[0],
        phase: 'retrying',
        retry,
      }).success,
    ).toBe(false);
  });
  it('restores ordered previews only on the matching question, including legacy history', () => {
    const waiting = resumableDemo('run', '合成问题');
    const before = durableRunSchema.parse(waiting.durable);
    const preview = before.response.clarification_preview;
    expect(preview?.[0].candidate_ids).toEqual([1]);
    const submitted = advanceDemo(waiting, 'supplement', '所有');
    const active = durableRunSchema.parse(submitted.durable);
    expect(active.supplements[0]).toMatchObject({ text: '所有', clarification_preview: preview });
    expect(active.response.clarification_preview).toBeUndefined();
    expect(persistentRun(active).state).toBe('running');
    delete active.supplements[0].clarification_preview;
    expect(durableRunSchema.parse(active).supplements[0].text).toBe('所有');
    delete before.response.clarification_preview;
    expect(persistentRun(durableRunSchema.parse(before)).result?.clarification).toBe(
      before.clarification,
    );
  });
  it.each([
    [],
    [{ label: '方向', summary: ' ', candidate_ids: [1] }],
    [{ label: '方向', summary: '内容', candidate_ids: [true] }],
  ])('rejects invalid previews %#', (...items) => {
    const { result } = demoScript('clarification_needed', 'run');
    expect(resultSchema.safeParse({ ...result, clarification_preview: items }).success).toBe(false);
  });
  it('keeps demo evidence and supplementation across pause/resume', () => {
    const waiting = resumableDemo('run', '合成问题');
    const active = advanceDemo(waiting, 'supplement', '甲版到乙版');
    const paused = advanceDemo(active, 'pause');
    expect(paused.state).toBe('paused');
    expect(paused.progress).toEqual(waiting.progress);
    expect(paused.result?.sources[0].citation_id).toBe(1);
    const finished = advanceDemo(advanceDemo(paused, 'resume'), 'finish');
    expect(finished.state).toBe('answered');
    expect(finished.durable?.supplements[0].text).toBe('甲版到乙版');
  });
  it('keeps repeated tool invocations separate and pairs their start/end events', () => {
    const calls = invocations(demoScript('answered', 'run').events);
    const searches = calls.filter((call) => call.action === 'search_docs');
    expect(searches).toHaveLength(2);
    expect(searches[0].id).not.toBe(searches[1].id);
    expect(searches[0].evidenceIds).toEqual([1]);
    expect(searches[1].evidenceIds).toEqual([2]);
    expect(searches.every((call) => call.start !== undefined && call.end! > call.start)).toBe(true);
  });
  it('does not fabricate operation durations from legacy completion records', () => {
    const calls = invocations(batchProgress(demoScript('answered', 'run').result, 'legacy'));
    expect(calls.every((call) => call.start === undefined && call.end !== undefined)).toBe(true);
  });
  it.each(['stream', 'batch'])('preserves each decision through %s decoding', (transport) => {
    const script = demoScript('answered', 'run');
    const events =
      transport === 'stream'
        ? script.events.map((event) => progressSchema.parse(event))
        : batchProgress(resultSchema.parse(script.result), 'run');
    const decisions = invocations(events)
      .filter((call) => call.action === 'decide')
      .map((call) => call.decision);
    expect(decisions).toEqual([
      { action: 'search_docs', query: '示例集群 升级前 配置 兼容性' },
      { action: 'read_passage', evidence_id: 1 },
      { action: 'search_docs', query: '示例集群 升级演练 回退条件' },
      { action: 'read_passage', evidence_id: 2 },
      { action: 'answer' },
    ]);
  });
  it('accepts old records without inferring decision parameters from adjacent tools', () => {
    const { result } = demoScript('answered', 'run');
    for (const event of result.events) delete event.decision;
    const calls = invocations(batchProgress(resultSchema.parse(result), 'legacy'));
    expect(calls.filter((call) => call.action === 'decide').every((call) => !call.decision)).toBe(
      true,
    );
    expect(calls.some((call) => call.action === 'search_docs' && call.evidenceIds.length)).toBe(
      true,
    );
  });
  it('reveals decision content only after the matching completion event', () => {
    const { events } = demoScript('answered', 'run');
    expect(invocations(events.slice(0, 1))[0].decision).toBeUndefined();
    expect(invocations(events.slice(0, 2))[0].decision).toEqual({
      action: 'search_docs',
      query: '示例集群 升级前 配置 兼容性',
    });
    const parsed = progressSchema.parse({
      ...events[1],
      decision: { action: 'read_passage', evidence_id: 2, query: null, question: null },
    });
    expect(invocations([parsed])[0].decision).toEqual({ action: 'read_passage', evidence_id: 2 });
  });
  it.each(scenarios)(
    'keeps $id terminal status and publishes no incomplete answers',
    (scenario) => {
      const { events, result } = demoScript(scenario.id, 'run');
      expect(events.at(-1)?.outcome).toBe(scenario.id);
      expect(result.status).toBe(scenario.id);
      expect(!!result.blocks.length).toBe(scenario.id === 'answered');
      for (const block of result.blocks)
        for (const id of block.citations)
          expect(result.sources.some((source) => source.citation_id === id)).toBe(true);
    },
  );
  it('only permits safe source links', () => {
    expect(safeSourceUrl('javascript:alert(1)')).toBeUndefined();
    expect(safeSourceUrl('https://user:password@example.com/')).toBeUndefined();
    expect(safeSourceUrl(null)).toBeUndefined();
    expect(safeSourceUrl('https://example.com/docs')).toBe('https://example.com/docs');
  });
});
