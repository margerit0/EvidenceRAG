import { expect, test } from '@playwright/test';
import { demoScript } from '../src/lib/demo';

const models = [
  { id: 'deepseek-v4.1-flash', name: 'DeepSeek V4.1 Flash' },
  { id: 'z-ai/glm-5.3', name: 'GLM 5.3' },
  { id: 'deepseek-v4.1-flash-1017', name: 'DeepSeek V4.1 Flash 1017' },
];

for (const appearance of ['glacier', 'shanlan']) {
  test(`DeepSeek generation provider submenu routes the selected model (${appearance})`, async ({
    page,
  }) => {
    const desktop = appearance === 'glacier';
    await page.setViewportSize({ width: desktop ? 1440 : 390, height: 844 });
    await page.addInitScript((appearance) => {
      localStorage.setItem('zhrag-appearance', appearance);
      localStorage.setItem('zhrag-run-mode', 'live');
      localStorage.setItem('zhrag-agent-model', 'deepseek-v4.1-flash-1017');
    }, appearance);
    await page.route('**/api/capabilities', (route) =>
      route.fulfill({
        json: {
          agent_enabled: true,
          agent_profile: 'synthetic',
          agent_models: [
            { id: 'grok', name: 'Grok' },
            {
              ...models[2],
              generation_providers: [
                { id: 'siliconflow', name: '硅基流动', model_name: 'DeepSeek V4.1 Flash 1214' },
              ],
            },
          ],
          agent_streaming: desktop,
          agent_persistence: !desktop,
          agent_retrieval_providers: [{ id: 'siliconflow', name: '硅基流动' }],
          default_agent_model: 'grok',
        },
      }),
    );
    const path = desktop ? '/api/investigate/stream' : '/api/investigations';
    await page.route(`**${path}`, (route) =>
      route.fulfill({
        status: route.request().method() === 'GET' ? 200 : 503,
        json: { runs: [] },
      }),
    );
    await page.goto('/workbench/');
    const picker = page.getByRole('button', { name: '调查模型' });
    await expect(picker).toContainText('DeepSeek V4.1 Flash 1017');
    await picker.click();
    const deepseek = page.getByRole('menuitem', { name: models[2].name });
    if (desktop) {
      await deepseek.hover();
    } else {
      await deepseek.click();
    }
    const defaultProvider = page.getByRole('menuitemradio', { name: '默认供应商（.env）' });
    await expect(defaultProvider).toHaveAttribute('aria-checked', 'true');
    const siliconflow = page.getByRole('menuitemradio', { name: '硅基流动' });
    const submenu = await siliconflow.boundingBox();
    expect(submenu!.x).toBeGreaterThanOrEqual(0);
    expect(submenu!.x + submenu!.width).toBeLessThanOrEqual(desktop ? 1440 : 390);
    await siliconflow.click();
    await expect(picker).toContainText('硅基流动');
    await expect(page.getByRole('combobox', { name: 'Embedding 和 Rerank 供应商' })).toContainText(
      '检索 · 默认',
    );
    const question = page.getByRole('textbox', { name: '调查问题' });
    const submit = page.getByRole('button', { name: '开始调查', exact: true });
    async function submitQuestion(text: string) {
      await question.fill(text);
      const request = page.waitForRequest(
        (request) => request.url().endsWith(path) && request.method() === 'POST',
      );
      await submit.click();
      return (await request).postDataJSON();
    }
    const chosen = await submitQuestion('合成的 DeepSeek 供应商请求');
    expect(chosen.model).toBe(models[2].id);
    expect(chosen.generation_provider).toBe('siliconflow');
    expect(chosen.retrieval_provider).toBeUndefined();
    await expect(picker).toBeEnabled();
    await picker.press('Enter');
    await deepseek.focus();
    await deepseek.press('ArrowRight');
    await expect(siliconflow).toHaveAttribute('aria-checked', 'true');
    await defaultProvider.press('Enter');
    const fallback = await submitQuestion('合成的 DeepSeek 供应商请求');
    expect(fallback.model).toBe(models[2].id);
    expect(fallback.generation_provider).toBeUndefined();
    if (!desktop) expect(fallback.request_id).not.toBe(chosen.request_id);
  });
}

