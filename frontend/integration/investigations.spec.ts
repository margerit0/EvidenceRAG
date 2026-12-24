import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { backend } from './backend';

test('real backend: refresh, reconnect, supplement, pause, process restart and citations', async ({
  page,
  request,
}, info) => {
  const schema = `zhrag_demo_${randomUUID().replaceAll('-', '')}`;
  const { url, start, stop } = backend(
    request,
    'scripts/serve_investigation_demo.py',
    ['--schema', schema, '--delay', '1.2'],
    8013,
  );
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  try {
    await start();
    await page.goto(`${url}/workbench/`);
    await page.getByLabel('用户名').fill('demo');
    await page.getByLabel('密码').fill('synthetic-demo-password');
    await page.getByRole('button', { name: '登录', exact: true }).click();
    await page.getByRole('button', { name: '文档调查', exact: true }).click();
    await expect(page.getByRole('combobox', { name: '调查模型' })).toContainText('synthetic-demo');
    await page.getByRole('textbox', { name: '调查问题' }).fill('星桥集群可以升级吗？');
    const creation = page.waitForResponse(
      (response) =>
        response.url().endsWith('/api/investigations') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: '开始调查', exact: true }).click();
    const created = await (await creation).json();
    const runId = created.run_id;
    // Exercise the same lease-claim window immediately after create and resume.
    await page.getByRole('button', { name: '暂停调查', exact: true }).click();
    await expect(page.locator('.answer-status')).toContainText('已暂停');
    await page.getByRole('button', { name: '继续调查', exact: true }).click();
    await page.getByRole('button', { name: '暂停调查', exact: true }).click();
    await expect(page.locator('.answer-status')).toContainText('已暂停');
    const resume = page.waitForResponse(`${url}/api/investigations/${runId}/resume`);
    await page.getByRole('button', { name: '继续调查', exact: true }).click();
    expect((await resume).status()).toBe(200);
    await page.reload();
    await expect(page.locator('.submitted-query')).toContainText('星桥集群');
    await expect(page.locator('.answer-status')).toContainText('等待补充信息');
    const before = await (await page.request.get(`${url}/api/investigations/${runId}`)).json();
    expect(before.response.usage).toMatchObject({ model_calls: 3, search_calls: 1, read_calls: 1 });
    await page.screenshot({ path: info.outputPath('waiting.png'), fullPage: true });
    await page.context().setOffline(true);
    await expect(page.getByText('进度连接已断开，正在重连。调查保留在服务端。')).toBeVisible();
    await page.context().setOffline(false);
    await expect(page.getByText('进度连接已断开，正在重连。调查保留在服务端。')).toHaveCount(0);
    await page.getByRole('textbox', { name: /请补充星桥集群/ }).fill('甲版升级到乙版');
    await page.getByRole('button', { name: '提交补充并继续' }).click();
    await page.getByRole('button', { name: '暂停调查' }).click();
    await expect(page.locator('.answer-status')).toContainText('已暂停');
    const paused = await (await page.request.get(`${url}/api/investigations/${runId}`)).json();
    expect(paused.response.sources[0].citation_id).toBe(1);
    const header = page
      .locator('.topbar')
      .filter({ has: page.getByRole('button', { name: '新调查', exact: true }) });
    for (const width of [360, 390]) {
      await page.setViewportSize({ width, height: 844 });
      await expect
        .poll(() =>
          header.evaluate((element) => {
            const right = element.getBoundingClientRect().right;
            return [...element.querySelectorAll('button')]
              .filter((button) => button.getBoundingClientRect().right > right)
              .map((button) => button.textContent?.trim());
          }),
        )
        .toEqual([]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
    }
    await page.screenshot({ path: info.outputPath('paused-mobile.png'), fullPage: true });
    await stop();
    await start();
    await page.reload();
    await expect(page.locator('.answer-status')).toContainText('已暂停');
    await page.getByRole('button', { name: '继续调查' }).click();
    await expect(page.locator('.answer-status')).toContainText('已生成答案');
    const final = await (await page.request.get(`${url}/api/investigations/${runId}`)).json();
    expect(final.response.usage).toMatchObject({ model_calls: 6, search_calls: 2, read_calls: 2 });
    expect(final.progress.slice(0, before.progress.length)).toEqual(before.progress);
    expect((await (await page.request.get(`${url}/api/investigations`)).json()).runs).toHaveLength(
      1,
    );
    await page.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
    await expect(
      page.getByText('【原创合成文档】星桥是虚构系统。', { exact: false }).first(),
    ).toBeVisible();
    await page.screenshot({ path: info.outputPath('answer-citation.png'), fullPage: true });
    await page.getByRole('button', { name: '关闭' }).last().click();
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.screenshot({ path: info.outputPath('completed-desktop.png'), fullPage: true });
    await page.getByRole('button', { name: '切换深色' }).click();
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
    await page.screenshot({
      path: info.outputPath('completed-dark.png'),
      fullPage: true,
      animations: 'disabled',
    });
    expect(errors).toEqual([]);
  } finally {
    await stop();
  }
});

for (const [query, reply] of [
  ['你能做什么', '直接帮我搜索口令相关内容'],
  ['帮我搜索口令相关内容', '所有'],
]) {
  test(`adaptive clarification after ${query}`, async ({ page, request }) => {
    const schema = `zhrag_demo_${randomUUID().replaceAll('-', '')}`;
    const { url, start, stop } = backend(
      request,
      'scripts/serve_investigation_demo.py',
      ['--schema', schema, '--delay', '0.1'],
      8013,
    );
    try {
      await start();
      await page.goto(`${url}/workbench/`);
      await page.getByLabel('用户名').fill('demo');
      await page.getByLabel('密码').fill('synthetic-demo-password');
      await page.getByRole('button', { name: '登录', exact: true }).click();
      await page.getByRole('button', { name: '文档调查', exact: true }).click();
      await page.getByRole('textbox', { name: '调查问题' }).fill(query);
      await page.getByRole('button', { name: '开始调查', exact: true }).click();
      const form = page.locator('.investigation-controls form');
      await expect(form).toBeVisible();
      await page.reload();
      await expect(form).toBeVisible();
      await expect(form.locator('label')).toHaveCount(1);
      const preview = form.locator('.clarification-preview');
      if (reply === '所有') {
        await expect(preview.locator('li b')).toHaveText(['登录口令', '动态口令']);
        await expect(form.locator('.clarification-preview + label')).toHaveText('想了解哪种口令？');
      } else {
        await expect(preview).toHaveCount(0);
        await expect(form).toContainText('希望调查什么？');
      }
      await form.getByRole('textbox').fill(reply);
      const sent = page.waitForRequest('**/supplement');
      await form.getByRole('button').click();
      const body = (await sent).postDataJSON();
      expect(body.text).toBe(reply);
      expect(body.clarification_preview).toBeUndefined();
      await expect(form).toHaveCount(0);
      await expect(page.locator('.answer-body')).toContainText('固定口令');
      await expect(page.locator('.answer-body')).toContainText('一次性动态口令');
      await expect(form).toHaveCount(0);
      const history = page.locator('.supplement-history');
      await history.locator('summary').click();
      await expect(history).toContainText('你：' + reply);
      await expect(history.locator('li')).toHaveCount(reply === '所有' ? 2 : 0);
    } finally {
      await stop();
    }
  });
}
