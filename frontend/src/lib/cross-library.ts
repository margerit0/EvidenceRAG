import { z } from 'zod';
import { ApiError } from './api';

const hitSchema = z.object({
  id: z.int().positive(),
  library_id: z.string(),
  library_name: z.string(),
  library_release: z.string().nullable(),
  title: z.string(),
  path: z.string().nullable(),
  text: z.string(),
  text_truncated: z.boolean(),
});

const detailSchema = hitSchema.extend({
  source_url: z.string().nullable(),
  original_url: z.string().nullable(),
});

const resultsSchema = z.object({
  search_id: z.uuid(),
  hits: z.array(hitSchema),
  unpublished_library_ids: z.array(z.string()),
});

const answerSchema = z.object({
  status: z.enum(['answered', 'insufficient_evidence', 'context_limit']),
  message: z.string(),
  blocks: z.array(z.object({ text: z.string(), citations: z.array(z.int().positive()) })),
});

export type CrossLibraryResults = z.infer<typeof resultsSchema>;
export type CrossLibraryAnswer = z.infer<typeof answerSchema>;
export type CrossLibraryHit = z.infer<typeof detailSchema>;

const errors: Record<string, string> = {
  retrieval_failed: '暂时无法完成搜索，请重试。',
  generation_unavailable: '服务尚未启用综合回答。',
  generation_failed: '暂时无法生成回答，仍可查看原文命中。',
  generation_timeout: '生成回答超时，仍可查看原文命中。',
  invalid_answer: '这次回答未通过引用校验，仍可查看原文命中。',
  search_not_found: '找不到这次搜索，请重新搜索。',
  search_snapshot_unavailable: '搜索时的库版本不可用，请重新搜索。',
  service_busy: '服务繁忙，请稍后重试。',
};

function searchPath(searchId?: string) {
  return `/api/cross-library-searches${searchId ? `/${encodeURIComponent(searchId)}` : ''}`;
}

export function hitPath(searchId: string, hit: number) {
  return `${searchPath(searchId)}/hits/${hit}`;
}

async function request(path: string, method: 'GET' | 'POST', signal: AbortSignal, body?: object) {
  const response = await fetch(path, {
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
    const code = data?.code ?? data?.detail?.code;
    throw new ApiError(code, errors[code] ?? '暂时无法完成请求，请重试。', response.status);
  }
  return response.json();
}

export async function searchLibraries(query: string, libraryIds: string[], signal: AbortSignal) {
  return resultsSchema.parse(
    await request(searchPath(), 'POST', signal, { query, library_ids: libraryIds }),
  );
}

export async function synthesize(searchId: string, signal: AbortSignal) {
  return answerSchema.parse(await request(`${searchPath(searchId)}/answer`, 'POST', signal));
}

export async function readHit(searchId: string, hit: number, signal: AbortSignal) {
  return detailSchema.parse(await request(hitPath(searchId, hit), 'GET', signal));
}
