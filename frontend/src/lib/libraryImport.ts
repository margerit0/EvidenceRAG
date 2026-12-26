import { z } from 'zod';
import { ApiError } from './api';

export const draftSchema = z.object({
  version: z.string(),
  base_version: z.string().nullable(),
  summary: z.object({
    files: z.array(
      z.object({
        name: z.string(),
        action: z.enum(['added', 'updated', 'unchanged', 'removed']),
        chunks: z.number(),
      }),
    ),
    skipped: z.array(z.string()).optional(),
    correction: z
      .object({
        action: z.enum(['parse', 'faq']),
        citation_id: z.number(),
        before: z.string(),
        after: z.string(),
      })
      .optional(),
    documents: z.number(),
    chunks: z.number(),
  }),
});
export type Draft = z.infer<typeof draftSchema>;

export const releaseSchema = z.object({
  version: z.string().nullable(),
  previous_version: z.string().nullable(),
  generation: z.number(),
});
export type LibraryRelease = z.infer<typeof releaseSchema>;

export const statusSchema = z.object({
  current: releaseSchema,
  documents: z.array(z.object({ id: z.string(), name: z.string(), chunks: z.number() })),
  drafts: z.array(draftSchema),
  directory_ingestion: z.boolean().optional(),
  isolated: z.boolean().optional(),
});

export const documentContentSchema = z.object({
  id: z.string(),
  name: z.string(),
  version: z.string(),
  chunks: z.array(
    z.object({ id: z.string(), ordinal: z.number(), text: z.string(), heading: z.string() }),
  ),
  original_url: z.string().nullable(),
  review_url: z.string().nullable(),
});
export type DocumentContent = z.infer<typeof documentContentSchema>;

export const rollbackPreviewSchema = z.object({
  current: releaseSchema,
  files: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      action: z.enum(['added', 'updated', 'unchanged', 'removed']),
      before_chunks: z.number(),
      after_chunks: z.number(),
    }),
  ),
});

export const actionLabels = {
  added: '新增',
  updated: '更新',
  unchanged: '未变化',
  removed: '移除',
};

