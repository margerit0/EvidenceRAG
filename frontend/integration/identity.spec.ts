import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { backend } from './backend';

const password = 'synthetic-pilot-password';
const question = '星桥的备份制度是什么？';
const clause = '琥珀-713';

async function signIn(page: Page, username: string) {
  await page.getByLabel('用户名').fill(username);
  await page.getByLabel('密码').fill(password);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.session-user')).toHaveText(username);
  await expect(page.getByRole('combobox', { name: '调查模型' })).toContainText('synthetic-pilot');
}

async function chooseHandbook(page: Page) {
  await page.getByRole('combobox', { name: '知识库' }).click();
  await page.getByRole('option', { name: '团队手册库' }).click();
}

async function startInvestigation(page: Page, query: string) {
  await page.getByRole('textbox', { name: '调查问题' }).fill(query);
  const created = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/investigations') && response.request().method() === 'POST',
  );
  await page.getByRole('button', { name: '开始调查', exact: true }).click();
  const response = await created;
  expect(response.status()).toBe(201);
  return response.json();
}

test('shared workbench: login, scoped evidence, account switch, live revocation and restart', async ({
  page,
  request: admin,
}) => {
  const schema = `zhrag_demo_${randomUUID().replaceAll('-', '')}`;
  const { url, start, stop } = backend(
    admin,
    'scripts/serve_identity_demo.py',
    ['--schema', schema],
    8015,
  );
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  try {
    await start();
    await page.goto(`${url}/`);
    await expect(page.getByRole('heading', { name: '登录文档调查工作台' })).toBeVisible();
    await signIn(page, 'pilot-a');
    await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('全员资料库');
    await page.getByRole('combobox', { name: '知识库' }).click();
    await expect(page.getByRole('option', { name: '团队手册库' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    await startInvestigation(page, question);
    await expect(page.locator('.answer-body')).toContainText('各团队维护自己的备份制度');
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);

    await page.getByRole('button', { name: '退出登录' }).click();
    await signIn(page, 'pilot-b');
    await chooseHandbook(page);
    const answered = await startInvestigation(page, question);
    const answeredPath = `${url}/api/investigations/${answered.run_id}`;
    await expect(page.locator('.answer-body')).toContainText(clause);
    const citation = page.waitForResponse(`${answeredPath}/citations/1`);
    await page.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
    expect((await citation).status()).toBe(200);
    await expect(page.getByRole('heading', { name: '星桥团队备份制度' })).toBeVisible();

    await page.getByRole('button', { name: '退出登录' }).click();
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);
    await signIn(page, 'pilot-a');
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);
    expect((await page.request.get(answeredPath)).status()).toBe(404);
    await page.getByRole('button', { name: '退出登录' }).click();
    await signIn(page, 'pilot-b');
    await chooseHandbook(page);
    await expect(page.locator('.answer-body')).toContainText(clause);

    const created = await startInvestigation(page, `${question} 请检查演练班组。`);
    const old = `${url}/api/investigations/${created.run_id}`;
    await expect(page.locator('.answer-status')).toContainText('等待补充信息');
    const saved = await (await page.request.get(old)).json();
    expect(saved.response.sources[0].text).toContain(clause);
    await expect(page.getByRole('textbox', { name: '请补充本次演练的班组。' })).toBeVisible();

    const user = await admin.post(`${url}/api/session/login`, {
      data: { username: 'pilot-admin', password },
    });
    expect(user.status()).toBe(200);
    const access = await (await admin.get(`${url}/api/admin/access`)).json();
    const subject = access.users.find((row: { username: string }) => row.username === 'pilot-b');
    const streamUrl = `${old}/stream?after=${saved.cursor}&observer=pilot`;
    const handshake = page.waitForResponse(streamUrl);
    const streamText = page.evaluate(async (stream) => (await fetch(stream)).text(), streamUrl);
    expect((await handshake).status()).toBe(200);
    const revoked = await admin.delete(
      `${url}/api/admin/libraries/team-handbook/members/${subject.id}`,
    );
    expect(revoked.status()).toBe(204);
    const stopped = await streamText;
    expect(stopped).toContain('event: access_revoked');
    expect(stopped).not.toContain(clause);
    await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('全员资料库');
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);

    async function assertRevoked() {
      const blocked = [
        await page.request.post(`${url}/api/search`, {
          data: { query: question, library_id: 'team-handbook' },
        }),
        await page.request.get(old),
        await page.request.get(`${answeredPath}/citations/1`),
        await page.request.get(`${old}/events?after=${saved.cursor}`),
        await page.request.get(`${old}/stream?after=${saved.cursor}`),
        await page.request.post(`${old}/resume`, {
          data: { request_id: 'pilot-resume-attempt', version: saved.version },
        }),
      ];
      for (const response of blocked) {
        expect(response.status()).toBe(403);
        expect(await response.text()).not.toContain(clause);
      }
    }

    await assertRevoked();
    await stop();
    await start();
    await page.reload();
    await expect(page.locator('.session-user')).toHaveText('pilot-b');
    await assertRevoked();
    const audit = await (
      await admin.get(`${url}/api/admin/audit`, {
        params: { user_id: subject.id, resource_type: 'library', resource_id: 'team-handbook' },
      })
    ).json();
    expect(audit.events).toContainEqual(
      expect.objectContaining({
        action: 'library.revoke',
        actor_username: 'pilot-admin',
        subject_username: 'pilot-b',
        result: 'success',
        request_id: revoked.headers()['x-request-id'],
      }),
    );
    expect(errors).toEqual([]);
  } finally {
    await stop();
  }
});
