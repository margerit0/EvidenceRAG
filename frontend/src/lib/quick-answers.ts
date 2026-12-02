import { z } from 'zod';
import { ApiError } from './api';

const citationSchema = z.object({
  title: z.string(),
  text: z.string(),
  source_url: z.string().nullable(),
  original_url: z.string().nullable(),
});

const quickAnswerSchema = z.object({
  turn_id: z.uuid(),
  library_release: z.string().nullable(),
  status: z.enum(['answered', 'insufficient_evidence', 'context_limit']),
  message: z.string(),
  blocks: z.array(z.object({ text: z.string(), citations: z.array(z.int().positive()) })),
  total_seconds: z.number().nonnegative(),
});

export type QuickAnswer = z.infer<typeof quickAnswerSchema>;
export type QuickCitation = z.infer<typeof citationSchema>;
export type Feedback = 'incorrect_answer' | 'unsupported_citation';

const messages: Record<string, string> = {
  service_busy: '服务繁忙，请稍后重试。',
  library_unpublished: '这个知识库还没有发布资料。',
  turn_not_found: '无法找到上一轮问答，请开启新会话。',
  generation_timeout: '生成答案超时，请重试。',
  invalid_answer: '这次生成没有通过引用校验，请重试。',
  quick_answer_in_progress: '上一条请求仍在处理，请稍后重试。',
  quick_answer_request_conflict: '请求内容已变化，请开启新会话。',
};

const failureMessages = {
  GET: '暂时无法读取引用，请关闭后重试。',
  POST: '暂时无法回答，请重试。',
  PUT: '反馈未保存，请重试。',
};

async function quickRequest(
  path: string,
  method: 'GET' | 'POST' | 'PUT',
  signal: AbortSignal,
  body?: object,
) {
  const response = await fetch(`/api/quick-answers${path}`, {
    method,
    signal,
    cache: 'no-store',
    ...(body && {
      body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json' },
    }),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => undefined);
    const code = data?.code ?? data?.detail?.code ?? data?.status;
    throw new ApiError(
      code ?? 'quick_answer_failed',
      messages[code] ?? failureMessages[method],
      response.status,
    );
  }
  return response;
}

export async function askQuickly(
  libraryId: string,
  query: string,
  previousTurnId: string | undefined,
  requestId: string,
  signal: AbortSignal,
) {
  const response = await quickRequest('', 'POST', signal, {
    library_id: libraryId,
    query,
    previous_turn_id: previousTurnId,
    request_id: requestId,
  });
  return quickAnswerSchema.parse(await response.json());
}

export async function fetchQuickCitation(turnId: string, id: number, signal: AbortSignal) {
  const response = await quickRequest(
    `/${encodeURIComponent(turnId)}/citations/${id}`,
    'GET',
    signal,
  );
  return citationSchema.parse(await response.json());
}

export async function sendFeedback(turnId: string, reason: Feedback, signal: AbortSignal) {
  await quickRequest(`/${encodeURIComponent(turnId)}/feedback`, 'PUT', signal, { reason });
}