export const messages: Record<string, string> = {
  authentication_required: '登录已过期，请重新登录。',
  access_denied: '只有管理员可以管理知识库资料。',
  invalid_library: '请填写 1–100 个字符的知识库名称。',
  library_creation_conflict: '此创建请求已用于另一知识库，请修改名称后重试。',
  library_creation_disabled: '当前服务未启用创建知识库。',
  unsupported_file: '请选择文件名有效的 .md 或 .txt 文件。',
  duplicate_filename: '同一批次中有重复的文件名。',
  invalid_directory_path: '目录路径无效。',
  duplicate_directory_path: '此批次中有规范化后相同的路径。',
  invalid_directory_batch: '单批可上传 1–50 个文件。',
  directory_too_large: '同一批目录文件合计不能超过 64 MiB。',
  binary_file_too_large: '单个 PDF、Office 文件或图片不能超过 16 MiB。',
  convert_office_file: '请先将 .doc 或 .xls 转换为 .docx 或 .xlsx。',
  invalid_document: '文件内容无效或与扩展名不符。',
  parser_failed: '解析器未能读取原件。',
  parser_dependency_missing: '后台缺少格式解析依赖。',
  docling_models_missing: '后台缺少本地 Docling 模型配置。',
  docling_conversion_failed: 'Docling 转换失败，或原件超出页数限制。',
  pdf_page_limit: 'PDF 页数超出限制。',
  pdf_page_dimensions: 'PDF 页面尺寸超出限制。',
  office_expansion_limit: 'Office 文件解包后超出限制。',
  image_pixel_limit: '图片像素数超出限制。',
  spreadsheet_cell_limit: '工作表行列范围超出限制。',
  paddle_library_disabled: '此知识库未允许向飞桨 AI Studio 发送图片。',
  paddle_credentials: '飞桨凭据缺失或不可用。',
  paddle_submission_unknown: '飞桨提交结果未知，请在账号中查看任务记录。',
  paddle_invalid_result: '飞桨返回的结果格式或地址无法使用。',
  paddle_rejected: '飞桨拒绝了图片。',
  paddle_job_failed: '飞桨任务失败。',
  paddle_daily_budget: '等待每日图片预算。',
  paddle_capacity: '等待图片处理名额。',
  paddle_quota: '等待飞桨额度恢复。',
  paddle_request_failed: '等待重试飞桨查询。',
  parsed_text_too_large: '解析文本超出大小限制。',
  upload_size_mismatch: '实际上传大小与批次登记不一致，请重新选择原来的文件夹。',
  original_unavailable: '暂时无法读取或写入原件，请重试。',
  original_checksum_mismatch: '原件校验失败。',
  directory_batch_pending: '请等待文件上传和解析完成。',
  directory_batch_failed: '请重试失败项，或明确只准备成功项。',
  invalid_text: '文件须为 UTF-8 文本，且正文不能为空。',
  empty_document: '文件中没有可建立索引的正文。',
  file_too_large: '单个文件不能超过 128 KiB。',
  import_too_large: '一批资料不能超过 512 KiB。',
  too_many_chunks: '这批资料产生的段落太多，请分批导入。',
  invalid_github_scope: '请检查安装 ID、仓库 ID、分支、目录和读者范围。',
  github_private_library_required: '请为 GitHub 来源选择仅限已授权成员访问的试点库。',
  github_access_unverified: 'GitHub 读取权限待核实，知识库已隔离。',
  github_isolated: '此知识库已隔离。',
  github_credentials: 'GitHub App 凭据缺失或不可用。',
  invalid_github_private_key: '请选择有效的 GitHub RSA 私钥，文件不能超过 16 KiB。',
  github_app_mismatch: '私钥与填写的 GitHub App ID 不匹配，请核对后重新上传。',
  github_app_not_configured: '请先为此知识库验证并保存所选 GitHub App。',
  github_credentials_key_missing: '后台解密密钥不可用，请联系管理员恢复凭据目录。',
  github_token_scope: '安装令牌未确认仅限指定仓库的读取权限。',
  github_repository_changed: '仓库名称与配置的仓库 ID 不匹配。',
  github_rate_limited: '达到 GitHub API 请求限制，等待重试。',
  github_network: 'GitHub 暂时无法连接，等待重试。',
  github_request_failed: 'GitHub 请求失败，等待重试。',
  github_invalid_response: 'GitHub 返回了无法验证的响应。',
  github_tree_incomplete: 'GitHub 未返回完整的子树清单。',
  github_tree_limit: 'GitHub 目录条目超出扫描限制。',
  github_response_limit: 'GitHub 响应超出读取限制。',
  github_directory_limit: 'GitHub 目录最多接入 50 个受支持文件，合计 64 MiB。',
  github_blob_integrity: '原件与 GitHub 树清单中的 blob 不一致。',
  invalid_feishu_scope: '请检查飞书应用 ID、根节点或文件夹 Token、租户文档域名和读者范围。',
  feishu_private_library_required: '请选择仅限已授权成员访问的试点库。',
  feishu_source_not_found: '找不到飞书来源。',
  feishu_source_busy: '此来源正在采集，请等待本轮核对完成后再配置应用。',
  feishu_access_unverified: '飞书读取权限待核实，知识库已隔离。',
  feishu_app_revoked: '飞书应用已停用或失去授权，知识库已隔离。',
  feishu_isolated: '此飞书来源已隔离。',
  library_isolated: '此知识库已隔离。',
  feishu_scope_denied: '飞书应用缺少此步骤的只读权限，知识库已隔离。',
  feishu_credentials: '飞书自建应用凭据缺失、已失效或应用 ID 不匹配。',
  invalid_feishu_credentials: '请填写有效的飞书 App ID 和 App Secret。',
  feishu_app_not_configured: '请先为此知识库验证并保存所选飞书应用。',
  feishu_credentials_key_missing: '后台解密密钥不可用，请联系管理员恢复飞书凭据目录。',
  feishu_rate_limited: '达到飞书 API 请求限制，等待重试。',
  feishu_network: '飞书暂时无法连接，等待重试。',
  feishu_request_failed: '飞书请求失败，等待补抓。',
  feishu_invalid_response: '飞书返回了无法验证的响应。',
  feishu_cursor_invalid: '分页游标失效，下一次核对将重新列清单。',
  feishu_inventory_changed: '核对期间资料发生变化，等待重列清单。',
  feishu_response_limit: '飞书响应超出读取限制。',
  feishu_directory_limit: '飞书每批最多接入 50 个受支持文件，合计 64 MiB。',
  feishu_shortcut_root: '请选择一个实际的 Wiki 子树节点作为根。',
  feishu_folder_shortcut: '云盘文件夹快捷方式',
  feishu_stale_batch: '已有较新的飞书快照，请打开最新差异。',
  github_stale_batch: '已有较新的 GitHub 快照，请打开最新差异。',
  nothing_changed: '选中的资料与当前版本相同。',
  import_busy: '这个库正在准备另一批资料，请稍后重试。',
  stale_library_release: '知识库已切换版本，请刷新后再操作。',
  idempotency_conflict: '请求与原操作不同，请刷新版本后重试。',
  document_not_found: '当前版本没有所选资料，请刷新版本。',
  library_version_not_found: '所选知识库版本不可用，请刷新版本。',
  document_content_unavailable: '文件正文不完整或暂时不可用，请重试或联系管理员检查索引。',
  document_index_unavailable: '无法读取此版本的索引，请联系管理员检查向量数据库和版本文件。',
  database_unavailable: '后台数据库暂时不可用，请重试或联系管理员检查数据库连接。',
  library_not_found: '此知识库未配置在服务中，请刷新知识库列表。',
  original_not_found: '此版本没有可读取的原件。',
  rollback_unavailable: '当前没有可回滚的上一版本，请刷新版本。',
  embedding_failed: '嵌入服务未返回完整结果。请检查服务后重试。',
  import_failed: '索引准备失败。请检查嵌入服务和向量数据库后重试。',
  feedback_not_found: '这条反馈在当前知识库中不可用。',
  stale_feedback: '反馈已变更或已处理，请刷新纠错列表。',
  invalid_correction: '请检查填写的纠错内容和证据。',
  correction_block_unavailable: '当前版本没有此引用对应的可编辑解析片段。可更新源文件。',
  correction_citation_changed: '该引用在当前版本已经变化，请核对源文件和当前版本。',
  correction_release_required: '请先发布源文件修订，再记录处理结果。',
};

