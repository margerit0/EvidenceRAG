import { expect, test, type Page } from '@playwright/test';

const initial = { id: 'synthetic', name: '合成资料库' };
const created = { id: 'library-' + 'a'.repeat(32), name: 'RagData' };

async function openManagement(page: Page, empty = false, rejectFirst = false) {
  const libraries = empty ? [] : [initial];
  const submissions: { name: string; request_id: string }[] = [];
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
          libraries,
        },
      });
    if (pathname === '/api/capabilities')
      return route.fulfill({ json: { agent_enabled: false, generation_enabled: false } });
    if (pathname === '/api/admin/imports') {
      if (request.method() === 'GET')
        return route.fulfill({ json: { libraries, create_library: true } });
      submissions.push(request.postDataJSON());
      if (rejectFirst && submissions.length === 1) return route.abort();
      libraries.push(created);
      return route.fulfill({ status: 201, json: created });
    }
    if (pathname.startsWith('/api/admin/imports/'))
      return route.fulfill({
        json: {
          current: { version: null, previous_version: null, generation: 0 },
          documents: [],
          drafts: [],
          directory_ingestion: true,
        },
      });
    if (pathname.endsWith('/github-apps')) return route.fulfill({ json: { apps: [] } });
    if (pathname.startsWith('/api/admin/directory-ingestion/'))
      return route.fulfill({
        json: { sources: [], batches: [], github: [], feishu: [], isolated: false },
      });
    return route.abort();
  });
  await page.goto('/workbench/');
  await page.getByRole('button', { name: '资料管理', exact: true }).click();
  await page.getByRole('button', { name: '新建知识库', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: '新建知识库' });
  await dialog.getByLabel('知识库名称').fill('RagData');
  return { dialog, submissions };
}

test('creating a library selects it and makes source configuration available', async ({ page }) => {
  const state = await openManagement(page);
  await expect(state.dialog).toContainText('新知识库仅你可访问');
  await state.dialog.getByRole('button', { name: '创建知识库', exact: true }).click();
  await expect(state.dialog).not.toBeVisible();
  await expect(page.getByRole('combobox', { name: '切换知识库' })).toHaveText(created.name);
  await expect(page.getByRole('heading', { name: 'RagData', exact: true })).toBeVisible();
  await expect(page.getByRole('status')).toContainText('已创建 RagData，仅你可访问');
  expect(state.submissions).toHaveLength(1);
  expect(state.submissions[0].name).toBe('RagData');
  expect(state.submissions[0].request_id).toMatch(/^[0-9a-f]{32}$/);
  expect(state.submissions[0]).not.toHaveProperty('all_users');
  await page.getByRole('button', { name: '来源更新', exact: true }).click();
  await page.getByRole('button', { name: '连接来源', exact: true }).click();
  await page.getByText('连接 GitHub 仓库', { exact: true }).click();
  await expect(page.getByRole('region', { name: 'GitHub App 配置' })).toBeVisible();
});

test('creation failure preserves the name and reuses its request when retried', async ({
  page,
}) => {
  const state = await openManagement(page, false, true);
  await state.dialog.getByRole('button', { name: '创建知识库', exact: true }).click();
  await expect(state.dialog.getByRole('alert')).toContainText('无法连接资料服务');
  await expect(state.dialog.getByLabel('知识库名称')).toHaveValue('RagData');
  await expect(page.getByRole('combobox', { name: '切换知识库', includeHidden: true })).toHaveText(
    initial.name,
  );
  await state.dialog.getByRole('button', { name: '创建知识库', exact: true }).click();
  await expect(state.dialog).not.toBeVisible();
  await expect(page.getByRole('combobox', { name: '切换知识库' })).toHaveText(created.name);
  expect(state.submissions).toHaveLength(2);
  expect(state.submissions[0]).toEqual(state.submissions[1]);
});

test('administrators without a readable library can still edit membership', async ({ page }) => {
  const state = await openManagement(page, true);
  await state.dialog.getByRole('button', { name: '关闭' }).click();
  await page.route('**/api/admin/access', (route) =>
    route.fulfill({
      json: {
        users: [{ id: 'synthetic-admin', username: 'admin', is_admin: true, enabled: true }],
        libraries: [{ ...initial, all_users: false, restricted_only: false }],
        memberships: [],
      },
    }),
  );
  await page.route('**/api/admin/libraries/synthetic/access', (route) => {
    expect(route.request().postDataJSON()).toEqual({
      expected: { all_users: false, member_ids: [] },
      all_users: false,
      member_ids: ['synthetic-admin'],
    });
    return route.fulfill({ status: 204 });
  });
  await page.route('**/api/admin/imports', (route) =>
    route.fulfill({ json: { libraries: [initial], create_library: true } }),
  );
  await page.getByRole('button', { name: '权限管理' }).click();
  const dialog = page.getByRole('dialog', { name: '知识库权限' });
  await dialog.getByRole('checkbox', { name: /admin/ }).check();
  await dialog.getByRole('button', { name: '保存权限' }).click();
  await expect(dialog.getByRole('status')).toHaveText('权限已保存');
  await dialog.getByRole('button', { name: '关闭' }).click();
  await expect(page.getByRole('combobox', { name: '切换知识库' })).toHaveText(initial.name);
});

test('an administrator can create the first accessible library', async ({ page }) => {
  const state = await openManagement(page, true);
  await state.dialog.getByRole('button', { name: '创建知识库', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'RagData', exact: true })).toBeVisible();
  await expect(page.getByRole('combobox', { name: '切换知识库' })).toHaveText(created.name);
  await expect(page.getByRole('button', { name: '上传资料', exact: true })).toBeEnabled();
});