for (const appearance of ['glacier', 'shanlan']) {
  test(`retrieval provider is selected next to the model (${appearance})`, async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.addInitScript((appearance) => {
      localStorage.setItem('zhrag-appearance', appearance);
      localStorage.setItem('zhrag-run-mode', 'live');
    }, appearance);
    await page.route('**/api/capabilities', (route) =>
      route.fulfill({
        json: {
          agent_enabled: true,
          agent_profile: 'synthetic',
          agent_models: models,
          default_agent_model: models[0].id,
          agent_retrieval_providers: [{ id: 'siliconflow', name: '硅基流动' }],
          agent_persistence: appearance === 'shanlan',
        },
      }),
    );
    const path = appearance === 'shanlan' ? '/api/investigations' : '/api/investigate';
    await page.route(`**${path}`, (route) =>
      route.fulfill({
        status: route.request().method() === 'GET' ? 200 : 503,
        json: { runs: [] },
      }),
    );
    await page.goto('/workbench/');
    const model = page.getByRole('combobox', { name: '调查模型' });
    const provider = page.getByRole('combobox', { name: 'Embedding 和 Rerank 供应商' });
    await expect(model).toBeVisible();
    await expect(provider).toContainText('检索 · 默认');
    await provider.click();
    await expect(page.getByRole('option', { name: '默认（.env）' })).toBeVisible();
    await page.getByRole('option', { name: '硅基流动' }).click();
    await expect(provider).toContainText('检索 · 硅基流动');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
      true,
    );

    await page.getByRole('textbox', { name: '调查问题' }).fill('原创供应商切换问题');
    const submitted = page.waitForRequest(
      (request) => request.url().endsWith(path) && request.method() === 'POST',
    );
    await page.getByRole('button', { name: '开始调查', exact: true }).click();
    expect((await submitted).postDataJSON()).toMatchObject({
      model: models[0].id,
      retrieval_provider: 'siliconflow',
    });
  });
}

for (const width of [1440, 390]) {
  for (const theme of ['light', 'dark'] as const) {
    test(`model selection routes each run and preserves history (${width}, ${theme})`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await page.addInitScript((theme) => localStorage.setItem('zhrag-theme', theme), theme);
      await page.route('**/api/**', (route) => route.abort());
      await page.route('**/api/capabilities', (route) =>
        route.fulfill({
          json: {
            agent_enabled: true,
            agent_profile: 'default-profile',
            agent_streaming: true,
            agent_models: models,
            default_agent_model: models[0].id,
          },
        }),
      );
      const requests: string[] = [];
      let release: (() => void) | undefined;
      await page.route('**/api/investigate/stream', async (route) => {
        const model = route.request().postDataJSON().model as string;
        requests.push(model);
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        const runId = `synthetic-model-${requests.length}`;
        const script = demoScript('answered', runId);
        await route.fulfill({
          contentType: 'text/event-stream',
          body:
            script.events
              .map((event) => `event: progress\ndata: ${JSON.stringify(event)}\n\n`)
              .join('') +
            `event: result\ndata: ${JSON.stringify({ run_id: runId, response: { ...script.result, model, agent_profile: model } })}\n\n`,
        });
      });
      await page.goto('/workbench/');
      await expect(page.getByRole('combobox', { name: '调查模型' })).toHaveCount(0);
      await page.getByRole('combobox', { name: '运行模式' }).click();
      await page.getByRole('option', { name: '连接服务', exact: true }).click();
      const selector = page.getByRole('combobox', { name: '调查模型' });
      await expect(selector).toContainText('DeepSeek');
      await expect(
        page.locator('.page-heading').getByRole('combobox', { name: '调查模型' }),
      ).toHaveCount(0);
      await expect(
        page.locator('.composer-actions').getByRole('combobox', { name: '调查模型' }),
      ).toBeVisible();
      const modelBox = await selector.boundingBox();
      const sendBox = await page
        .getByRole('button', { name: '开始调查', exact: true })
        .boundingBox();
      expect(modelBox!.x + modelBox!.width).toBeLessThanOrEqual(sendBox!.x);
      expect(
        Math.abs(modelBox!.y + modelBox!.height / 2 - sendBox!.y - sendBox!.height / 2),
      ).toBeLessThan(3);
      await selector.click();
      await expect(page.getByRole('option', { name: 'GLM 5.3', exact: true })).toBeVisible();
      // Opening the portal can move the trigger; compare the current layout and
      // allow one CSS pixel for fractional positioning rounded by the browser.
      await expect(async () => {
        const menu = await page.getByRole('listbox').boundingBox();
        const trigger = await page
          .getByRole('combobox', { name: '调查模型', includeHidden: true })
          .boundingBox();
        expect(menu).not.toBeNull();
        expect(trigger).not.toBeNull();
        expect(menu!.x).toBeGreaterThanOrEqual(0);
        expect(menu!.x + menu!.width).toBeLessThanOrEqual(width);
        expect(menu!.y + menu!.height).toBeLessThanOrEqual(trigger!.y + 1);
      }).toPass({ timeout: 5_000 });
      await page.screenshot({ path: info.outputPath('model-menu.png') });
      await page.getByRole('option', { name: 'GLM 5.3', exact: true }).click();
      await expect(selector).toBeFocused();
      await page.getByRole('textbox', { name: '调查问题' }).fill('第一次合成模型调查');
      await page.getByRole('button', { name: '开始调查', exact: true }).click();
      await expect.poll(() => requests.length).toBe(1);
      await expect(selector).toBeDisabled();
      await expect(page.locator('.data-tag')).toContainText('GLM 5.3');
      release!();
      await expect(page.locator('.answer-status')).toContainText('已生成答案');
      await selector.click();
      await page.getByRole('option', { name: 'DeepSeek V4.1 Flash', exact: true }).click();
      await expect(page.locator('.data-tag')).toContainText('GLM 5.3');
      await page.getByRole('textbox', { name: '调查问题' }).fill('第二次合成模型调查');
      await page.getByRole('button', { name: '开始调查', exact: true }).click();
      await expect.poll(() => requests.length).toBe(2);
      release!();
      await expect(page.locator('.answer-status')).toContainText('已生成答案');
      await expect(page.locator('.data-tag')).toContainText('DeepSeek V4.1 Flash');
      await page.getByRole('button', { name: '运行历史' }).click();
      const first = page.getByRole('button').filter({ hasText: '第一次合成模型调查' });
      await expect(first).toContainText('GLM 5.3');
      await first.click();
      await expect(page.locator('.data-tag')).toContainText('GLM 5.3');
      expect(requests).toEqual([models[1].id, models[0].id]);
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
      await page.screenshot({ path: info.outputPath('model-history.png'), fullPage: true });
      await selector.click();
      await page.getByRole('option', { name: 'GLM 5.3', exact: true }).click();
      await page.reload();
      await page.getByRole('combobox', { name: '运行模式' }).click();
      await page.getByRole('option', { name: '连接服务', exact: true }).click();
      await expect(page.getByRole('combobox', { name: '调查模型' })).toContainText('GLM 5.3');
      expect(requests).toHaveLength(2);
    });
  }
}