const failureSchema = z.object({
  code: z.string().optional(),
  filename: z.string().nullish(),
  request_id: z.string().nullish(),
  detail: z.unknown().optional(),
  details: z
    .object({
      library: z.string().optional(),
      version: z.string().optional(),
      document_id: z.string().optional(),
      reason: z.string().optional(),
      chunk_ids: z.array(z.string()).optional(),
      exception_type: z.string().optional(),
    })
    .nullish(),
});

const readReasons: Record<string, string> = {
  invalid_chunk_manifest: '版本的段落清单为空或含重复标识',
  missing_chunks: '索引缺少清单中的段落',
  unexpected_chunks: '索引返回重复或不属于清单的段落',
  source_mismatch: '段落所属文件与清单不一致',
  digest_mismatch: '段落内容摘要与版本清单不一致',
  ordinal_mismatch: '段落序号不连续或重复',
  index_read_failed: '连接索引或读取版本文件失败',
};

export function importFailure(response: Response, data: unknown): ApiError {
  const parsed = failureSchema.safeParse(data);
  const value = parsed.success ? parsed.data : undefined;
  const detail = z.object({ code: z.string() }).safeParse(value?.detail);
  const code =
    value?.code ??
    (detail.success ? detail.data.code : data ? 'invalid_request' : 'import_unavailable');
  const context = value?.details;
  const requestId = response.headers.get('X-Request-ID') ?? value?.request_id;
  const diagnostics = [
    `错误码：${code}`,
    `HTTP ${response.status}`,
    context?.library && `知识库：${context.library}`,
    context?.version && `版本：${context.version}`,
    context?.document_id && `文件：${context.document_id}`,
    context?.reason && (readReasons[context.reason] ?? context.reason),
    context?.chunk_ids?.length && `段落：${context.chunk_ids.join('、')}`,
    context?.exception_type && `异常类型：${context.exception_type}`,
    requestId && `请求编号：${requestId}`,
  ].filter(Boolean);
  return new ApiError(
    code,
    (value?.filename ? value.filename + ' · ' : '') +
      (messages[code] ?? '请求失败，请重试或联系管理员。') +
      '（' +
      diagnostics.join(' · ') +
      '）',
    response.status,
  );
}

export async function importRequest<T>(
  schema: z.ZodType<T>,
  suffix = '',
  options: { method?: 'POST'; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const response = await fetch('/api/admin/imports' + suffix, {
    method: options.method,
    signal: options.signal,
    cache: 'no-store',
    ...(options.body
      ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.body) }
      : {}),
  }).catch((error: unknown) => {
    if (options.signal?.aborted) throw error;
    throw new ApiError(
      'network_error',
      '无法连接资料服务，请检查网络或服务状态。' + `（请求：/api/admin/imports${suffix}）`,
    );
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw importFailure(response, data);
  const parsed = schema.safeParse(data);
  if (!parsed.success)
    throw new ApiError(
      'invalid_import_response',
      '服务返回的资料格式不符合约定，请检查前后端版本。' +
        `（HTTP ${response.status} · 字段：${parsed.error.issues.map((issue) => issue.path.join('.')).join('、')}` +
        (response.headers.get('X-Request-ID')
          ? ` · 请求编号：${response.headers.get('X-Request-ID')}`
          : '') +
        '）',
      response.status,
    );
  return parsed.data;
}
