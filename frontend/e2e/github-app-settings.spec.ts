import { expect, test, type Page } from '@playwright/test';

const prefix = '/api/admin/directory-ingestion/synthetic';
const privateKey =
  '-----BEGIN PRIVATE KEY-----\nsynthetic-browser-key\n-----END PRIVATE KEY-----\n';
const profile = {
  app_id: 37,
  name: 'Synthetic App',
  fingerprint: 'SHA256:synthetic-public-fingerprint',
  updated_at: '2026-12-25T00:00:00Z',
};

async function openSettings(
  page: Page,
  reject = false,
  wait?: Promise<void>,
  catalogWait?: Promise<void>,
) {
  let upload: unknown;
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
    if (pathname === '/api/session')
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
    if (pathname === '/api/capabilities')
      return route.fulfill({ json: { agent_enabled: false, generation_enabled: false } });
    if (pathname === '/api/admin/imports')
      return route.fulfill({
        json: {
          libraries: [
            { id: 'synthetic', name: '合成资料库' },
            { id: 'other', name: '另一资料库' },
          ],
        },
      });
    if (['/api/admin/imports/synthetic', '/api/admin/imports/other'].includes(pathname))
      return route.fulfill({
        json: {
          current: { version: null, previous_version: null, generation: 0 },
          documents: [],
          drafts: [],
          directory_ingestion: true,
        },
      });
    if ([prefix, '/api/admin/directory-ingestion/other'].includes(pathname))
      return route.fulfill({
        json: { sources: [], batches: [], github: [], feishu: [], isolated: false },
      });
    if (pathname === prefix + '/github-apps') {
      const catalog = [...apps];
      if (catalogWait) await catalogWait;
      return route.fulfill({ json: { apps: catalog } });
    }
    if (pathname === '/api/admin/directory-ingestion/other/github-apps')
      return route.fulfill({ json: { apps: [] } });
    if (pathname === prefix + '/github-apps/37') {
      upload = request.postDataJSON();
      if (wait) await wait;
      if (reject) return route.fulfill({ status: 400, json: { code: 'github_app_mismatch' } });
      apps.push(profile);
      return route.fulfill({ json: profile });
    }
    if (pathname.startsWith(prefix + '/github/')) {
      connection = request.postDataJSON();
      return route.fulfill({ status: 204 });
    }
    return route.abort();
  });
  await page.goto('/workbench/');
  await page.getByRole('button', { name: '资料管理', exact: true }).click();
  await page.getByRole('button', { name: '来源更新', exact: true }).click();
  await page.getByRole('button', { name: '连接来源', exact: true }).click();
  await page.getByText('连接 GitHub 仓库', { exact: true }).click();
  const settings = page.getByRole('region', { name: 'GitHub App 配置' });
  await settings.getByLabel('GitHub App ID', { exact: true }).fill('37');
  await settings.getByLabel('上传私钥文件（.pem）').setInputFiles({
    name: 'synthetic-app.pem',
    mimeType: 'application/x-pem-file',
    buffer: Buffer.from(privateKey),
  });
  await settings.getByRole('button', { name: '验证并保存 App' }).click();
  return { settings, upload: () => upload, connection: () => connection };
}

test('GitHub App upload selects the saved application without retaining its private key', async ({
  page,
}, info) => {
  const state = await openSettings(page);
  await expect(state.settings.getByRole('status')).toContainText('已保存 Synthetic App');
  expect(state.upload()).toEqual({ private_key: privateKey });
  await expect(state.settings.getByLabel('上传私钥文件（.pem）')).toHaveValue('');
  await state.settings.screenshot({ path: info.outputPath('github-app-settings.png') });
  await expect(page.getByLabel('使用的 GitHub App')).toHaveValue('37');
  const github = page.getByRole('region', { name: 'GitHub 接入' });
  await github.getByLabel('来源名称', { exact: true }).fill('Browser synthetic source');
  await github.getByLabel('安装 ID', { exact: true }).fill('17');
  await github.getByLabel('仓库 ID', { exact: true }).fill('44');
  await github.getByLabel('所有者', { exact: true }).fill('fixture-owner');
  await github.getByLabel('仓库名', { exact: true }).fill('synthetic-docs');
  await github.getByLabel('分支', { exact: true }).fill('main');
  await github.getByLabel('仓库内目录', { exact: true }).fill('docs');
  await github.getByLabel('我已核对目标库成员可访问此来源及其历史原件').check();
  await github.getByRole('button', { name: '连接只读来源' }).click();
  await expect.poll(() => state.connection()?.app_id).toBe(37);
  expect(state.connection()).not.toHaveProperty('private_key');
  expect(await page.locator('body').innerText()).not.toContain('synthetic-browser-key');
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain(
    'synthetic-browser-key',
  );
});

test('GitHub App validation failure shows a fixed error and does not select an application', async ({
  page,
}) => {
  const state = await openSettings(page, true);
  await expect(state.settings.getByRole('alert')).toContainText(
    '私钥与填写的 GitHub App ID 不匹配',
  );
  await expect(page.getByLabel('使用的 GitHub App')).toHaveValue('');
  expect(await page.locator('body').innerText()).not.toContain('synthetic-browser-key');
});

test('a late App catalog cannot overwrite a newly saved application', async ({ page }) => {
  let release!: () => void;
  const catalogWait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const state = await openSettings(page, false, undefined, catalogWait);
  await expect(state.settings.getByRole('status')).toContainText('已保存 Synthetic App');
  const response = page.waitForResponse('**/github-apps');
  release();
  await (await response).finished();
  await page.waitForLoadState('networkidle');
  await expect(page.getByLabel('使用的 GitHub App')).toHaveValue('37');
  await expect(state.settings).toContainText('已配置：Synthetic App (37)');
});

test('late App validation cannot populate a different library', async ({ page }) => {
  let release!: () => void;
  const wait = new Promise<void>((resolve) => {
    release = resolve;
  });
  const state = await openSettings(page, false, wait);
  await expect.poll(() => state.upload()).toEqual({ private_key: privateKey });
  await page.getByRole('button', { name: '返回资料库', exact: true }).click();
  await page.getByRole('combobox', { name: '切换知识库' }).click();
  await page.getByRole('option', { name: '另一资料库' }).click();
  await page.getByRole('button', { name: '来源更新', exact: true }).click();
  await page.getByRole('button', { name: '连接来源', exact: true }).click();
  await page.getByText('连接 GitHub 仓库', { exact: true }).click();
  release();
  await expect(page.getByLabel('使用的 GitHub App')).toHaveValue('');
  await expect(page.getByRole('region', { name: 'GitHub App 配置' })).not.toContainText(
    'Synthetic App',
  );
});
