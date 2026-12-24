import { expect, test, type Page } from '@playwright/test';
import { demoScript } from '../src/lib/demo';

async function emit(page: Page, event: string, data: unknown) {
  await page.evaluate(
    ({ event, data }) => {
      const feed = (window as unknown as { retryFeed: ReadableStreamDefaultController<Uint8Array> })
        .retryFeed;
      feed.enqueue(new TextEncoder().encode(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`));
    },
    { event, data },
  );
}

for (const width of [1440, 390]) {
  for (const outcome of ['success', 'failure'] as const) {
    test(`shows live retries and keeps their history: ${width} ${outcome}`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
      await page.route('**/api/**', (route) => route.abort());
      await page.route('**/api/session', (route) =>
        route.fulfill({
          json: {
            user: { id: 'synthetic-user', username: 'synthetic', is_admin: false },
            library_imports: false,
            libraries: [{ id: 'synthetic', name: '合成知识库' }],
          },
        }),
      );
      await page.route('**/api/capabilities', (route) =>
        route.fulfill({
          json: {
            agent_enabled: true,
            agent_profile: 'synthetic',
            agent_streaming: true,
          },
        }),
      );
      await page.addInitScript(() => {
        const original = window.fetch;
        window.fetch = async (input, init) => {
          if (String(input).endsWith('/api/investigate/stream')) {
            const body = new ReadableStream<Uint8Array>({
              start(controller) {
                (
                  window as unknown as { retryFeed: ReadableStreamDefaultController<Uint8Array> }
                ).retryFeed = controller;
              },
            });
            return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } });
          }
          return original(input, init);
        };
      });
      await page.goto('/workbench/');
      await page.getByRole('combobox', { name: '运行模式' }).click();
      await page.getByRole('option', { name: '连接服务', exact: true }).click();
      await expect(page.locator('.connection-note')).toContainText('服务已连接');
      await page.getByRole('textbox', { name: '调查问题' }).fill('合成升级问题');
      await page.getByRole('button', { name: '开始调查', exact: true }).click();
      await page.waitForFunction(() => !!(window as unknown as { retryFeed?: unknown }).retryFeed);
      const script = demoScript('answered', 'retry-service');
      const start = script.events[0];
      await emit(page, 'progress', start);
      const retry = {
        number: 1,
        max_retries: 5,
        stage: 'waiting',
        delay_seconds: 5,
        failure_kind: 'timeout',
        http_status: null,
      };
      const waiting = { ...start, seq: 2, phase: 'retrying', elapsed_seconds: 60, retry };
      await emit(page, 'progress', waiting);
      await expect(page.locator('.current-action')).toContainText('第 1/5 次重试');
      await expect(page.locator('.current-action')).toContainText('等待 5 秒后重试');
      await expect(page.locator('.timeline-row')).toHaveCount(1);
      await page.locator('.timeline-row').first().click();
      await expect(page.getByRole('region', { name: '模型调用重试' })).toContainText('调用超时');
      const retryDetails = page.getByRole('region', { name: '模型调用重试' });
      await expect(retryDetails).toBeInViewport({ ratio: 1 });
      expect(
        await retryDetails.evaluate((element) => element.scrollWidth <= element.clientWidth),
      ).toBe(true);
      await page.screenshot({ path: info.outputPath('retry-waiting.png') });
      await emit(page, 'progress', {
        ...waiting,
        seq: 3,
        elapsed_seconds: 65,
        retry: { ...retry, stage: 'attempt', delay_seconds: 0 },
      });
      await expect(page.locator('.current-action')).toContainText('重试请求进行中');
      const result =
        outcome === 'success'
          ? script.result
          : demoScript('generation_timeout', 'retry-service').result;
      await emit(page, 'progress', {
        ...start,
        seq: 4,
        phase: 'completed',
        elapsed_seconds: 70,
        outcome: outcome === 'success' ? 'ok' : 'generation_timeout',
      });
      await emit(page, 'result', { run_id: 'retry-service', response: result });
      await expect(page.locator('.answer-status')).toContainText(
        outcome === 'success' ? '已生成答案' : '模型调用超时',
      );
      const details = page.getByRole('region', { name: '模型调用重试' });
      await expect(details).toContainText('已发起 1 次重试');
      await expect(details).toContainText('已发起请求');
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(
        true,
      );
    });
  }
}
