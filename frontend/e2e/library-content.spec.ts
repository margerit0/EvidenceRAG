import { expect, test, type Page } from '@playwright/test';

const current = { version: 'v2', previous_version: 'v1', generation: 2 };
const files = [
  { id: 'upload:policy', name: '制度.md', action: 'updated', before_chunks: 2, after_chunks: 1 },
  { id: 'upload:restored', name: '恢复.md', action: 'added', before_chunks: 0, after_chunks: 1 },
  { id: 'upload:new', name: '新增.md', action: 'removed', before_chunks: 1, after_chunks: 0 },
  { id: 'upload:same', name: '未变化.md', action: 'unchanged', before_chunks: 1, after_chunks: 1 },
] as const;

async function workspace(page: Page, width = 1440, theme = 'light') {
  await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
  await page.addInitScript((theme) => localStorage.setItem('zhrag-theme', theme), theme);
  await page.route('**/workbench/', async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      body: (await response.text()).replace(
        '<head>',
        '<head><meta name="zhrag-mode" content="shared">',
      ),
    });
  });
  const state = {
    current: { ...current },
    previewFailures: 0,
    contentFailures: 0,
    posts: [] as Record<string, unknown>[],
    requested: [] as string[],
    gates: new Map<string, { arrived: () => void; wait: Promise<void> }>(),
  };
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === '/api/session')
      return route.fulfill({
        json: {
          user: { id: 'synthetic-admin', username: 'admin', is_admin: true },
          library_imports: true,
          libraries: [
            { id: 'synthetic', name: '合成资料库' },
            { id: 'other', name: '另一资料库' },
          ],
        },
      });
    if (url.pathname === '/api/capabilities')
      return route.fulfill({ json: { agent_enabled: false, agent_profile: null } });
    if (url.pathname === '/api/admin/imports')
      return route.fulfill({
        json: {
          libraries: [
            { id: 'synthetic', name: '合成资料库' },
            { id: 'other', name: '另一资料库' },
          ],
        },
      });
    if (url.pathname.endsWith('/rollback-preview')) {
      if (state.previewFailures-- > 0)
        return route.fulfill({ status: 409, json: { code: 'stale_library_release' } });
      return route.fulfill({ json: { current: state.current, files } });
    }
    if (url.pathname.endsWith('/rollback')) {
      state.posts.push(route.request().postDataJSON());
      state.current = { version: 'v1', previous_version: 'v2', generation: 3 };
      return route.fulfill({ json: state.current });
    }
    if (url.pathname.endsWith('/documents/content')) {
      const version = url.searchParams.get('version')!;
      const id = url.searchParams.get('document_id')!;
      const key = version + ':' + id;
      state.requested.push(key);
      const gate = state.gates.get(key);
      if (gate) {
        state.gates.delete(key);
        gate.arrived();
        await gate.wait;
      }
      if (state.contentFailures-- > 0)
        return route.fulfill({ status: 503, json: { code: 'document_content_unavailable' } });
      const texts =
        id === 'upload:policy'
          ? version === 'v2'
            ? ['新版第一段：保存 30 天。', '新版最后一段：核对完整内容。']
            : ['旧版正文：保存 7 天。']
          : id === 'upload:restored'
            ? ['回滚恢复的完整内容。']
            : id === 'upload:new'
              ? ['当前新增文件的内容。']
              : id === 'upload:same'
                ? ['两个版本均保留的内容。']
                : ['另一资料库的独立内容。'];
      return route
        .fulfill({
          json: {
            id,
            version,
            name: files.find((file) => file.id === id)?.name ?? '其他.md',
            chunks: texts.map((text, ordinal) => ({
              id: key + ':' + ordinal,
              ordinal,
              text,
              heading: '',
            })),
            original_url:
              id === 'upload:policy' ? '/api/synthetic-original?version=' + version : null,
            review_url: id === 'upload:policy' ? '/api/synthetic-review?version=' + version : null,
          },
        })
        .catch(() => {}); // A deliberately delayed request may already have been cancelled.
    }
    if (url.pathname === '/api/admin/imports/other')
      return route.fulfill({
        json: {
          current: { version: 'other-v1', previous_version: null, generation: 1 },
          documents: [{ id: 'upload:other', name: '其他.md', chunks: 1 }],
          drafts: [],
        },
      });
    if (url.pathname === '/api/admin/imports/synthetic')
      return route.fulfill({
        json: {
          current: state.current,
          documents: files
            .filter((file) => file.action !== 'added')
            .map((file) => ({ id: file.id, name: file.name, chunks: file.before_chunks })),
          drafts: [],
        },
      });
    return route.abort();
  });
  await page.goto('/workbench/');
  await page.getByRole('button', { name: '资料管理', exact: true }).click();
  await expect(page.getByRole('region', { name: '已发布资料' })).toBeVisible();
  return {
    state,
    delay(version: string, id: string) {
      let arrived!: () => void;
      let release!: () => void;
      const requested = new Promise<void>((resolve) => {
        arrived = resolve;
      });
      const wait = new Promise<void>((resolve) => {
        release = resolve;
      });
      state.gates.set(version + ':' + id, { arrived, wait });
      return { requested, release };
    },
  };
}