test('unavailable saved model falls back to advertised default without submitting', async ({
  page,
}) => {
  const posts: string[] = [];
  await page.addInitScript(() => localStorage.setItem('zhrag-agent-model', 'retired-model'));
  await page.route('**/api/**', (route) => {
    posts.push(route.request().method());
    return route.abort();
  });
  await page.route('**/api/capabilities', (route) =>
    route.fulfill({
      json: {
        agent_enabled: true,
        agent_profile: 'default',
        agent_models: models,
        default_agent_model: models[0].id,
      },
    }),
  );
  await page.goto('/workbench/');
  await page.getByRole('combobox', { name: '运行模式' }).click();
  await page.getByRole('option', { name: '连接服务', exact: true }).click();
  await expect(page.getByRole('combobox', { name: '调查模型' })).toContainText('DeepSeek');
  expect(posts).toEqual([]);
});

test('catalog candidate submits its public model ID and displays its name', async ({ page }) => {
  await page.route('**/api/**', (route) => route.abort());
  await page.route('**/api/capabilities', (route) =>
    route.fulfill({
      json: {
        agent_enabled: true,
        agent_profile: 'default',
        agent_streaming: true,
        agent_models: models,
        default_agent_model: models[0].id,
      },
    }),
  );
  const requests: string[] = [];
  await page.route('**/api/investigate/stream', (route) => {
    const model = route.request().postDataJSON().model as string;
    requests.push(model);
    const result = demoScript('answered', 'synthetic-catalog').result;
    return route.fulfill({
      contentType: 'text/event-stream',
      body: `event: result\ndata: ${JSON.stringify({ run_id: 'synthetic-catalog', response: { ...result, model, agent_profile: 'catalog-profile' } })}\n\n`,
    });
  });
  await page.goto('/workbench/');
  await page.getByRole('combobox', { name: '运行模式' }).click();
  await page.getByRole('option', { name: '连接服务', exact: true }).click();
  await page.getByRole('combobox', { name: '调查模型' }).click();
  await page.getByRole('option', { name: models[2].name, exact: true }).click();
  await page.getByRole('textbox', { name: '调查问题' }).fill('合成目录模型调查');
  await page.getByRole('button', { name: '开始调查', exact: true }).click();
  await expect(page.locator('.answer-status')).toContainText('已生成答案');
  await expect(page.locator('.data-tag')).toContainText(models[2].name);
  expect(requests).toEqual([models[2].id]);
});
