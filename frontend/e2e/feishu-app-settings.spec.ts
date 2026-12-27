import { expect, test, type Page } from '@playwright/test';

const prefix = '/api/admin/directory-ingestion/synthetic';
const appId = 'cli_synthetic';
const secret = 'synthetic-browser-secret';
const profile = { app_id: appId, updated_at: '2026-12-26T00:00:00Z' };

async function openSettings(
  page: Page,
  options: {
    reject?: boolean;
    saveWait?: Promise<void>;
    catalogWait?: Promise<void>;
    existing?: boolean;
  } = {},
) {
  let savedBody: unknown;
  let bound = false;
  let connection: Record<string, unknown> | undefined;
  const apps: (typeof profile)[] = [];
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
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    const libraries = [
      { id: 'synthetic', name: '合成资料库' },
      { id: 'other', name: '另一资料库' },
    ];
    if (pathname === '/api/session')
      return route.fulfill({
        json: {
          user: { id: 'synthetic-admin', username: 'admin', is_admin: true },
          library_imports: true,
          libraries,
        },
      });
    if (pathname === '/api/capabilities')
      return route.fulfill({ json: { agent_enabled: false, generation_enabled: false } });
    if (pathname === '/api/admin/imports') return route.fulfill({ json: { libraries } });
    if (['/api/admin/imports/synthetic', '/api/admin/imports/other'].includes(pathname))
      return route.fulfill({
        json: {
          current: { version: null, previous_version: null, generation: 0 },
          documents: [],
          drafts: [],
          directory_ingestion: true,
          isolated: !!options.existing,
        },
      });
    if ([prefix, '/api/admin/directory-ingestion/other'].includes(pathname))
      return route.fulfill({
        json: {
          sources: [],
          batches: [],
          github: [],
          feishu: options.existing
            ? [
                {
                  source_id: 'a'.repeat(32),
                  name: 'Existing Wiki',
                  app_id: appId,
                  use_saved_app: bound,
                  kind: 'wiki',
                  last_checked: null,
                  error: 'feishu_credentials',
                  error_step: 'list',
                  error_path: null,
                  isolated: true,
                  access_rechecked: false,
                  queued: false,
                  captured_revision: null,
                  published_revision: null,
                  batch: null,
                  in_progress: false,
                  pending_errors: [],
                },
              ]
            : [],
          isolated: !!options.existing,
        },
      });
    if (pathname.endsWith('/github-apps')) return route.fulfill({ json: { apps: [] } });
    if (pathname === prefix + '/feishu-apps') {
      const catalog = [...apps];
      if (options.catalogWait) await options.catalogWait;
      return route.fulfill({ json: { apps: catalog } });
    }
    if (pathname === '/api/admin/directory-ingestion/other/feishu-apps')
      return route.fulfill({ json: { apps: [] } });
    if (pathname === prefix + '/feishu-apps/' + appId) {
      savedBody = request.postDataJSON();
      if (options.saveWait) await options.saveWait;
      if (options.reject)
        return route.fulfill({
          status: 400,
          json: { code: 'feishu_credentials', message: secret },
        });
      apps.push(profile);
      return route.fulfill({ json: profile });
    }
    if (pathname === prefix + '/feishu/' + 'a'.repeat(32) + '/app') {
      bound = true;
      return route.fulfill({ status: 204 });
    }
    if (pathname.startsWith(prefix + '/feishu/')) {
      connection = request.postDataJSON();
      return route.fulfill({ status: 204 });
    }
    return route.abort();
  });
  await page.goto('/workbench/');
  await page.getByRole('button', { name: '资料管理', exact: true }).click();
  await page.getByRole('button', { name: '来源更新', exact: true }).click();
  if (!options.existing) {
    await page.getByRole('button', { name: '连接来源', exact: true }).click();
    await page.getByText('连接飞书资料', { exact: true }).click();
  }
  const settings = page.getByRole('region', { name: '飞书应用配置' });
  if (!options.existing) await settings.getByLabel('飞书 App ID', { exact: true }).fill(appId);
  await settings.getByLabel('飞书 App Secret', { exact: true }).fill(secret);
  await settings.getByRole('button', { name: '验证并保存飞书应用' }).click();
  return { settings, body: () => savedBody, connection: () => connection, bound: () => bound };
}