for (const [width, theme] of [
  [1440, 'light'],
  [1440, 'dark'],
  [390, 'light'],
] as const) {
  test(`document reading and rollback file pairs (${width}, ${theme})`, async ({ page }, info) => {
    const { state } = await workspace(page, width, theme);
    const inventory = page.getByRole('region', { name: '已发布资料' });
    await inventory.getByRole('button', { name: /制度.md/ }).click();
    const inspector = page.getByRole('region', { name: '文档检查器' });
    await expect(inspector).toContainText('新版第一段：保存 30 天。');
    await expect(inspector).toContainText('新版最后一段：核对完整内容。');
    await expect(inspector.getByRole('link', { name: '打开版本原件' })).toHaveAttribute(
      'href',
      '/api/synthetic-review?version=v2',
    );
    await page.screenshot({ path: info.outputPath('document-content.png'), fullPage: true });
    await inspector.getByRole('button', { name: '查看版本' }).click();
    await page.getByRole('button', { name: '预览回滚' }).click();
    const preview = page.getByRole('region', { name: '回滚预览', exact: true });
    await expect(preview).toContainText('当前版本 v2，将切回 v1。');
    const list = preview.getByRole('region', { name: '回滚文件' });
    const before = preview.getByRole('region', { name: '当前版本正文' });
    const after = preview.getByRole('region', { name: '回滚后正文' });
    await expect(before).toContainText('新版最后一段：核对完整内容。');
    await expect(after).toContainText('旧版正文：保存 7 天。');
    await page.screenshot({ path: info.outputPath('rollback-comparison.png'), fullPage: true });
    await list.getByRole('button', { name: /恢复.md/ }).click();
    await expect(before).toContainText('当前版本不存在此文件');
    await expect(after).toContainText('回滚恢复的完整内容。');
    expect(state.requested).not.toContain('v2:upload:restored');
    await list.getByRole('button', { name: /新增.md/ }).click();
    await expect(before).toContainText('当前新增文件的内容。');
    await expect(after).toContainText('回滚后不存在此文件');
    expect(state.requested).not.toContain('v1:upload:new');
    await list.getByRole('button', { name: /未变化.md/ }).click();
    await expect(before).toContainText('两个版本均保留的内容。');
    await expect(after).toContainText('两个版本均保留的内容。');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
    await preview.getByRole('button', { name: '取消回滚' }).click();
    expect(state.posts).toHaveLength(0);
    await page.getByRole('button', { name: '预览回滚' }).click();
    await expect(preview.getByRole('button', { name: '确认回滚' })).toBeEnabled();
    await preview.getByRole('button', { name: '确认回滚' }).click();
    await expect(page.getByText('已回滚到 v1。')).toBeVisible();
    expect(state.posts).toEqual([
      { ...current, request_id: expect.stringMatching(/^rollback-[a-f0-9]{32}$/) },
    ]);
  });
}

