import { expect, test, type Page } from '@playwright/test';
import { resumableDemo } from '../src/lib/demo';

async function sharedPage(page: Page) {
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
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/session')
      return route.fulfill({
        json: {
          user: { id: 'synthetic-admin', username: 'admin', is_admin: true },
          library_imports: true,
          libraries: [
            { id: 'first', name: '合成一库' },
            { id: 'second', name: '合成二库' },
          ],
        },
      });
    if (path === '/api/capabilities')
      return route.fulfill({
        json: {
          generation_enabled: true,
          agent_enabled: true,
          agent_profile: 'synthetic',
          agent_persistence: true,
          agent_models: [{ id: 'fake', name: '合成模型' }],
          default_agent_model: 'fake',
        },
      });
    if (path === '/api/investigations') return route.fulfill({ json: { runs: [] } });
    if (path === '/api/admin/imports')
      return route.fulfill({ json: { libraries: [{ id: 'first', name: '合成一库' }] } });
    if (path === '/api/admin/imports/first')
      return route.fulfill({
        json: {
          current: { version: null, previous_version: null, generation: 0 },
          documents: [],
          drafts: [],
          directory_ingestion: true,
        },
      });
    if (path === '/api/admin/directory-ingestion/first')
      return route.fulfill({ json: { sources: [], batches: [] } });
    return route.abort();
  });
  await page.goto('/workbench/');
  await expect(page.getByRole('heading', { name: '快速问答', exact: true })).toBeVisible();
}

test('appearance follows shared views without losing the draft or color mode', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await sharedPage(page);
  const shanlan = page.getByRole('button', { name: '切换到山岚主题' });
  const glacier = page.getByRole('button', { name: '切换到冰川主题' });
  const draft = page.getByRole('textbox', { name: '问答问题' });
  await draft.fill('未提交的问题');
  await shanlan.click();
  await expect(draft).toHaveValue('未提交的问题');
  await expect(page.locator('.glacier-wallpaper')).toBeHidden();
  const scene = await page
    .locator('.quick-heading')
    .evaluate((heading) => getComputedStyle(heading, '::before').backgroundImage);
  expect(scene).toContain('autumn-pagoda');
  for (const name of ['跨库搜索', '快速问答', '文档调查', '资料管理']) {
    await page.getByRole('button', { name, exact: true }).click();
    await expect(glacier).toBeInViewport();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );
  }
  await page.getByRole('button', { name: '切换深色' }).click();
  await glacier.click();
  await page.getByRole('button', { name: '快速问答', exact: true }).click();
  await expect(page.locator('.glacier-wallpaper')).toBeVisible();
  await expect(draft).toHaveValue('未提交的问题');
  await shanlan.click();
  await page.reload();
  await expect(glacier).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await glacier.click();
  await page.reload();
  await expect(shanlan).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
});

test('quick answers clear while waiting and restore the same request after failure', async ({
  page,
}) => {
  await sharedPage(page);
  const requests: Record<string, unknown>[] = [];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/quick-answers', async (route) => {
    requests.push(route.request().postDataJSON());
    if (requests.length === 1) {
      await gate;
      return route.fulfill({ status: 503, json: { code: 'generation_timeout' } });
    }
    return route.fulfill({
      json: {
        turn_id: 'a6e50517-93a6-4305-a495-b4c926650cb2',
        library_release: 'v1',
        status: 'answered',
        message: '已回答',
        blocks: [{ text: '合成答案', citations: [] }],
        total_seconds: 0.1,
      },
    });
  });
  const input = page.getByRole('textbox', { name: '问答问题' });
  await input.fill('等待中的合成问题');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(input).toHaveValue('');
  await expect(page.getByRole('heading', { name: '等待中的合成问题' })).toBeVisible();
  release();
  await expect(input).toHaveValue('等待中的合成问题');
  await expect(page.getByRole('alert')).toContainText('生成答案超时');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(page.getByText('合成答案', { exact: true })).toBeVisible();
  await expect(input).toHaveValue('');
  expect(requests[0]).toEqual(requests[1]);
});

