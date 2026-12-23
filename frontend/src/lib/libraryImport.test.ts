import { describe, expect, it } from 'vitest';
import { importFailure } from './libraryImport';

describe('import diagnostics', () => {
  it('includes document, version, missing chunk and request identifier', () => {
    const response = new Response(null, {
      status: 503,
      headers: { 'X-Request-ID': 'synthetic-request' },
    });
    const error = importFailure(response, {
      code: 'document_content_unavailable',
      filename: '制度.md',
      details: {
        library: 'synthetic',
        version: 'v1',
        document_id: 'upload:policy',
        reason: 'missing_chunks',
        chunk_ids: ['missing-0'],
      },
    });
    for (const text of [
      '制度.md',
      'v1',
      'upload:policy',
      '索引缺少',
      'missing-0',
      'synthetic-request',
      'HTTP 503',
    ])
      expect(error.message).toContain(text);
  });

  it('preserves unknown codes and non-JSON HTTP failures', () => {
    expect(
      importFailure(new Response(null, { status: 502 }), { code: 'synthetic_new_error' }).message,
    ).toContain('synthetic_new_error');
    expect(importFailure(new Response(null, { status: 504 }), null).message).toContain('HTTP 504');
    expect(
      importFailure(new Response(null, { status: 422 }), { detail: { code: 'invalid_version' } })
        .code,
    ).toBe('invalid_version');
  });
});
