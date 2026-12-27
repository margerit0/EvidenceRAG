import { z } from 'zod';

export const sourceSchema = z.object({
  citation_id: z.number().int(),
  rank: z.number(),
  title: z.string(),
  text: z.string(),
  source_url: z.string().nullable(),
  original_available: z.boolean().optional(),
  library_id: z.string().nullish(),
  library_release: z.string().nullish(),
});
export const decisionSchema = z.discriminatedUnion('action', [
  z.object({ action: z.literal('search_docs'), query: z.string().min(1) }),
  z.object({ action: z.literal('read_passage'), evidence_id: z.number().int().positive() }),
  z.object({ action: z.literal('answer') }),
  z.object({ action: z.literal('clarify'), question: z.string().min(1) }),
  z.object({ action: z.literal('abstain') }),
]);
export const eventSchema = z.object({
  step: z.number(),
  action: z.string(),
  outcome: z.string(),
  elapsed_seconds: z.number().nonnegative(),
  evidence_ids: z.array(z.number()).default([]),
  validation_error: z.string().nullable().optional(),
  decision: decisionSchema.nullish(),
});
const previewText = (limit: number) =>
  z.string().refine((value) => !!value.trim() && Array.from(value).length <= limit);
const previewSchema = z
  .array(
    z.object({
      label: previewText(30),
      summary: previewText(100),
      candidate_ids: z
        .array(z.number().int().positive())
        .min(1)
        .max(3)
        .refine((ids) => new Set(ids).size === ids.length),
    }),
  )
  .min(1)
  .max(3)
  .optional();
export const resultSchema = z.object({
  status: z.string(),
  message: z.string(),
  blocks: z.array(z.object({ text: z.string(), citations: z.array(z.number()) })),
  sources: z.array(sourceSchema),
  clarification: z.string(),
  clarification_preview: previewSchema,
  events: z.array(eventSchema),
  usage: z.object({
    model_calls: z.number(),
    search_calls: z.number(),
    read_calls: z.number(),
    prompt_estimated_tokens: z.number(),
  }),
  total_seconds: z.number(),
  agent_profile: z.string(),
  model: z.string().nullable().optional(),
});
export const retrySchema = z
  .object({
    number: z.number().int().positive(),
    max_retries: z.number().int().min(1).max(15),
    stage: z.enum(['waiting', 'attempt']),
    delay_seconds: z.number().min(0).max(300),
    failure_kind: z.enum(['timeout', 'connection_interrupted', 'dns_temporary', 'http']),
    http_status: z.number().int().min(100).max(599).nullish(),
  })
  .refine((retry) => retry.number <= retry.max_retries);
export type Retry = z.infer<typeof retrySchema>;
export const progressSchema = z
  .object({
    run_id: z.string(),
    seq: z.number().int().positive(),
    invocation_id: z.string(),
    step: z.number().int(),
    action: z.string(),
    phase: z.enum(['started', 'retrying', 'completed']),
    elapsed_seconds: z.number().nonnegative(),
    outcome: z.string().nullable(),
    evidence_ids: z.array(z.number()),
    decision: decisionSchema.nullish(),
    retry: retrySchema.nullish(),
  })
  .refine((event) => event.phase !== 'retrying' || !!event.retry);
const namedOptionSchema = z.object({ id: z.string().min(1), name: z.string().min(1) });
export const capabilitiesSchema = z.object({
  generation_enabled: z.boolean().default(false),
  agent_enabled: z.boolean(),
  agent_profile: z.string().nullable(),
  agent_streaming: z.boolean().default(false),
  agent_persistence: z.boolean().default(false),
  agent_models: z
    .array(
      namedOptionSchema.extend({
        generation_providers: z
          .array(namedOptionSchema.extend({ model_name: z.string().min(1) }))
          .default([]),
      }),
    )
    .default([]),
  agent_retrieval_providers: z.array(namedOptionSchema).default([]),
  default_agent_model: z.string().nullable().default(null),
});
export type Result = z.infer<typeof resultSchema>;
export type Source = z.infer<typeof sourceSchema>;
export type Progress = z.infer<typeof progressSchema>;
export type Capabilities = z.infer<typeof capabilitiesSchema>;
export type Decision = z.infer<typeof decisionSchema>;
export const durableRunSchema = z.object({
  schema_version: z.literal(1),
  run_id: z.string(),
  query: z.string(),
  model: z.string(),
  generation_model_name: z.string().nullish(),
  status: z.string(),
  reason: z.string(),
  version: z.number().int(),
  created_at: z.number(),
  active_seconds: z.number().nonnegative(),
  wait_id: z.string().nullable(),
  clarification: z.string(),
  cursor: z.number().int().nonnegative(),
  boundary: z.string(),
  response: resultSchema,
  progress: z.array(progressSchema),
  supplements: z.array(
    z.object({
      wait_id: z.string(),
      question: z.string(),
      text: z.string(),
      clarification_preview: previewSchema,
    }),
  ),
});
export type DurableRun = z.infer<typeof durableRunSchema>;
export function persistentRun(value: DurableRun): Run {
  return {
    id: value.run_id,
    query: value.query,
    demo: false,
    model: value.model,
    modelName: value.generation_model_name ?? value.model,
    started: value.created_at * 1000,
    state:
      value.status === 'completed' || value.status === 'failed'
        ? value.response.status
        : value.status,
    progress: value.progress,
    result: value.response,
    transport: 'stream',
    durable: value,
    persistent: true,
  };
}
export type NodeKey = 'agent' | 'search' | 'read' | 'finish';
export type Run = {
  id: string;
  query: string;
  demo: boolean;
  model?: string;
  modelName?: string;
  started: number;
  state: string;
  progress: Progress[];
  result?: Result;
  error?: string;
  transport: 'demo' | 'stream' | 'batch';
  durable?: DurableRun;
  persistent?: boolean;
  reconnecting?: boolean;
};
export type Invocation = {
  id: string;
  action: string;
  node: NodeKey;
  step: number;
  start?: number;
  end?: number;
  outcome?: string;
  evidenceIds: number[];
  decision?: Decision;
  retry?: Retry;
  retryHistory?: Retry[];
};

