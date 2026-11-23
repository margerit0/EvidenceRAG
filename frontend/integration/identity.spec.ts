import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { backend } from './backend';
import { sharedPilot, unknownQuestion } from './shared-pilot';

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

async function assertSearch(request: APIRequestContext, url: string, library: string) {
  const response = await request.post(`${url}/api/search`, {
    data: { query: question, library_id: library },
  });
  expect(response.status()).toBe(200);
  const result = await response.json();
  expect(result.passages.map((passage: { doc_id: string }) => passage.doc_id)).toEqual([
    `${library}-synthetic`,
  ]);
  expect(result.rerank_enabled).toBe(true);
  expect(result.timings.dense_search_seconds).toBeGreaterThan(0);
  expect(result.timings.sparse_search_seconds).toBeGreaterThan(0);
}

test('shared workbench: login, scoped evidence, account switch, live revocation and restart', async ({
  page,
  request: admin,
}, info) => {
  const id = randomUUID().replaceAll('-', '');
  const pilot =
    info.project.name === 'shared-pilot'
      ? await sharedPilot(admin, id, info.outputPath('fixture'))
      : undefined;
  const { url, start, stop } =
    pilot ??
    backend(admin, 'scripts/serve_identity_demo.py', ['--schema', `zhrag_demo_${id}`], 8015);
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  try {
    await start();
    await page.goto(`${url}/`);
    await expect(page.getByRole('heading', { name: '登录文档调查工作台' })).toBeVisible();
    await signIn(page, 'pilot-a');
    if (pilot) {
      const session = (await page.context().cookies(url)).find(
        ({ name }) => name === 'zhrag_session',
      );
      expect(session && [session.secure, session.httpOnly, session.sameSite]).toEqual([
        true,
        true,
        'Strict',
      ]);
      const denied = await page.request.post(`${url}/api/search`, {
        data: { query: question, library_id: 'team-handbook' },
      });
      expect(denied.status()).toBe(403);
      expect(pilot.inputs.embedding).toBe(0);
      await assertSearch(page.request, url, 'all-staff');
    }
    await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('全员资料库');
    await page.getByRole('combobox', { name: '知识库' }).click();
    await expect(page.getByRole('option', { name: '团队手册库' })).toHaveCount(0);
    await page.keyboard.press('Escape');
    const publicRun = await startInvestigation(page, question);
    await expect(page.locator('.answer-body')).toContainText('各团队维护自己的备份制度');
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);
    const aRerank = pilot?.inputs.rerank.length ?? 0;
    const aModel = pilot?.inputs.model.length ?? 0;
    if (pilot) {
      for (const captured of [pilot.inputs.rerank, pilot.inputs.model]) {
        expect(captured.some((input) => input.includes('各团队维护自己的备份制度'))).toBe(true);
        expect(captured.filter((input) => input.includes(clause))).toHaveLength(0);
      }
    }

    await page.getByRole('button', { name: '退出登录' }).click();
    await signIn(page, 'pilot-b');
    await chooseHandbook(page);
    if (pilot) await assertSearch(page.request, url, 'team-handbook');
    const answered = await startInvestigation(page, question);
    const answeredPath = `${url}/api/investigations/${answered.run_id}`;
    await expect(page.locator('.answer-body')).toContainText(clause);
    const citation = page.waitForResponse(`${answeredPath}/citations/1`);
    await page.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
    expect((await citation).status()).toBe(200);
    await expect(page.getByRole('heading', { name: '星桥团队备份制度' })).toBeVisible();
    if (pilot) {
      expect(pilot.inputs.rerank.slice(aRerank).some((input) => input.includes(clause))).toBe(true);
      expect(pilot.inputs.model.slice(aModel).some((input) => input.includes(clause))).toBe(true);
    }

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
      const calls = pilot && [
        pilot.inputs.embedding,
        pilot.inputs.rerank.length,
        pilot.inputs.model.length,
      ];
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
      if (pilot) {
        expect([
          pilot.inputs.embedding,
          pilot.inputs.rerank.length,
          pilot.inputs.model.length,
        ]).toEqual(calls);
      }
    }

    async function assertAudit() {
      const response = await admin.get(`${url}/api/admin/audit`, {
        params: { user_id: subject.id, resource_type: 'library', resource_id: 'team-handbook' },
      });
      expect(response.status()).toBe(200);
      const raw = await response.text();
      for (const excluded of [password, question, clause]) expect(raw).not.toContain(excluded);
      expect(JSON.parse(raw).events).toContainEqual(
        expect.objectContaining({
          action: 'library.revoke',
          actor_username: 'pilot-admin',
          subject_username: 'pilot-b',
          result: 'success',
          request_id: revoked.headers()['x-request-id'],
        }),
      );
    }

    async function assertAfterRestart() {
      await page.reload();
      await expect(page.locator('.session-user')).toHaveText('pilot-b');
      await assertRevoked();
      await assertAudit();
    }

    await assertRevoked();
    let pendingUrl: string | undefined;
    if (pilot) {
      const pending = await startInvestigation(page, `${question} ${unknownQuestion}`);
      pendingUrl = `${url}/api/investigations/${pending.run_id}`;
      await expect.poll(() => pilot.inputs.held).toBe(1);
    }
    await stop();
    if (pilot) await pilot.backupAndRestore();
    await start();
    await assertAfterRestart();

    if (pilot && pendingUrl) {
      const unknown = pendingUrl;
      const { inputs } = pilot;
      async function assertUnknown() {
        await expect
          .poll(
            async () => {
              const response = await page.request.get(unknown);
              return response.ok() ? await response.json() : null;
            },
            { timeout: 30_000 },
          )
          .toMatchObject({ status: 'unrecoverable', reason: 'call_outcome_unknown' });
        const pending = await (await page.request.get(unknown)).json();
        const resume = await page.request.post(`${unknown}/resume`, {
          data: { request_id: 'no-reissue', version: pending.version },
        });
        expect(resume.status()).toBe(409);
        expect(inputs.held).toBe(1);
      }
      await assertUnknown();
      await pilot.startRestored();
      await assertAfterRestart();
      await assertUnknown();
      await assertSearch(page.request, url, 'all-staff');
      const disabled = await admin.post(`${url}/api/admin/users/${subject.id}/disable`);
      expect(disabled.status()).toBe(204);
      expect((await page.request.get(`${url}/api/session`)).status()).toBe(401);
      const disabledLogin = await page.request.post(`${url}/api/session/login`, {
        data: { username: 'pilot-b', password },
      });
      expect(disabledLogin.status()).toBe(401);
      await page.reload();
      await signIn(page, 'pilot-a');
      const restoredRun = await page.request.get(`${url}/api/investigations/${publicRun.run_id}`);
      expect(restoredRun.status()).toBe(200);
      expect((await restoredRun.text()).includes('各团队维护自己的备份制度')).toBe(true);
    }
    expect(errors).toEqual([]);
  } finally {
    if (pilot) await pilot.dispose();
    else await stop();
  }
});
