import { expect, test, type Page } from '@playwright/test';
import { resumableDemo } from '../src/lib/demo';

async function sharedPage(page: Page, admin = true) {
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
          user: { id: 'synthetic-admin', username: admin ? 'admin' : 'member', is_admin: admin },
          library_imports: admin,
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

test('managed library permissions handle remote libraries and stale saves on a narrow screen', async ({
  page,
}, testInfo) => {
  await sharedPage(page);
  const access = {
    users: [
      { id: 'a', username: 'admin', enabled: true, is_admin: true },
      { id: 'b', username: 'reader', enabled: true, is_admin: false },
      { id: 'c', username: 'former', enabled: false, is_admin: false },
    ],
    libraries: [
      { id: 'first', name: '合成一库', all_users: false, restricted_only: false },
      { id: 'second', name: '合成二库', all_users: false, restricted_only: true },
    ],
    memberships: [{ library_id: 'first', user_id: 'a' }],
  };
  await page.route('**/api/admin/access', (route) => route.fulfill({ json: access }));
  await page.route('**/api/admin/libraries/first/access', (route) => {
    expect(route.request().postDataJSON()).toEqual({
      all_users: true,
      member_ids: ['a'],
      expected: { all_users: false, member_ids: ['a'] },
    });
    access.memberships.push({ library_id: 'first', user_id: 'b' });
    return route.fulfill({ status: 409, json: { code: 'stale_library_access' } });
  });
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  await button('资料管理').click();
  await button('权限管理').click();
  const dialog = page.getByRole('dialog', { name: '知识库权限' });
  const picker = dialog.getByRole('combobox');
  const all = dialog.getByRole('radio', { name: '所有用户' });
  await expect(picker).toHaveValue('first');
  await expect(dialog.getByRole('checkbox', { name: /former/ })).toBeDisabled();
  await page.screenshot({ path: testInfo.outputPath('permissions.png') });
  await all.check();
  await expect(picker).toBeDisabled();
  await button('保存权限').click();
  await expect(dialog.getByRole('alert')).toContainText('重新加载');
  await button('重新加载').click();
  await expect(dialog.getByRole('checkbox', { name: /reader/ })).toBeChecked();
  await button('关闭').click();
  await button('切换到山岚主题').click();
  await page.setViewportSize({ width: 390, height: 844 });
  await button('权限管理').click();
  await picker.selectOption('second');
  await expect(all).toBeDisabled();
  await expect(dialog).toContainText('GitHub 或飞书');
  await expect(button('保存权限')).toBeInViewport();
  expect(await dialog.evaluate((node) => node.scrollWidth <= node.clientWidth)).toBe(true);
  await page.screenshot({ path: testInfo.outputPath('permissions-mobile.png') });
});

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
    .locator('.sl-scene')
    .evaluate((scene) => getComputedStyle(scene).backgroundImage);
  expect(scene).toContain('autumn-pagoda');
  for (const name of ['跨库搜索', '快速问答', '文档调查', '资料管理']) {
    await page.getByRole('button', { name: '展开侧栏' }).click();
    await page
      .getByRole('navigation', { name: '工作台导航' })
      .getByRole('button', { name, exact: true })
      .click();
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
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await expect(page.getByRole('heading', { name: '等待中的合成问题' })).toBeVisible();
  release();
  await expect(input).toHaveValue('等待中的合成问题');
  await expect(page.getByRole('alert')).toContainText('生成答案超时');
  await page.getByRole('button', { name: '发送问题', exact: true }).click();
  await expect(page.getByText('合成答案', { exact: true })).toBeVisible();
  await expect(input).toHaveValue('');
  await page.getByRole('button', { name: '切换到冰川主题' }).click();
  await expect(page.getByText('合成答案', { exact: true })).toBeVisible();
  expect(requests).toHaveLength(2);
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
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await expect(page.getByText('合成.pdf、合成.docx 等', { exact: true })).toBeVisible();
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

test('Shanlan home uses the landscape, sidebar and editable suggestions', async ({ page }) => {
  await sharedPage(page);
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  const input = page.getByRole('textbox', { name: '问答问题' });
  let sends = 0;
  page.on('request', (req) => {
    if (req.url().endsWith('/api/quick-answers')) sends++;
  });
  await button('切换到山岚主题').click();
  await expect(page.getByRole('heading', { name: '你好，admin' })).toBeVisible();
  await expect(page.locator('.topbar')).toHaveCount(0);
  const sidebar = page.locator('.sl-sidebar');
  await expect(sidebar).toBeVisible();
  await expect(page.locator('.sl-idea img')).toHaveCount(3);
  const geometry = await page.evaluate(() => {
    const box = (selector: string) => document.querySelector(selector)!.getBoundingClientRect();
    return {
      side: box('.sl-sidebar').width,
      art: box('.sl-scene').width,
      overlap: box('.sl-scene').bottom - box('.sl-box').top,
      width: box('.sl-box').width,
    };
  });
  expect(geometry.side).toBe(244);
  expect(geometry.art).toBeGreaterThan(700);
  expect(geometry.overlap).toBeGreaterThan(0);
  expect(geometry.width).toBe(830);
  await page.locator('.sl-idea').first().click();
  await expect(input).toHaveValue('系统上线前，需要完成哪些审批流程？');
  await button('换一批').click();
  await expect(page.locator('.sl-idea').first()).toContainText('新成员');
  expect(sends).toBe(0);
  await button('收起侧栏').click();
  await expect(sidebar).toBeHidden();
  await button('展开侧栏').click();
  await button('切换山岚背景').click();
  await button('雪桥望月').hover();
  await expect(page.locator('html')).toHaveAttribute('data-landscape', 'snow');
  await page.keyboard.press('Escape');
  await expect(page.locator('html')).toHaveAttribute('data-landscape', 'pagoda');
  await button('切换山岚背景').click();
  await button('漓江帆影').click();
  await button('切换到冰川主题').click();
  await expect(input).toHaveValue('系统上线前，需要完成哪些审批流程？');
  await expect(sidebar).toHaveCount(0);
  await button('切换到山岚主题').click();
  await page.reload();
  await expect(page.locator('.sl-scene')).toHaveCSS('background-image', /li-river/);
});

test('members can search authorized documents without management access', async ({ page }) => {
  await sharedPage(page, false);
  const requests: string[] = [];
  page.on('request', (request) => requests.push(request.url()));
  await page.route('**/api/search', (route) => {
    expect(route.request().postDataJSON()).toEqual({ library_id: 'first', query: '上线' });
    return route.fulfill({
      json: {
        passages: [{ source_key: 'source', metadata: { path: '合成文档' }, text: '合成命中' }],
      },
    });
  });
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await expect(page.getByRole('button', { name: '资料管理' })).toHaveCount(0);
  await page.getByRole('button', { name: '浏览文档' }).click();
  await page.getByRole('textbox', { name: '文档关键词' }).fill('上线');
  await page.getByRole('button', { name: '检索', exact: true }).click();
  await expect(page.getByText('合成命中')).toBeVisible();
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: '展开侧栏' }).click();
  await expect(page.getByRole('button', { name: '资料管理' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('navigation')).toBeHidden();
  expect(requests.filter((url) => url.includes('/api/admin/'))).toHaveLength(0);
});

test('Shanlan recent history reopens the authorized library and retains a supplement', async ({
  page,
}) => {
  await sharedPage(page);
  const run = resumableDemo('recent-run', '已保存的调查').durable!;
  const item = {
    id: run.run_id,
    library_id: 'second',
    query: run.query,
    model: run.model,
    status: run.status,
    created_at: run.created_at,
    version: 1,
    reason: '',
  };
  await page.route('**/api/investigations', (route) =>
    route.fulfill({
      json: {
        runs: [item, { ...item, id: 'removed', library_id: 'revoked', query: '已撤权调查' }],
      },
    }),
  );
  await page.route('**/api/investigations/recent-run', (route) => route.fulfill({ json: run }));
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await page.getByRole('button', { name: run.query, exact: true }).waitFor();
  await expect(page.getByText('已撤权调查')).toHaveCount(0);
  await page.getByRole('button', { name: run.query, exact: true }).click();
  const input = page.getByRole('textbox', { name: run.clarification });
  await page.getByRole('button', { name: /版本准备/ }).click();
  await expect(input).toHaveValue('版本准备');
  await input.fill('保留补充内容');
  await page.getByRole('button', { name: '切换到冰川主题' }).click();
  await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('合成二库');
  await expect(input).toHaveValue('保留补充内容');
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await expect(input).toHaveValue('保留补充内容');
});

test('Shanlan search preserves the scope, query and results across layouts', async ({ page }) => {
  await sharedPage(page);
  await page.route('**/api/cross-library-searches', (route) =>
    route.fulfill({
      json: {
        search_id: 'bf534093-8ad0-45d6-af5f-a2cf5679cab0',
        unpublished_library_ids: [],
        hits: [
          {
            id: 1,
            library_id: 'first',
            library_name: '合成一库',
            library_release: 'v1',
            title: '合成标题',
            path: null,
            text: '检索结果正文',
            text_truncated: false,
          },
        ],
      },
    }),
  );
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  await button('切换到山岚主题').click();
  await button('跨库搜索').click();
  await button('已选 2 个库').click();
  await page.getByRole('checkbox', { name: '合成二库' }).uncheck();
  await page.keyboard.press('Escape');
  await button('备份策略').click();
  await button('搜索原文').click();
  await expect(page.getByText('检索结果正文')).toBeVisible();
  await button('切换到冰川主题').click();
  await expect(page.getByRole('searchbox')).toHaveValue('备份策略');
  await expect(page.getByRole('checkbox', { name: '合成二库' })).not.toBeChecked();
  await expect(page.getByText('检索结果正文')).toBeVisible();
});

test('Shanlan closes access to document hits when membership changes', async ({ page }) => {
  await sharedPage(page, false);
  await expect(page.getByRole('button', { name: '权限管理' })).toHaveCount(0);
  await page.route('**/api/search', (route) =>
    route.fulfill({
      json: { passages: [{ source_key: 'sample', metadata: {}, text: '第二库临时命中' }] },
    }),
  );
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  await page.getByRole('button', { name: '文档检索' }).click();
  await page.getByRole('combobox', { name: '检索知识库' }).selectOption('second');
  await page.getByRole('textbox', { name: '文档关键词' }).fill('合成查询');
  await page.getByRole('button', { name: '检索', exact: true }).click();
  await expect(page.getByText('第二库临时命中')).toBeVisible();
  await page.route('**/api/session', (route) =>
    route.fulfill({
      json: {
        user: { id: 'synthetic-admin', username: 'member', is_admin: false },
        libraries: [{ id: 'first', name: '合成一库' }],
        library_imports: false,
      },
    }),
  );
  await page.evaluate(() => window.dispatchEvent(new Event('focus')));
  await expect(page.getByText('第二库临时命中')).toHaveCount(0);
  await expect(page.getByRole('combobox', { name: '检索知识库' })).toHaveValue('first');
});

test('Shanlan catalog opens versioned content without losing the question', async ({ page }) => {
  await sharedPage(page);
  await page.route('**/api/admin/imports/first', (route) =>
    route.fulfill({
      json: {
        current: { version: 'v1', previous_version: null, generation: 1 },
        documents: [{ id: 'one', name: '合成说明.md', chunks: 1 }],
        drafts: [],
      },
    }),
  );
  await page.route('**/api/admin/imports/first/documents/content?**', (route) => {
    const params = new URL(route.request().url()).searchParams;
    expect(params.get('version')).toBe('v1');
    expect(params.get('document_id')).toBe('one');
    return route.fulfill({
      json: {
        id: 'one',
        name: '合成说明.md',
        version: 'v1',
        chunks: [{ id: 'a', ordinal: 0, text: '合成发布内容', heading: '合成说明' }],
        original_url: null,
        review_url: null,
      },
    });
  });
  await page.getByRole('button', { name: '切换到山岚主题' }).click();
  const input = page.getByRole('textbox', { name: '问答问题' });
  await input.fill('查看原文后再发送');
  await page.getByRole('button', { name: '浏览文档' }).click();
  await page.getByRole('button', { name: /合成说明/ }).click();
  await expect(page.getByText('合成发布内容')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(input).toHaveValue('查看原文后再发送');
});