export function retryReason(retry: Retry): string {
  if (retry.failure_kind === 'http') return `HTTP ${retry.http_status ?? '错误'}`;
  return {
    timeout: '调用超时',
    connection_interrupted: '连接中断',
    dns_temporary: '域名解析暂时失败',
  }[retry.failure_kind];
}

export function retryStatus(retry: Retry): string {
  return `${retryReason(retry)} · 第 ${retry.number}/${retry.max_retries} 次重试 · ${
    retry.stage === 'waiting' ? `等待 ${retry.delay_seconds} 秒后重试` : '重试请求进行中'
  }`;
}

export function nodeFor(action: string): NodeKey {
  if (action === 'search_docs') return 'search';
  if (action === 'read_passage') return 'read';
  if (['finish', 'answer', 'validate_answer', 'wait_for_input'].includes(action)) return 'finish';
  return 'agent';
}
export const actionNames: Record<string, string> = {
  decide: 'Agent 决策',
  plan: '制定调查计划',
  assess: '检查证据覆盖',
  review_answer: '复核答案',
  search_docs: '搜索文档',
  read_passage: '读取证据',
  validate_answer: '校验答案',
  answer: '准备答案',
  finish: '结束调查',
  wait_for_input: '等待补充',
};
export const statusLabels: Record<string, string> = {
  idle: '尚未开始',
  queued: '等待执行',
  waiting_input: '等待补充信息',
  pausing: '正在暂停',
  paused: '已暂停',
  resuming: '正在恢复',
  interrupted: '服务中断，可恢复',
  cancelling: '正在取消',
  unrecoverable: '无法恢复',
  running: '调查进行中',
  answered: '已生成答案',
  clarification_needed: '需要补充信息',
  insufficient_evidence: '证据不足',
  budget_exhausted: '已达预算上限',
  cancelled: '调查已停止',
  cancel_requested: '已请求停止',
  generation_failed: '模型调用失败',
  generation_timeout: '模型调用超时',
  retrieval_failed: '文档检索失败',
  invalid_action: '模型动作无效',
  invalid_answer: '答案校验失败',
  agent_unavailable: '调查服务未启用',
  service_busy: '服务繁忙',
  connection_lost: '连接已中断',
  stream_overflow: '事件流已中断',
  agent_failed: '调查执行失败',
  invalid_model: '所选模型不可用，请重新检查服务',
};
export function toneFor(status: string): 'neutral' | 'brand' | 'success' | 'warning' | 'danger' {
  if (status === 'answered' || status === 'ok' || status === 'completed') return 'success';
  if (['running', 'queued', 'resuming'].includes(status)) return 'brand';
  if (
    [
      'clarification_needed',
      'waiting_input',
      'pausing',
      'paused',
      'interrupted',
      'cancelling',
      'insufficient_evidence',
      'budget_exhausted',
      'cancel_requested',
      'cancelled',
      'service_busy',
      'agent_unavailable',
    ].includes(status)
  )
    return 'warning';
  if (status === 'idle') return 'neutral';
  return 'danger';
}
export function outcomeTone(outcome?: string): 'neutral' | 'success' | 'warning' | 'danger' {
  if (!outcome) return 'neutral';
  if (outcome === 'output_retry') return 'warning';
  if (/failed|timeout|invalid|rejected/.test(outcome)) return 'danger';
  if (/clarification|insufficient|exhausted|cancel|limit|revise/.test(outcome)) return 'warning';
  if (['ok', 'answered', 'accepted', 'drafted', 'checked', 'created'].includes(outcome))
    return 'success';
  return 'neutral';
}
export function invocations(events: Progress[]): Invocation[] {
  const items = new Map<string, Invocation>();
  for (const e of events) {
    const item = items.get(e.invocation_id) ?? {
      id: e.invocation_id,
      action: e.action,
      node: nodeFor(e.action),
      step: e.step,
      evidenceIds: [],
    };
    if (e.phase === 'started') item.start = e.elapsed_seconds;
    else if (e.phase === 'retrying' && e.retry) {
      item.retry = e.retry;
      (item.retryHistory ??= []).push(e.retry);
    } else if (e.phase === 'completed') {
      item.end = e.elapsed_seconds;
      item.outcome = e.outcome ?? undefined;
      item.evidenceIds = e.evidence_ids;
      item.decision = e.decision ?? undefined;
    }
    items.set(e.invocation_id, item);
  }
  return [...items.values()];
}
// Ordinals belong to an action type, independently of model rounds and global sequence.
export function invocationOrdinal(calls: Invocation[], call: Invocation): number {
  const index = calls.findIndex((item) => item.id === call.id);
  return calls.slice(0, index + 1).filter((item) => item.action === call.action).length;
}
export function batchProgress(result: Result, id: string): Progress[] {
  // A legacy completion timestamp is not a start time or an operation duration.
  return result.events.map((e, i) => ({
    ...e,
    run_id: id,
    seq: i + 1,
    invocation_id: `record-${i}`,
    phase: 'completed',
    outcome: e.outcome,
  }));
}
export function safeSourceUrl(value: string | null): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password
      ? url.href
      : undefined;
  } catch {
    return undefined;
  }
}
