import { z } from 'zod';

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
    documents: z.number(),
    chunks: z.number(),
  }),
});
export type Draft = z.infer<typeof draftSchema>;

export const messages: Record<string, string> = {
  authentication_required: '登录已过期，请重新登录。',
  access_denied: '只有管理员可以管理知识库资料。',
  unsupported_file: '请选择文件名有效的 .md 或 .txt 文件。',
  duplicate_filename: '同一批次中有重复的文件名。',
  invalid_directory_path: '目录路径无效。',
  duplicate_directory_path: '此批次中有规范化后相同的路径。',
  invalid_directory_batch: '单批可上传 1–50 个 MD/TXT 文件。',
  directory_too_large: '同一批目录文件合计不能超过 2 MiB。',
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
  nothing_changed: '选中的资料与当前版本相同。',
  import_busy: '这个库正在准备另一批资料，请稍后重试。',
  stale_library_release: '知识库已切换版本，请刷新后再操作。',
  idempotency_conflict: '请求与原操作不同，请刷新版本后重试。',
  document_not_found: '当前版本没有所选资料，请刷新版本。',
  embedding_failed: '嵌入服务未返回完整结果。请检查服务后重试。',
  import_failed: '索引准备失败。请检查嵌入服务和向量数据库后重试。',
};