test('investigation defaults to all libraries and can select a single library', async ({
  page,
}) => {
  await sharedPage(page);
  const requests: Record<string, unknown>[] = [];
  await page.route('**/api/investigations', async (route) => {
    if (route.request().method() === 'GET') return route.fulfill({ json: { runs: [] } });
    requests.push(route.request().postDataJSON());
    return route.fulfill({ status: 201, json: resumableDemo('synthetic-run', '合成调查').durable });
  });
  await page.route('**/api/investigations/synthetic-run', (route) =>
    route.fulfill({ json: resumableDemo('synthetic-run', '合成调查').durable }),
  );
  await page.getByRole('button', { name: '文档调查', exact: true }).click();
  const selector = page.getByRole('combobox', { name: '知识库' });
  await expect(selector).toContainText('所有知识库');
  await expect(page.getByText('限定来源', { exact: true })).toHaveCount(0);
  await page.getByRole('textbox', { name: '调查问题' }).fill('合成调查');
  await page.getByRole('button', { name: '开始调查', exact: true }).click();
  await expect.poll(() => requests.length).toBe(1);
  expect(requests[0]).not.toHaveProperty('library_id');
  await selector.click();
  await page.getByRole('option', { name: '合成二库' }).click();
  await expect(selector).toContainText('合成二库');
  await page.getByRole('textbox', { name: '调查问题' }).fill('单库调查');
  await page.getByRole('button', { name: '开始调查', exact: true }).click();
  await expect.poll(() => requests.length).toBe(2);
  expect(requests[1].library_id).toBe('second');
});

test('single PDF, image and Office files use the parsing batch', async ({ page }) => {
  await sharedPage(page);
  const uploads: { path: string; method: string; body: Buffer | null }[] = [];
  let batch: Record<string, unknown> | undefined;
  await page.route('**/api/admin/directory-ingestion/first/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.includes('/sources/')) return route.fulfill({ json: {} });
    if (route.request().method() === 'POST' && path.includes('/batches/')) {
      const data = route.request().postDataJSON();
      batch = {
        id: path.split('/').at(-1),
        source_id: data.source_id,
        source_name: '本地文件',
        base_generation: 0,
        files: data.files.map((file: { path: string; size: number }, ordinal: number) => ({
          ...file,
          ordinal,
          status: 'queued',
          attempts: 0,
          error: null,
          has_original: true,
          changes: 'added',
          document_id: 'synthetic-' + ordinal,
        })),
      };
      return route.fulfill({ json: {} });
    }
    if (route.request().method() === 'PUT') {
      uploads.push({ path, method: 'PUT', body: route.request().postDataBuffer() });
      return route.fulfill({ json: {} });
    }
    return route.fulfill({ json: batch });
  });
  await page.getByRole('button', { name: '资料管理', exact: true }).click();
  await page.getByRole('button', { name: '上传资料', exact: true }).click();
  await page.getByRole('button', { name: '单个文件', exact: true }).click();
  const input = page.getByLabel('选择文件', { exact: true });
  await expect(input).not.toHaveAttribute('webkitdirectory', '');
  await expect(input).toHaveAttribute('accept', /\.pdf.*\.docx.*\.xlsx.*\.png/);
  await input.setInputFiles([
    { name: '合成.pdf', mimeType: 'application/pdf', buffer: Buffer.from('synthetic-pdf') },
    {
      name: '合成.docx',
      mimeType: 'application/octet-stream',
      buffer: Buffer.from('synthetic-docx'),
    },
    {
      name: '合成.xlsx',
      mimeType: 'application/octet-stream',
      buffer: Buffer.from('synthetic-xlsx'),
    },
    { name: '合成.png', mimeType: 'image/png', buffer: Buffer.from('synthetic-image') },
  ]);
  await page.getByRole('button', { name: '上传并解析', exact: true }).click();
  await expect.poll(() => uploads.length).toBe(4);
  expect(uploads.map((item) => item.body?.toString())).toEqual([
    'synthetic-pdf',
    'synthetic-docx',
    'synthetic-xlsx',
    'synthetic-image',
  ]);
  await expect(page.getByRole('heading', { name: '检查解析结果', exact: true })).toBeVisible();
});