test('failed preview and content can be retried before confirming', async ({ page }) => {
  const { state } = await workspace(page);
  state.previewFailures = 1;
  await page.getByRole('button', { name: '预览回滚' }).click();
  const preview = page.getByRole('region', { name: '回滚预览', exact: true });
  await expect(preview.getByRole('alert')).toContainText('知识库已切换版本');
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeDisabled();
  state.contentFailures = 1;
  await preview.getByRole('button', { name: '重试读取回滚预览' }).click();
  await expect(preview.getByRole('alert')).toContainText('文件正文不完整');
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeDisabled();
  await preview.getByRole('button', { name: '重试读取正文' }).click();
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeEnabled();
  expect(state.posts).toHaveLength(0);
});

test('rollback diagnostics identify the failed file, version and request on narrow screens', async ({
  page,
}) => {
  await workspace(page, 390);
  await page.route('**/api/admin/imports/synthetic/documents/content?**', async (route) => {
    const url = new URL(route.request().url());
    if (url.searchParams.get('version') === 'v1')
      return route.fulfill({
        status: 503,
        headers: { 'X-Request-ID': 'synthetic-request-id' },
        json: {
          code: 'document_content_unavailable',
          filename: '制度.md',
          details: {
            library: 'synthetic',
            version: 'v1',
            document_id: 'upload:policy',
            reason: 'missing_chunks',
            chunk_ids: ['0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'],
          },
        },
      });
    return route.fallback();
  });
  await page.getByRole('button', { name: '预览回滚' }).click();
  const preview = page.getByRole('region', { name: '回滚预览', exact: true });
  await expect(preview.getByRole('alert')).toContainText('索引缺少清单中的段落');
  await expect(preview.getByRole('alert')).toContainText('v1');
  await expect(preview.getByRole('alert')).toContainText('synthetic-request-id');
  await expect(preview.getByRole('alert')).toContainText('HTTP 503');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeDisabled();
});

test('late document responses cannot replace a new file or library selection', async ({ page }) => {
  const { delay } = await workspace(page);
  const inventory = page.getByRole('region', { name: '已发布资料' });
  const late = delay('v2', 'upload:policy');
  await inventory.getByRole('button', { name: /制度.md/ }).click();
  await late.requested;
  await inventory.getByRole('button', { name: /新增.md/ }).click();
  const inspector = page.getByRole('region', { name: '文档检查器' });
  await expect(inspector).toContainText('当前新增文件的内容。');
  late.release();
  await expect(inspector).not.toContainText('新版第一段');
  const otherLate = delay('v2', 'upload:policy');
  await inventory.getByRole('button', { name: /制度.md/ }).click();
  await otherLate.requested;
  const libraryPicker = page.getByRole('combobox', { name: '切换知识库' });
  await libraryPicker.press('Enter');
  await expect(page.getByRole('option', { name: '合成资料库' })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(page.getByRole('option', { name: '另一资料库' })).toBeFocused();
  await page.keyboard.press('Space');
  await expect(libraryPicker).toContainText('另一资料库');
  await inventory.getByRole('button', { name: /其他.md/ }).click();
  await expect(inspector).toContainText('另一资料库的独立内容。');
  otherLate.release();
  await expect(inspector).not.toContainText('新版第一段');
});

test('switching rollback files cancels the previous content pair', async ({ page }) => {
  const { delay } = await workspace(page);
  const late = delay('v1', 'upload:policy');
  await page.getByRole('button', { name: '预览回滚' }).click();
  await late.requested;
  const preview = page.getByRole('region', { name: '回滚预览', exact: true });
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeDisabled();
  await preview.getByRole('button', { name: /新增.md/ }).click();
  await expect(preview.getByRole('region', { name: '当前版本正文' })).toContainText(
    '当前新增文件的内容。',
  );
  late.release();
  await expect(preview.getByRole('region', { name: '回滚后正文' })).toContainText(
    '回滚后不存在此文件',
  );
  await expect(preview).not.toContainText('旧版正文');
  await expect(preview.getByRole('button', { name: '确认回滚' })).toBeEnabled();
});