test('direct Feishu credentials save selects the application and clears the secret', async ({
  page,
}, info) => {
  const state = await openSettings(page);
  await expect(state.settings.getByRole('status')).toContainText('已保存飞书应用 ' + appId);
  expect(state.body()).toEqual({ app_secret: secret });
  await expect(state.settings.getByLabel('飞书 App Secret')).toHaveAttribute('type', 'password');
  await expect(state.settings.getByLabel('飞书 App Secret')).toHaveValue('');
  await expect(state.settings.locator('input[type="file"]')).toHaveCount(0);
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue(appId);
  await state.settings.screenshot({ path: info.outputPath('feishu-app-settings.png') });
  const feishu = page.getByRole('region', { name: '飞书接入' });
  await feishu.getByLabel('来源名称', { exact: true }).fill('Synthetic Wiki source');
  await feishu.getByLabel('根节点或文件夹 Token', { exact: true }).fill('wikiroot');
  await feishu.getByLabel('租户文档域名', { exact: true }).fill('fixture.feishu.cn');
  await feishu.getByLabel('我已核对目标库成员可访问此来源及其历史原件').check();
  await feishu.getByRole('button', { name: '连接只读来源' }).click();
  await expect.poll(() => state.connection()?.app_id).toBe(appId);
  expect(state.connection()).toMatchObject({
    use_saved_app: true,
    kind: 'wiki',
    root_token: 'wikiroot',
  });
  expect(state.connection()).not.toHaveProperty('app_secret');
  expect(await page.locator('body').innerText()).not.toContain(secret);
  expect(
    await page.evaluate(() =>
      JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } }),
    ),
  ).not.toContain(secret);
});

test('Feishu validation failure does not select an application or render a secret', async ({
  page,
}) => {
  const state = await openSettings(page, { reject: true });
  await expect(state.settings.getByRole('alert')).toContainText('飞书自建应用凭据缺失');
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue('');
  expect(await page.locator('body').innerText()).not.toContain(secret);
});

test('a late Feishu catalog cannot overwrite a newly saved application', async ({ page }) => {
  let release!: () => void;
  const catalogWait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const state = await openSettings(page, { catalogWait });
  await expect(state.settings.getByRole('status')).toContainText('已保存飞书应用 ' + appId);
  const response = page.waitForResponse('**/feishu-apps');
  release();
  await (await response).finished();
  await page.waitForLoadState('networkidle');
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue(appId);
  await expect(state.settings).toContainText('已配置：' + appId);
});

test('late Feishu validation cannot populate a different library', async ({ page }) => {
  let release!: () => void;
  const saveWait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const state = await openSettings(page, { saveWait });
  await expect.poll(() => state.body()).toEqual({ app_secret: secret });
  await page.getByRole('button', { name: '返回资料库', exact: true }).click();
  await page.getByRole('combobox', { name: '切换知识库' }).click();
  await page.getByRole('option', { name: '另一资料库' }).click();
  await page.getByRole('button', { name: '来源更新', exact: true }).click();
  await page.getByRole('button', { name: '连接来源', exact: true }).click();
  await page.getByText('连接飞书资料', { exact: true }).click();
  release();
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue('');
  const current = page.getByRole('region', { name: '飞书应用配置' });
  await expect(current).not.toContainText(appId);
  await expect(current.getByLabel('飞书 App Secret')).toHaveValue('');
});

test('failed secret rotation retains the previously saved selection', async ({ page }) => {
  const state = await openSettings(page);
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue(appId);
  await page.route('**/feishu-apps/' + appId, (route) =>
    route.fulfill({
      status: 400,
      json: { code: 'feishu_credentials' },
    }),
  );
  await state.settings.getByLabel('飞书 App ID').fill(appId);
  await state.settings.getByLabel('飞书 App Secret').fill('synthetic-invalid-rotation');
  await state.settings.getByRole('button', { name: '验证并保存飞书应用' }).click();
  await expect(state.settings.getByRole('alert')).toContainText('飞书自建应用凭据缺失');
  await expect(page.getByLabel('使用的飞书应用')).toHaveValue(appId);
  await expect(state.settings).toContainText('已配置：' + appId);
});

test('an isolated existing source can configure and explicitly bind its application', async ({
  page,
}) => {
  const state = await openSettings(page, { existing: true });
  await expect(state.settings.getByRole('status')).toContainText('已保存飞书应用 ' + appId);
  await expect(state.settings.getByLabel('飞书 App ID')).toHaveAttribute('readonly', '');
  await expect(state.settings.getByLabel('飞书 App Secret')).toHaveValue('');
  await state.settings.getByRole('button', { name: '将应用用于此来源' }).click();
  await expect.poll(() => state.bound()).toBe(true);
  await expect(state.settings).toContainText('当前来源已使用网页保存的应用凭证');
  await expect(
    page.getByText('知识库已隔离。资料、历史原件和保存的调查暂不可访问。', { exact: true }),
  ).toBeVisible();
  expect(state.connection()).toBeUndefined();
});

test('an existing source reports an active collection without changing its binding', async ({
  page,
}) => {
  const state = await openSettings(page, { existing: true });
  await expect(state.settings.getByRole('status')).toContainText('已保存飞书应用 ' + appId);
  await page.route('**/feishu/' + 'a'.repeat(32) + '/app', (route) =>
    route.fulfill({
      status: 409,
      json: { code: 'feishu_source_busy' },
    }),
  );
  await state.settings.getByRole('button', { name: '将应用用于此来源' }).click();
  await expect(state.settings.getByRole('alert')).toContainText('此来源正在采集');
  expect(state.bound()).toBe(false);
});
