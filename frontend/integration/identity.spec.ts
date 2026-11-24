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

test('managed library releases pin investigations and preserve authorization across rollback', async ({
  browser,
  page,
  request: admin,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const output = info.outputPath('fixture');
  const pilot = await sharedPilot(admin, randomUUID().replaceAll('-', ''), output, true);
  const { url, inputs } = pilot;
  const second = '靛蓝-842';
  const library = 'team-handbook';
  const a = await browser.newPage({ ignoreHTTPSErrors: true });
  const report: { stage: string; aRerank: number; aModel: number }[] = [];
  try {
    await pilot.start();
    await page.goto(`${url}/workbench/`);
    await signIn(page, 'pilot-b');
    await chooseHandbook(page);
    const old = await startInvestigation(page, `${question} 请检查演练班组。`);
    const oldPath = `${url}/api/investigations/${old.run_id}`;
    await expect(page.locator('.answer-status')).toContainText('等待补充信息');
    const saved = await (await page.request.get(oldPath)).json();
    expect(saved.response.sources[0].text).toContain(clause);

    for (const username of ['pilot-admin', 'pilot-a']) {
      const request = username === 'pilot-admin' ? admin : a.request;
      expect(
        (
          await request.post(`${url}/api/session/login`, {
            data: { username, password },
          })
        ).status(),
      ).toBe(200);
    }
    const token = (await admin.storageState()).cookies.find(
      (c) => c.name === 'zhrag_session',
    )!.value;
    const regularToken = (await a.context().cookies(url)).find(
      (c) => c.name === 'zhrag_session',
    )!.value;
    expect((await pilot.release(regularToken, 'status', library)).code).toBe(1);
    const command = (...args: string[]) => pilot.release(token, ...args);
    const receipt = async (version: string, generation: number, ...args: string[]) =>
      expect(await command(...args)).toMatchObject({ code: 0, receipt: { version, generation } });
    await pilot.stop();
    for (const name of ['all-staff', library]) {
      await receipt(
        'v1',
        1,
        'register',
        name,
        'v1',
        '--artifacts',
        info.outputPath('fixture', name),
        '--uri',
        pilot.indexUri('milvus.db'),
        '--alias',
        pilot.initialAlias(name),
        '--request-id',
        `initial-${name}`,
      );
    }
    await pilot.startManaged();
    await page.reload();
    await a.goto(`${url}/workbench/`);
    await expect(a.locator('.session-user')).toHaveText('pilot-a');

    async function publicOnly(stage: string) {
      const start = [inputs.rerank.length, inputs.model.length];
      expect(
        (
          await a.request.post(`${url}/api/search`, {
            data: { query: question, library_id: library },
          })
        ).status(),
      ).toBe(403);
      await startInvestigation(a, question);
      await expect(a.locator('.answer-body')).toContainText('各团队维护自己的备份制度');
      const samples = [inputs.rerank.slice(start[0]), inputs.model.slice(start[1])];
      for (const payloads of samples) {
        expect(payloads.some((payload) => payload.includes('各团队维护自己的备份制度'))).toBe(true);
        expect(
          payloads.filter((payload) => payload.includes(clause) || payload.includes(second)),
        ).toHaveLength(0);
      }
      report.push({ stage, aRerank: samples[0].length, aModel: samples[1].length });
    }

    async function handbook(expected: string, other: string) {
      const start = [inputs.rerank.length, inputs.model.length];
      await chooseHandbook(page);
      const created = await startInvestigation(page, question);
      expect(created.library_release).toBe(expected === clause ? 'v1' : 'v2');
      await expect(page.locator('.answer-body')).toContainText(expected);
      await expect(page.locator('.answer-body')).not.toContainText(other);
      const path = `${url}/api/investigations/${created.run_id}`;
      const citation = page.waitForResponse(`${path}/citations/1`);
      await page.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
      const response = await citation;
      expect(response.status()).toBe(200);
      expect(await response.text()).toContain(expected);
      expect(await response.text()).not.toContain(other);
      await expect(
        page.getByRole('heading', {
          name: expected === clause ? '星桥团队备份制度' : '星桥团队新版备份制度',
        }),
      ).toBeVisible();
      for (const payloads of [inputs.rerank.slice(start[0]), inputs.model.slice(start[1])]) {
        expect(payloads.some((payload) => payload.includes(expected))).toBe(true);
        expect(payloads.some((payload) => payload.includes(other))).toBe(false);
      }
      return path;
    }

    await publicOnly('v1');
    await handbook(clause, second);
    await pilot.stageUpdate();
    expect(
      await command(
        'prepare',
        library,
        'v2',
        '--artifacts',
        info.outputPath('fixture', 'team-handbook-v2'),
        '--uri',
        pilot.indexUri('milvus-v2.db'),
      ),
    ).toMatchObject({ code: 0, receipt: { version: 'v2', prepared: true } });
    const next = ['activate', library, 'v2', '--expect', 'v1', '--generation', '1', '--request-id'];
    const race = await Promise.all(
      ['publish-v2-a', 'publish-v2-b'].map((key) => command(...next, key)),
    );
    expect(race.map(({ code }) => code).sort()).toEqual([0, 1]);
    expect(race.find(({ code }) => code === 1)?.stderr).toContain('stale_library_release');
    const winner = ['publish-v2-a', 'publish-v2-b'][race.findIndex(({ code }) => code === 0)];
    await receipt('v2', 2, ...next, winner);
    await publicOnly('v2');
    const published = await handbook(second, clause);
    const resumed = await page.request.post(`${oldPath}/supplement`, {
      data: {
        request_id: 'continue-original',
        version: saved.version,
        wait_id: saved.wait_id,
        text: '继续原版',
      },
    });
    expect(resumed.status()).toBe(200);
    await expect
      .poll(async () => (await (await page.request.get(oldPath)).json()).status)
      .toBe('completed');
    expect(await (await page.request.get(`${oldPath}/citations/1`)).text()).toContain(clause);

    await pilot.killSwitch(token);
    await pilot.stop();
    await pilot.start();
    await page.reload();
    await receipt('v2', 2, 'status', library);
    await handbook(second, clause);
    const rollback = [
      'rollback',
      library,
      '--expect',
      'v2',
      '--generation',
      '2',
      '--request-id',
      'kill-rollback',
    ];
    await receipt('v1', 3, ...rollback);
    await receipt('v1', 3, ...rollback);
    await receipt('v2', 2, ...next, winner);
    expect((await command(...next, 'aba-check')).stderr).toContain('stale_library_release');
    expect((await command('activate', library, 'v1', ...next.slice(3), winner)).stderr).toContain(
      'idempotency_conflict',
    );
    await publicOnly('rollback-v1');
    await handbook(clause, second);
    expect(await (await page.request.get(`${published}/citations/1`)).text()).toContain(second);

    await pilot.stop();
    await pilot.backupAndRestore();
    await pilot.startRestored();
    expect((await page.request.get(`${url}/readyz`)).status()).toBe(200);
    await publicOnly('restored-v1');
    await handbook(clause, second);
    expect(await (await page.request.get(`${published}/citations/1`)).text()).toContain(second);

    await receipt(
      'v2',
      4,
      'activate',
      library,
      'v2',
      '--expect',
      'v1',
      '--generation',
      '3',
      '--request-id',
      'republish-v2',
    );
    await handbook(second, clause);
    const { users } = await (await admin.get(`${url}/api/admin/access`)).json();
    const { id } = users.find((user: { username: string }) => user.username === 'pilot-b');
    expect(
      (await admin.delete(`${url}/api/admin/libraries/${library}/members/${id}`)).status(),
    ).toBe(204);
    await receipt(
      'v1',
      5,
      'rollback',
      library,
      '--expect',
      'v2',
      '--generation',
      '4',
      '--request-id',
      'rollback-revoked',
    );
    await pilot.stop();
    await pilot.start();
    const calls = [inputs.embedding, inputs.rerank.length, inputs.model.length];
    const rejected = [
      await page.request.post(`${url}/api/investigations`, {
        data: { request_id: 'revoked-new', query: question, library_id: library },
      }),
      await page.request.get(`${published}/citations/1`),
      await page.request.post(`${oldPath}/resume`, {
        data: { request_id: 'revoked-resume', version: saved.version },
      }),
    ];
    expect(rejected.map((response) => response.status())).toEqual([403, 403, 403]);
    expect([inputs.embedding, inputs.rerank.length, inputs.model.length]).toEqual(calls);
    const { events } = await (
      await admin.get(`${url}/api/admin/audit`, {
        params: { library_id: library, resource_type: 'library_release' },
      })
    ).json();
    expect(
      events
        .filter((event: { action: string }) => event.action !== 'library.prepare')
        .map((event: { action: string; resource_id: string; request_id: string }) => [
          event.action,
          event.resource_id,
          event.request_id,
        ]),
    ).toEqual([
      ['library.rollback', 'v1', 'rollback-revoked'],
      ['library.activate', 'v2', 'republish-v2'],
      ['library.rollback', 'v1', 'kill-rollback'],
      ['library.activate', 'v2', winner],
      ['library.register', 'v1', 'initial-team-handbook'],
    ]);
    console.log(JSON.stringify(report));
  } finally {
    await a.close();
    await pilot.dispose();
  }
});
