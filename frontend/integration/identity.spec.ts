import { expect, test, type APIRequestContext, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { backend, testPython } from './backend';
import {
  chooseHandbook,
  pilotPassword as password,
  sharedPilot,
  signIn,
  startInvestigation,
  unknownQuestion,
} from './shared-pilot';

const question = '星桥的备份制度是什么？';
const clause = '琥珀-713';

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

test('administrator can share a library, restrict it and replace its members', async ({
  page,
  request: reader,
}) => {
  const { url, start, stop } = backend(
    reader,
    'scripts/serve_identity_demo.py',
    ['--schema', `zhrag_demo_${randomUUID().replaceAll('-', '')}`],
    8015,
  );
  try {
    await start();
    await page.goto(url + '/');
    await signIn(page, 'pilot-admin');
    const login = await reader.post(url + '/api/session/login', {
      data: { username: 'pilot-a', password },
    });
    expect(login.status()).toBe(200);
    const search = async () =>
      (
        await reader.post(url + '/api/search', {
          data: { query: question, library_id: 'team-handbook' },
        })
      ).status();
    expect(await search()).toBe(403);
    const open = page.getByRole('button', { name: '权限管理' });
    await open.click();
    const dialog = page.getByRole('dialog', { name: '知识库权限' });
    const select = dialog.getByRole('combobox');
    const save = async () => {
      await dialog.getByRole('button', { name: '保存权限' }).click();
      await expect(dialog.getByRole('status')).toHaveText('权限已保存');
    };
    await select.selectOption('team-handbook');
    await expect(dialog.getByRole('checkbox', { name: /pilot-b/ })).toBeChecked();
    await dialog.getByRole('radio', { name: '所有用户' }).check();
    await save();
    expect(await search()).toBe(200);
    await dialog.getByRole('radio', { name: '仅限成员' }).check();
    await save();
    expect(await search()).toBe(403);
    await dialog.getByRole('checkbox', { name: /pilot-b/ }).uncheck();
    await dialog.getByRole('searchbox').fill('pilot-a');
    await dialog.getByRole('checkbox', { name: /pilot-a / }).check();
    await save();
    expect(await search()).toBe(200);
    await page.keyboard.press('Escape');
    await open.click();
    await select.selectOption('team-handbook');
    await expect(dialog.getByRole('checkbox', { name: /pilot-a / })).toBeChecked();
    await expect(dialog.getByRole('checkbox', { name: /pilot-b/ })).not.toBeChecked();
  } finally {
    await stop();
  }
});

test('cross-library search shows excerpts before synthesis and clears revoked evidence', async ({
  page,
  request: admin,
}) => {
  const { url, start, stop } = backend(
    admin,
    'scripts/serve_identity_demo.py',
    ['--schema', `zhrag_demo_${randomUUID().replaceAll('-', '')}`],
    8015,
  );
  try {
    await start();
    await page.goto(`${url}/`);
    await signIn(page, 'pilot-b');
    await page.getByRole('button', { name: '快速问答', exact: true }).click();
    await page.getByRole('button', { name: '跨库搜索' }).click();
    await expect(page.getByRole('heading', { name: '跨库搜索' })).toBeVisible();
    await expect(page.getByRole('checkbox', { name: '全员资料库' })).toBeChecked();
    await expect(page.getByRole('checkbox', { name: '团队手册库' })).toBeChecked();

    const api = `${url}/api/cross-library-searches`;
    const answerCalls: string[] = [];
    page.on('request', (request) => {
      if (request.url().startsWith(api) && request.url().endsWith('/answer')) {
        answerCalls.push(request.url());
      }
    });
    await page.getByRole('searchbox', { name: '搜索词' }).fill(question);
    await page.getByRole('button', { name: '搜索原文' }).click();
    await expect(page.getByRole('heading', { name: '原文命中（2）' })).toBeVisible();
    const results = page.getByRole('region', { name: '原文命中（2）' });
    const handbook = results.getByRole('listitem').filter({ hasText: '团队手册库' });
    await expect(handbook).toContainText('星桥团队备份制度');
    await expect(handbook).toContainText(clause);
    expect(answerCalls).toHaveLength(0);

    await page.getByRole('button', { name: '生成综合回答' }).click();
    const answer = page.getByRole('region', { name: '综合回答' });
    await expect(answer).toContainText(clause);
    await expect(results.getByRole('listitem')).toHaveCount(2);
    expect(answerCalls).toHaveLength(1);
    const citation = answer.getByRole('button', { name: '查看跨库引用 2' });
    await citation.click();
    await expect(page.getByRole('dialog')).toContainText(clause);
    await page.keyboard.press('Escape');

    expect(
      (
        await admin.post(`${url}/api/session/login`, {
          data: { username: 'pilot-admin', password },
        })
      ).status(),
    ).toBe(200);
    const access = await (await admin.get(`${url}/api/admin/access`)).json();
    const subject = access.users.find((row: { username: string }) => row.username === 'pilot-b');
    // Keep the session list stale until the citation endpoint has a chance to check authorization.
    await page.route(`${url}/api/session`, (route) => route.abort());
    const revoke = await admin.delete(
      `${url}/api/admin/libraries/team-handbook/members/${subject.id}`,
    );
    expect(revoke.status()).toBe(204);
    const denied = page.waitForResponse(answerCalls[0].replace('/answer', '/hits/2'));
    await citation.click();
    expect((await denied).status()).toBe(403);
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(page.getByText(clause, { exact: false })).toHaveCount(0);
  } finally {
    await stop();
  }
});

test('quick answers retry a lost response and check access on every citation opening', async ({
  page,
  request: admin,
}) => {
  const id = randomUUID().replaceAll('-', '');
  const { url, start, stop } = backend(
    admin,
    'scripts/serve_identity_demo.py',
    ['--schema', `zhrag_demo_${id}`],
    8015,
  );
  try {
    await start();
    await page.goto(`${url}/`);
    await signIn(page, 'pilot-b');
    await page.getByRole('button', { name: '快速问答', exact: true }).click();
    await chooseHandbook(page);
    const api = `${url}/api/quick-answers`;
    let savedTurn: string;
    let submission: unknown;
    await page.route(
      api,
      async (route) => {
        submission = route.request().postDataJSON();
        const saved = await route.fetch();
        expect(saved.status()).toBe(200);
        savedTurn = (await saved.json()).turn_id;
        await route.abort();
      },
      { times: 1 },
    );
    await page.getByRole('textbox', { name: '问答问题' }).fill(question);
    const send = page.getByRole('button', { name: '发送问题' });
    await send.click();
    await expect(page.getByRole('alert')).toHaveText('暂时无法回答，请重试。');
    expect(submission).toMatchObject({
      library_id: 'team-handbook',
      request_id: expect.any(String),
    });
    const sent = page.waitForResponse(api);
    await send.click();
    const replay = await sent;
    expect(replay.status()).toBe(200);
    expect(replay.request().postDataJSON()).toEqual(submission);
    expect((await replay.json()).turn_id).toBe(savedTurn!);
    const turn = page.getByRole('article', { name: question });
    await expect(turn).toHaveCount(1);
    const citation = turn.getByRole('button', { name: '查看引用 1' });
    const citationApi = `${api}/${savedTurn!}/citations/1`;
    const dialog = page.getByRole('dialog');
    const read = page.waitForResponse(citationApi);
    await citation.click();
    expect((await read).status()).toBe(200);
    await expect(dialog).toContainText(clause);
    await page.keyboard.press('Escape');

    await page.route(citationApi, (route) => route.abort(), { times: 1 });
    await citation.click();
    await expect(dialog.getByRole('alert')).toHaveText('暂时无法读取引用，请关闭后重试。');
    await expect(dialog).not.toContainText(clause);
    await page.keyboard.press('Escape');

    const login = await admin.post(`${url}/api/session/login`, {
      data: { username: 'pilot-admin', password },
    });
    expect(login.status()).toBe(200);
    const access = await (await admin.get(`${url}/api/admin/access`)).json();
    const subject = access.users.find((row: { username: string }) => row.username === 'pilot-b');
    // Keep the browser's session snapshot stale until after the citation request.
    await page.route(`${url}/api/session`, (route) => route.abort());
    const revoked = await admin.delete(
      `${url}/api/admin/libraries/team-handbook/members/${subject.id}`,
    );
    expect(revoked.status()).toBe(204);
    const denied = page.waitForResponse(citationApi);
    await citation.click();
    expect((await denied).status()).toBe(403);
    await expect(dialog).toHaveCount(0);
    await expect(page.locator('.quick-response')).toHaveCount(0);
  } finally {
    await stop();
  }
});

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
    await expect(page.getByRole('heading', { name: '登录 RAG 工作台' })).toBeVisible();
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
    await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('所有知识库');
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
    await expect(page.locator('.clarification-preview')).toContainText('资料涉及本次演练');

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
    await expect(
      page.locator('.clarification-preview, .supplement-history, .investigation-controls textarea'),
    ).toHaveCount(0);
    await expect(page.getByRole('combobox', { name: '知识库' })).toContainText('所有知识库');
    await page.getByRole('combobox', { name: '知识库' }).click();
    await expect(page.getByRole('option', { name: '团队手册库' })).toHaveCount(0);
    await page.keyboard.press('Escape');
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
      await expect(page.locator('.session-user:visible')).toHaveText('pilot-b');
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
    await expect(a.locator('.session-user:visible')).toHaveText('pilot-a');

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

test('admin imports, lists, removes and rolls back published documents in the workbench', async ({
  browser,
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    false,
    true,
  );
  const { url, inputs } = pilot;
  const guest = await browser.newPage({ ignoreHTTPSErrors: true });
  const reader = await browser.newPage({ ignoreHTTPSErrors: true });
  const handbook = '/api/admin/imports/team-handbook';
  const first = '玄鹭灯塔旧方案代号为煤晶-426。';
  const second = '玄鹭灯塔新方案代号为碧砂-938。';
  const retained = '余弦车间的通风检查安排在每月第二个工作日。';
  const publicText = '雨港展馆每周一闭馆维护。';
  const filename = '玄鹭灯塔.txt';
  const draftPath = (library = handbook) => library + '/import-' + randomUUID().replaceAll('-', '');
  const file = (name: string, text: string) => ({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from(text, 'utf8'),
  });
  const draft = (generation: number, name: string, text: string) => ({
    base_generation: generation,
    files: [{ name, text }],
  });
  const adminPost = (path: string, data?: object) =>
    page.request.post(url + path, data ? { data } : undefined);
  const search = (user: Page, library: string, query = '玄鹭灯塔方案代号') =>
    user.request.post(url + '/api/search', { data: { library_id: library, query } });
  const dialog = page.getByRole('main', { name: '资料管理' });
  const inventory = dialog.getByRole('region', { name: '已发布资料' });

  async function chooseImportTarget() {
    await page.getByRole('button', { name: '资料管理' }).click();
    await dialog.getByRole('combobox', { name: '切换知识库' }).click();
    await page.getByRole('option', { name: '团队手册库' }).click();
  }

  async function prepare(files: ReturnType<typeof file>[]) {
    await dialog.getByRole('button', { name: '上传资料' }).click();
    await dialog.getByLabel('选择文件').setInputFiles(files);
    const response = page.waitForResponse(
      (res) => res.url().includes(handbook + '/import-') && res.request().method() === 'POST',
    );
    await dialog.getByRole('button', { name: '准备导入', exact: true }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(201);
    return result.json();
  }

  async function publish(version: string) {
    const response = page.waitForResponse(url + handbook + '/' + version + '/publish');
    await dialog.getByRole('button', { name: '确认发布' }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(200);
    await expect(dialog.getByText('已发布 ' + version + '。')).toBeVisible();
    await expect(inventory.getByText('当前版本 ' + version)).toBeVisible();
    return result.json();
  }

  async function remove(...names: string[]) {
    await inventory.getByRole('button', { name: '选择文档', exact: true }).click();
    for (const name of names) await inventory.getByRole('checkbox', { name, exact: true }).check();
    const response = page.waitForResponse(
      (res) => res.url().startsWith(url + handbook + '/import-') && res.url().endsWith('/remove'),
    );
    await inventory.getByRole('button', { name: '准备移除' }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(201);
    return result.json();
  }

  async function rollback(from: string, target: string) {
    await dialog.getByRole('button', { name: '预览回滚' }).click();
    const preview = dialog.getByRole('region', { name: '回滚预览' });
    await expect(preview).toContainText(`当前版本 ${from}，将切回 ${target}。`);
    const response = page.waitForResponse(url + handbook + '/rollback');
    await preview.getByRole('button', { name: '确认回滚' }).click();
    const result = await response;
    expect(result.status(), await result.text()).toBe(200);
    await expect(inventory.getByText('当前版本 ' + target)).toBeVisible();
    return { body: result.request().postDataJSON(), receipt: await result.json() };
  }

  try {
    await pilot.startManaged();
    const anonymous = await request.get(url + handbook);
    expect(anonymous.status()).toBe(401);
    await Promise.all([page, guest, reader].map((tab) => tab.goto(url + '/workbench/')));
    await signIn(page, 'pilot-admin');
    await signIn(guest, 'pilot-a');
    await signIn(reader, 'pilot-b');
    await expect(guest.getByRole('button', { name: '资料管理' })).toHaveCount(0);
    expect((await guest.request.get(url + handbook)).status()).toBe(403);
    for (const path of [
      draftPath() + '/remove',
      draftPath() + '/publish',
      handbook + '/rollback',
    ]) {
      expect((await guest.request.post(url + path, { data: { invalid: true } })).status()).toBe(
        403,
      );
    }
    expect(
      (await guest.request.post(url + draftPath(), { data: { invalid: true } })).status(),
    ).toBe(403);
    expect((await search(reader, 'team-handbook')).status()).toBe(409);

    const bad = await adminPost(draftPath(), draft(0, '标本.pdf', retained));
    expect(bad.status()).toBe(422);
    expect(await bad.json()).toMatchObject({ code: 'unsupported_file' });
    const large = await adminPost(draftPath(), draft(0, '太长.txt', 'x'.repeat(128 * 1024 + 1)));
    expect(large.status()).toBe(413);
    expect(inputs.embedding).toBe(0);

    const publicPath = draftPath('/api/admin/imports/all-staff');
    const publicDraft = await adminPost(publicPath, draft(0, '开放时间.md', publicText));
    expect(publicDraft.status(), await publicDraft.text()).toBe(201);
    expect((await adminPost(publicPath + '/publish')).status()).toBe(200);

    await chooseImportTarget();
    await expect(dialog.getByText('当前版本 尚未发布')).toBeVisible();
    const v1 = await prepare([file(filename, first), file('通风排班.md', retained)]);
    await expect(dialog.getByRole('region', { name: '导入预览' })).toContainText(filename);
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('0 → 2 份');
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('0 → 2 段');
    await dialog.getByRole('button', { name: '返回上传' }).click();
    await dialog.getByRole('button', { name: '返回资料库' }).click();
    await expect(inventory.getByText('暂无已发布资料。')).toBeVisible();
    expect((await search(reader, 'team-handbook')).status()).toBe(409);

    await pilot.stop();
    await pilot.start();
    await page.reload();
    await chooseImportTarget();
    await dialog.getByRole('button', { name: /待发布草稿/ }).click();
    await expect(dialog.getByRole('region', { name: '导入预览' })).toContainText(filename);
    await publish(v1.version);
    for (const name of [filename, '通风排班.md']) {
      await expect(inventory.getByRole('listitem').filter({ hasText: name })).toContainText('1 段');
    }
    expect(await (await adminPost(handbook + '/' + v1.version + '/publish')).json()).toMatchObject({
      version: v1.version,
      generation: 1,
    });

    await chooseHandbook(reader);
    const old = await startInvestigation(reader, '玄鹭灯塔方案代号是什么？');
    expect(old.library_release).toBe(v1.version);
    await expect(reader.locator('.answer-body')).toContainText('煤晶-426');

    const embedCount = inputs.embedding;
    const replayPath = handbook + '/' + v1.version;
    const replay = await adminPost(replayPath, {
      base_generation: 0,
      files: [
        { name: '通风排班.md', text: retained },
        { name: filename, text: first },
      ],
    });
    expect(replay.status()).toBe(201);
    expect(await replay.json()).toEqual(v1);
    expect(inputs.embedding).toBe(embedCount);

    const v2 = await prepare([file(filename, second)]);
    const embeddingInputs = inputs.embeddingText.slice(embedCount).flat();
    expect(embeddingInputs).toHaveLength(1);
    expect(embeddingInputs[0]).toContain(second);
    expect(embeddingInputs[0]).not.toContain(retained);
    await expect(dialog.getByRole('region', { name: '导入预览' })).toContainText('更新');
    expect(await (await search(reader, 'team-handbook')).text()).toContain('煤晶-426');
    const competing = draftPath();
    expect((await adminPost(competing, draft(1, '排练通知.md', retained))).status()).toBe(201);
    await publish(v2.version);
    const stale = await adminPost(competing + '/publish');
    expect(stale.status()).toBe(409);
    expect(await stale.json()).toMatchObject({ code: 'stale_library_release' });

    const current = await startInvestigation(reader, '玄鹭灯塔方案代号是什么？');
    expect(current.library_release).toBe(v2.version);
    await expect(reader.locator('.answer-body')).toContainText('碧砂-938');
    const evidence = await reader.request.get(
      url + '/api/investigations/' + old.run_id + '/citations/1',
    );
    expect(await evidence.text()).toContain('煤晶-426');
    const passages = await (await search(reader, 'team-handbook', '余弦车间的通风检查')).text();
    expect(passages).toContain(retained);
    expect(passages).toContain(second);
    expect(passages).not.toContain(first);

    expect((await search(guest, 'team-handbook')).status()).toBe(403);
    const calls = { rerank: inputs.rerank.length, model: inputs.model.length };
    await startInvestigation(guest, '雨港展馆何时维护？');
    await expect(guest.locator('.answer-body')).toContainText(publicText);
    for (const samples of [inputs.rerank.slice(calls.rerank), inputs.model.slice(calls.model)]) {
      expect(samples.length).toBeGreaterThan(0);
      expect(samples.join('')).not.toMatch(/煤晶-426|碧砂-938|余弦车间/);
    }
    const removalStart = inputs.embedding;
    const removed = await remove(filename);
    expect(inputs.embedding).toBe(removalStart);
    const preview = dialog.getByRole('region', { name: '移除预览' });
    await expect(preview).toContainText(filename);
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('2 → 1 份');
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('2 → 1 段');
    await dialog.getByRole('button', { name: '返回资料库' }).click();
    await expect(inventory.getByText(filename, { exact: true })).toBeVisible();
    expect(await (await search(reader, 'team-handbook')).text()).toContain(second);
    await page.reload();
    await chooseImportTarget();
    await dialog.getByRole('button', { name: /待发布草稿/ }).click();
    await expect(preview).toContainText(filename);
    const removedReceipt = await publish(removed.version);
    expect(removedReceipt).toEqual({
      version: removed.version,
      previous_version: v2.version,
      generation: 3,
    });
    expect(await (await adminPost(handbook + '/' + removed.version + '/publish')).json()).toEqual(
      removedReceipt,
    );
    await expect(inventory.getByText(filename, { exact: true })).toHaveCount(0);
    const historicalCitation = reader.waitForResponse(
      url + '/api/investigations/' + current.run_id + '/citations/1',
    );
    await reader.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
    expect(await (await historicalCitation).text()).toContain(second);
    const staleRollback = await adminPost(handbook + '/rollback', {
      version: v2.version,
      previous_version: v1.version,
      generation: 2,
      request_id: 'rollback-' + randomUUID().replaceAll('-', ''),
    });
    expect(staleRollback.status()).toBe(409);
    expect(await staleRollback.json()).toMatchObject({ code: 'stale_library_release' });

    const activePassages = await (await search(reader, 'team-handbook')).text();
    expect(activePassages).toContain(retained);
    expect(activePassages).not.toContain(second);
    const afterRemoval = await startInvestigation(reader, '玄鹭灯塔方案代号是什么？');
    expect(afterRemoval.library_release).toBe(removed.version);
    await expect(reader.locator('.answer-body')).toContainText(retained);
    await expect(reader.locator('.answer-body')).not.toContainText(second);
    const afterRollback = await rollback(removed.version, v2.version);
    expect(afterRollback.receipt).toEqual({
      version: v2.version,
      previous_version: removed.version,
      generation: 4,
    });
    const recovered = await startInvestigation(reader, '玄鹭灯塔方案代号是什么？');
    expect(recovered.library_release).toBe(v2.version);
    await expect(reader.locator('.answer-body')).toContainText(second);

    const emptyStart = inputs.embedding;
    const empty = await remove(filename, '通风排班.md');
    expect(inputs.embedding).toBe(emptyStart);
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('2 → 0 份');
    await expect(dialog.getByRole('region', { name: '发布检查器' })).toContainText('2 → 0 段');
    await publish(empty.version);
    await pilot.stop();
    await pilot.start();
    await page.reload();
    await chooseImportTarget();
    await expect(inventory.getByText('当前版本 ' + empty.version)).toBeVisible();
    await expect(inventory.getByText('暂无已发布资料。')).toBeVisible();
    const noCalls = { embedding: inputs.embedding, rerank: inputs.rerank.length };
    const emptySearch = await search(reader, 'team-handbook');
    expect(emptySearch.status(), await emptySearch.text()).toBe(200);
    expect(await emptySearch.json()).toMatchObject({ passages: [] });
    expect({ embedding: inputs.embedding, rerank: inputs.rerank.length }).toEqual(noCalls);
    expect(await (await adminPost(handbook + '/rollback', afterRollback.body)).json()).toEqual(
      afterRollback.receipt,
    );
    expect(
      (
        await adminPost(handbook + '/rollback', {
          ...afterRollback.body,
          previous_version: v1.version,
        })
      ).status(),
    ).toBe(409);

    const fromEmpty = await rollback(empty.version, v2.version);
    expect(await (await search(reader, 'team-handbook')).text()).toContain(second);
    await rollback(v2.version, empty.version);
    const reimported = await prepare([file(filename, first)]);
    await publish(reimported.version);
    expect(await (await search(reader, 'team-handbook')).text()).toContain(first);
    const db = await pilot.webReleaseState();
    expect(db.current).toEqual({
      version: reimported.version,
      previous_version: empty.version,
      generation: 8,
    });
    expect(db.commands).toEqual(
      [
        [v1.version, null, 'library.register', `${v1.version}-publish`],
        [v2.version, v1.version, 'library.activate', `${v2.version}-publish`],
        [removed.version, v2.version, 'library.activate', `${removed.version}-publish`],
        [v2.version, removed.version, 'library.rollback', afterRollback.body.request_id],
        [empty.version, v2.version, 'library.activate', `${empty.version}-publish`],
        [v2.version, empty.version, 'library.rollback', fromEmpty.body.request_id],
        [empty.version, v2.version, 'library.rollback', expect.stringMatching(/^rollback-/)],
        [reimported.version, empty.version, 'library.activate', `${reimported.version}-publish`],
      ].map(([version, previous_version, action, request_id], index) => ({
        request_id,
        version,
        previous_version,
        generation: index + 1,
        action,
        resource_id: version,
        result: 'success',
      })),
    );
  } finally {
    await Promise.all([reader.close(), guest.close()]);
    await pilot.dispose();
  }
});

test('admin resumes and publishes two directory sources with the same filename', async ({
  browser,
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    false,
    true,
    true,
  );
  const reader = await browser.newPage({ ignoreHTTPSErrors: true });
  const admin = '/api/admin/imports/team-handbook';
  const intake = '/api/admin/directory-ingestion/team-handbook';
  const dialog = page.getByRole('main', { name: '资料管理' });
  const section = dialog.getByRole('region', { name: '目录导入' });
  const batchPanel = dialog.getByRole('region', { name: '目录批次' });
  const inventory = dialog.getByRole('region', { name: '已发布资料' });
  const first = info.outputPath('北岸');
  const second = info.outputPath('南岸');
  const firstText = '# 北岸\n北岸的合成校验代号是蓝桦-127。';
  const nextText = '# 北岸\n北岸的合成校验代号改为春杉-174。';
  const secondText = '# 南岸\n南岸的合成校验代号是紫柳-323。';
  const filename = '制度.md';
  const input = section.locator('input[type=file]');

  async function openIntake() {
    await page.getByRole('button', { name: '资料管理' }).click();
    await dialog.getByRole('combobox', { name: '切换知识库' }).click();
    await page.getByRole('option', { name: '团队手册库' }).click();
    await openUpload();
  }

  async function openUpload() {
    await dialog.getByRole('button', { name: '上传资料' }).click();
    await expect(dialog.getByLabel('目录来源')).toBeVisible();
  }

  async function prepare() {
    const received = page.waitForResponse(
      (response) => response.url().includes(intake) && response.url().endsWith('/prepare'),
    );
    await batchPanel.getByRole('button', { name: '准备发布', exact: true }).click();
    const response = await received;
    expect(response.status(), await response.text()).toBe(201);
    return response.json();
  }

  async function publish(version: string) {
    const received = page.waitForResponse(pilot.url + admin + '/' + version + '/publish');
    await dialog.getByRole('button', { name: '确认发布' }).click();
    const response = await received;
    expect(response.status(), await response.text()).toBe(200);
    await expect(inventory.getByText('当前版本 ' + version)).toBeVisible();
  }

  try {
    await Promise.all([first, second].map((folder) => mkdir(folder, { recursive: true })));
    await writeFile(path.join(first, filename), firstText, 'utf8');
    await writeFile(path.join(second, filename), secondText, 'utf8');
    await pilot.startManaged();
    expect((await request.get(pilot.url + intake)).status()).toBe(401);
    await page.goto(pilot.url + '/workbench/');
    await signIn(page, 'pilot-admin');
    await reader.goto(pilot.url + '/workbench/');
    await signIn(reader, 'pilot-b');
    expect((await reader.request.get(pilot.url + intake)).status()).toBe(403);
    await openIntake();

    await page.route('**/directory-ingestion/**/files/0', (route) => route.abort(), { times: 1 });
    await input.setInputFiles(first);
    await section.getByRole('button', { name: '上传并解析' }).click();
    await expect(batchPanel.getByText('待上传', { exact: true })).toBeVisible();

    await pilot.stop();
    await pilot.start();
    await page.reload();
    await openIntake();
    await dialog.getByRole('button', { name: '查看目录批次' }).click();
    await batchPanel.getByRole('button', { name: '继续上传' }).click();
    await input.setInputFiles(first);
    await section.getByRole('button', { name: '补传待上传文件' }).click();
    await expect(batchPanel.getByText('排队中', { exact: true })).toBeVisible();
    await pilot.processDirectoryQueue();
    await dialog.getByRole('button', { name: '查看解析文本' }).click();
    await expect(dialog.getByRole('region', { name: '解析文本' })).toContainText('蓝桦-127');
    const original = await dialog.getByRole('link', { name: '下载原件' }).getAttribute('href');
    expect(await (await page.request.get(pilot.url + original)).text()).toBe(firstText);
    expect((await request.get(pilot.url + original)).status()).toBe(401);
    expect((await reader.request.get(pilot.url + original)).status()).toBe(403);
    const v1 = await prepare();
    await publish(v1.version);

    await openUpload();
    await dialog.getByLabel('目录来源').selectOption('');
    await input.setInputFiles(second);
    await section.getByRole('button', { name: '上传并解析' }).click();
    await expect(batchPanel.getByText('排队中', { exact: true })).toBeVisible();
    await pilot.processDirectoryQueue();
    const v2 = await prepare();
    expect(v2.summary.files).toEqual([{ name: '南岸/制度.md', action: 'added', chunks: 1 }]);
    await publish(v2.version);
    await expect(inventory.getByText('北岸/制度.md', { exact: true })).toBeVisible();
    await expect(inventory.getByText('南岸/制度.md', { exact: true })).toBeVisible();

    await writeFile(path.join(first, filename), nextText, 'utf8');
    await openUpload();
    await dialog.getByLabel('目录来源').selectOption({ label: '北岸' });
    await input.setInputFiles(first);
    await section.getByRole('button', { name: '上传并解析' }).click();
    await expect(batchPanel.getByText('排队中', { exact: true })).toBeVisible();
    await pilot.processDirectoryQueue();
    const v3 = await prepare();
    expect(v3.summary.files).toEqual([{ name: '北岸/制度.md', action: 'updated', chunks: 1 }]);

    const legacy = 'import-' + randomUUID().replaceAll('-', '');
    const legacyDraft = await page.request.post(pilot.url + admin + '/' + legacy, {
      data: {
        base_generation: 2,
        files: [{ name: '制度.md', text: '平行保留的旧入口合成资料。' }],
      },
    });
    expect(legacyDraft.status(), await legacyDraft.text()).toBe(201);
    await publish(v3.version);
    const stale = await page.request.post(pilot.url + admin + '/' + legacy + '/publish');
    expect(stale.status()).toBe(409);
    expect(await stale.json()).toMatchObject({ code: 'stale_library_release' });
    await expect(inventory.getByText('南岸/制度.md', { exact: true })).toBeVisible();
    await dialog.getByRole('button', { name: '预览回滚' }).click();
    await dialog.getByRole('button', { name: '确认回滚' }).click();
    await expect(inventory.getByText('当前版本 ' + v2.version)).toBeVisible();
    await expect(inventory.getByText('北岸/制度.md', { exact: true })).toBeVisible();
    const search = await reader.request.post(pilot.url + '/api/search', {
      data: { library_id: 'team-handbook', query: '北岸 南岸 合成校验代号' },
    });
    expect(search.status(), await search.text()).toBe(200);
    expect(await search.text()).toContain('蓝桦-127');
    expect(await search.text()).toContain('紫柳-323');
    expect(await search.text()).not.toContain('春杉-174');
  } finally {
    await reader.close();
    await pilot.dispose();
  }
});

test('workbook feedback corrections publish new evidence and preserve past originals', async ({
  browser,
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    false,
    true,
    true,
  );
  const reader = await browser.newPage({ ignoreHTTPSErrors: true });
  const library = 'team-handbook';
  const intake = '/api/admin/directory-ingestion/' + library;
  const imports = '/api/admin/imports/' + library;
  const file = info.outputPath('差旅.xlsx');
  const source = randomUUID().replaceAll('-', '');
  const workbook = [
    'import sys',
    'from openpyxl import Workbook',
    'book = Workbook()',
    'sheet = book.active',
    'sheet.title = "差旅标准"',
    'sheet.append(["地区", "报销限额（元）"])',
    'sheet.append(["北岸", int(sys.argv[2])])',
    'book.save(sys.argv[1])',
  ].join('\n');

  async function publish(amount: number, generation: number) {
    execFileSync(testPython, ['-c', workbook, file, String(amount)], {
      windowsHide: true,
    });
    const raw = await readFile(file);
    const batch = intake + '/batches/' + randomUUID().replaceAll('-', '');
    const registered = await page.request.post(pilot.url + batch, {
      data: { source_id: source, files: [{ path: '差旅.xlsx', size: raw.length }] },
    });
    expect(registered.status(), await registered.text()).toBe(204);
    const uploaded = await page.request.put(pilot.url + batch + '/files/0', {
      headers: { 'Content-Type': 'application/octet-stream' },
      data: raw,
    });
    expect(uploaded.status()).toBe(204);
    await pilot.processDirectoryQueue();
    const review = await page.request.get(pilot.url + batch + '/files/0/review');
    expect(await review.text()).toContain('差旅标准!A2:B2');
    const prepared = await page.request.post(pilot.url + batch + '/prepare', {
      data: { base_generation: generation },
    });
    expect(prepared.status(), await prepared.text()).toBe(201);
    const { version, summary } = await prepared.json();
    expect(
      (await page.request.post(pilot.url + imports + '/' + version + '/publish')).status(),
    ).toBe(200);
    return { raw, version, files: summary.files };
  }

  try {
    await pilot.startManaged();
    await page.goto(pilot.url + '/workbench/');
    await signIn(page, 'pilot-admin');
    await reader.goto(pilot.url + '/workbench/');
    await signIn(reader, 'pilot-b');
    expect(
      (
        await page.request.post(pilot.url + intake + '/sources/' + source, {
          data: { name: '北岸差旅' },
        })
      ).status(),
    ).toBe(204);
    const first = await publish(528, 0);
    await chooseHandbook(reader);
    const answered = await startInvestigation(reader, '北岸报销限额是多少元？');
    await expect(reader.locator('.answer-body')).toContainText('528');
    const launch = reader.waitForEvent('popup');
    await reader.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
    await reader.getByRole('link', { name: '打开版本原件' }).click();
    const view = await launch;
    await expect(view.locator('section.selected')).toContainText('差旅标准!A2:B2');
    await expect(view.locator('section.selected')).toContainText('528');
    await expect(view.locator('main')).toContainText(first.version);
    const original = view.url().replace(/\/document$/, '/original');
    const correctionPath = pilot.url + imports + '/corrections';
    const question = '北岸报销限额是多少元？';
    const ask = async () => {
      const response = await reader.request.post(pilot.url + '/api/quick-answers', {
        data: { library_id: library, query: question },
      });
      expect(response.status(), await response.text()).toBe(200);
      return response.json();
    };
    const report = async (turn: string) => {
      const response = await reader.request.put(
        pilot.url + '/api/quick-answers/' + turn + '/feedback',
        {
          data: { reason: 'incorrect_answer' },
        },
      );
      expect(response.status()).toBe(204);
    };
    const oldAnswer = await ask();
    await report(oldAnswer.turn_id);
    const { users: initialUsers } = await (
      await page.request.get(pilot.url + '/api/admin/access')
    ).json();
    const maintainer = initialUsers.find(
      (user: { username: string }) => user.username === 'pilot-admin',
    );
    const membership = pilot.url + '/api/admin/libraries/' + library + '/members/' + maintainer.id;
    expect((await page.request.get(correctionPath)).status()).toBe(403);
    expect((await reader.request.get(correctionPath + '/' + oldAnswer.turn_id)).status()).toBe(403);
    expect((await page.request.put(membership)).status()).toBe(204);
    expect(
      (
        await page.request.get(
          pilot.url + '/api/admin/imports/all-staff/corrections/' + oldAnswer.turn_id,
        )
      ).status(),
    ).toBe(404);
    await page.reload();
    await chooseHandbook(page);
    await page.getByRole('button', { name: '资料管理' }).click();
    await page.getByRole('button', { name: '问答纠错' }).click();
    await page.getByRole('button', { name: new RegExp(question) }).click();
    const detail = page.getByRole('region', { name: '核对与处理' });
    await expect(detail).toHaveCount(1);
    await expect(detail.getByText('528', { exact: false }).first()).toBeVisible();
    const versionedView = await detail
      .getByRole('link', { name: '打开版本原件' })
      .getAttribute('href');
    expect(await (await page.request.get(pilot.url + versionedView)).text()).toContain(
      first.version,
    );
    await detail.getByLabel('处理方式').selectOption('parse');
    const editable = detail.getByRole('textbox');
    await expect(editable).toHaveValue(/528/);
    const fixedText = (await editable.inputValue()).replace('528', '629');
    await editable.fill(fixedText);
    await expect(editable).toHaveValue(fixedText);
    await expect(detail.getByRole('button', { name: '准备发布预览' })).toBeEnabled();
    await detail.getByRole('button', { name: '准备发布预览' }).click();
    await expect(page.getByRole('region', { name: '纠错内容' })).toContainText('629');
    expect((await ask()).sources[0].text).toContain('528');
    await page.getByRole('button', { name: '确认发布' }).click();
    await expect(page.getByRole('status').filter({ hasText: '已发布' })).toBeVisible();
    const corrected = await ask();
    expect(corrected.library_release).not.toBe(first.version);
    expect(corrected.sources[0].text).toContain('629');
    const correctedOriginal = pilot.url + corrected.sources[0].original_url;
    expect(await (await reader.request.get(correctedOriginal)).text()).toContain('629');
    expect(
      await (
        await reader.request.get(correctedOriginal.replace(/\/document$/, '/original'))
      ).body(),
    ).toEqual(first.raw);
    await page.getByRole('button', { name: '已处理' }).click();
    await page.getByRole('button', { name: new RegExp(question) }).click();
    await expect(
      detail.getByText(corrected.library_release, { exact: false }).last(),
    ).toBeVisible();

    await report(corrected.turn_id);
    await page.getByRole('button', { name: '待处理' }).click();
    await page.getByRole('button', { name: new RegExp(question) }).click();
    await detail.getByLabel('处理方式').selectOption('faq');
    await detail.getByLabel('FAQ 问题').fill('怎样核对北岸报销标准？');
    await detail.getByLabel('FAQ 答案').fill('北岸的标准限额为 629 元。');
    await detail.getByRole('button', { name: '准备发布预览' }).click();
    await expect(page.getByRole('region', { name: '纠错内容' })).toContainText(
      '怎样核对北岸报销标准',
    );
    await page.getByRole('button', { name: '确认发布' }).click();
    await expect(page.getByRole('status').filter({ hasText: '已发布' })).toBeVisible();
    expect(pilot.inputs.embeddingText.flat().join('\n')).toContain('北岸的标准限额为 629 元');
    const sourceReport = await ask();
    expect(sourceReport.library_release).not.toBe(corrected.library_release);
    await report(sourceReport.turn_id);
    const sourceDetail = correctionPath + '/' + sourceReport.turn_id;
    const pendingSource = await (await page.request.get(sourceDetail)).json();
    const premature = await page.request.post(sourceDetail + '/source', {
      data: { feedback_at: pendingSource.feedback_at, base_generation: 3 },
    });
    expect(premature.status()).toBe(409);
    expect(await premature.json()).toMatchObject({ code: 'correction_release_required' });
    const updated = await publish(619, 3);
    expect(updated.files).toContainEqual(
      expect.objectContaining({ action: 'removed', name: `faq-${corrected.turn_id}.md` }),
    );
    expect(
      (
        await page.request.post(sourceDetail + '/source', {
          data: { feedback_at: pendingSource.feedback_at, base_generation: 4 },
        })
      ).status(),
    ).toBe(204);
    expect(await (await page.request.get(sourceDetail)).json()).toMatchObject({
      correction_action: 'source',
      correction_version: updated.version,
    });
    const fresh = await startInvestigation(reader, '北岸报销限额是多少元？');
    expect(fresh.library_release).toBe(updated.version);
    await expect(reader.locator('.answer-body')).toContainText('619');
    await view.reload();
    await expect(view.locator('section.selected')).toContainText('528');
    expect(await (await reader.request.get(original)).body()).toEqual(first.raw);
    expect((await page.request.get(original)).status()).toBe(404);
    const { users } = await (await page.request.get(pilot.url + '/api/admin/access')).json();
    const member = users.find((user: { username: string }) => user.username === 'pilot-b');
    expect(
      (
        await page.request.delete(
          pilot.url + '/api/admin/libraries/' + library + '/members/' + member.id,
        )
      ).status(),
    ).toBe(204);
    expect((await reader.request.get(original)).status()).toBe(403);
    expect((await reader.request.get(view.url())).status()).toBe(403);
    expect(answered.library_release).toBe(first.version);
  } finally {
    await reader.close();
    await pilot.dispose();
  }
});

test('GitHub workbench captures a pinned original, publishes and isolates access', async ({
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    false,
    true,
    true,
  );
  const intake = pilot.url + '/api/admin/directory-ingestion/team-handbook';
  const imports = pilot.url + '/api/admin/imports/team-handbook';
  try {
    await pilot.startManaged();
    await page.goto(pilot.url + '/workbench/');
    await signIn(page, 'pilot-admin');
    const { users } = await (await page.request.get(pilot.url + '/api/admin/access')).json();
    const admin = users.find((item: { username: string }) => item.username === 'pilot-admin');
    expect(
      (
        await page.request.put(pilot.url + '/api/admin/libraries/team-handbook/members/' + admin.id)
      ).status(),
    ).toBe(204);
    await page.getByRole('button', { name: '资料管理' }).click();
    const dialog = page.getByRole('main', { name: '资料管理' });
    await dialog.getByRole('combobox', { name: '切换知识库' }).click();
    await page.getByRole('option', { name: '团队手册库' }).click();
    await dialog.getByRole('button', { name: '来源更新' }).click();
    await dialog.getByRole('button', { name: '连接来源' }).click();
    const github = dialog.getByRole('region', { name: 'GitHub 接入' });
    await github.getByText('连接 GitHub 仓库').click();
    await github.getByLabel('来源名称').fill('合成 GitHub');
    await github.getByLabel('安装 ID').fill('17');
    await github.getByLabel('仓库 ID').fill('44');
    await github.getByLabel('所有者').fill('fixture-owner');
    await github.getByLabel('仓库名').fill('synthetic-docs');
    await github.getByLabel('分支').fill('pilot/sync');
    await github.getByLabel('仓库内目录').fill('handbook');
    await github.getByLabel('我已核对目标库成员可访问此来源及其历史原件').check();
    const connected = page.waitForResponse((res) => res.url().startsWith(intake + '/github/'));
    await github.getByRole('button', { name: '连接只读来源' }).click();
    const connection = await connected;
    expect(connection.status()).toBe(204);
    await pilot.processGitHubQueue();
    await github.getByRole('button', { name: '查看最新差异' }).click();
    await dialog
      .getByRole('region', { name: '来源差异' })
      .getByRole('button', { name: /policy\.md/ })
      .click();
    const file = dialog.getByRole('region', { name: '文件检查器' });
    await file.getByRole('button', { name: '查看解析文本' }).click();
    await expect(file.getByRole('region', { name: '解析文本' })).toContainText('B-41');
    const review = await file
      .getByRole('link', { name: '核对原件与解析结果' })
      .getAttribute('href');
    const original = await file.getByRole('link', { name: '下载原件' }).getAttribute('href');
    const document = await page.request.get(pilot.url + review);
    expect(await document.text()).toMatch(/\/blob\/[a-f0-9]{40}\/handbook\/policy\.md/);
    expect(await (await page.request.get(pilot.url + original)).text()).toContain('B-41');
    const prepared = page.waitForResponse(
      (res) => res.url().startsWith(intake) && res.url().endsWith('/prepare'),
    );
    await dialog.getByRole('button', { name: '准备发布', exact: true }).click();
    const draft = await prepared;
    expect(draft.status(), await draft.text()).toBe(201);
    const { version } = await draft.json();
    const published = page.waitForResponse(imports + '/' + version + '/publish');
    await dialog.getByRole('button', { name: '确认发布' }).click();
    expect((await published).status()).toBe(200);
    const search = () =>
      page.request.post(pilot.url + '/api/search', {
        data: { library_id: 'team-handbook', query: 'browser capture marker B-41' },
      });
    const found = await search();
    expect(found.status()).toBe(200);
    expect(await found.text()).toContain('B-41');
    const sync = page.waitForResponse(connection.url() + '/sync');
    await dialog.getByRole('button', { name: '来源更新' }).click();
    await github.getByRole('button', { name: '立即核对' }).click();
    expect((await sync).status()).toBe(204);
    await pilot.processGitHubQueue(true);
    await expect(dialog.getByRole('alert').filter({ hasText: '知识库已隔离' })).toBeVisible();
    expect((await search()).status()).toBe(403);
    expect((await page.request.get(pilot.url + original)).status()).toBe(403);
  } finally {
    await pilot.dispose();
  }
});

test('Feishu workbench publishes Wiki and Drive after admin review and restores access after recheck', async ({
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    false,
    true,
    true,
  );
  const intake = pilot.url + '/api/admin/directory-ingestion/team-handbook';
  const imports = pilot.url + '/api/admin/imports/team-handbook';
  try {
    await pilot.startManaged();
    await page.goto(pilot.url + '/workbench/');
    await signIn(page, 'pilot-admin');
    const { users } = await (await page.request.get(pilot.url + '/api/admin/access')).json();
    const admin = users.find((item: { username: string }) => item.username === 'pilot-admin');
    expect(
      (
        await page.request.put(pilot.url + '/api/admin/libraries/team-handbook/members/' + admin.id)
      ).status(),
    ).toBe(204);
    await page.getByRole('button', { name: '资料管理' }).click();
    const dialog = page.getByRole('main', { name: '资料管理' });
    await dialog.getByRole('combobox', { name: '切换知识库' }).click();
    await page.getByRole('option', { name: '团队手册库' }).click();
    const sourceList = dialog.getByRole('region', { name: '知识来源' });
    const feishu = dialog.getByRole('region', { name: '飞书接入' });
    async function connect(name: string, kind: 'wiki' | 'drive', root: string) {
      await dialog.getByRole('button', { name: '来源更新' }).click();
      await dialog.getByRole('button', { name: '连接来源' }).click();
      await feishu.getByText('连接飞书资料').click();
      await feishu.getByLabel('来源名称').fill(name);
      await feishu.getByLabel('入口类型').selectOption(kind);
      await feishu.getByLabel('应用 ID').fill('cli_fixture');
      await feishu.getByLabel('根节点或文件夹 Token').fill(root);
      await feishu.getByLabel('租户文档域名').fill('fixture.feishu.cn');
      await feishu.getByLabel('我已核对目标库成员可访问此来源及其历史原件').check();
      const pending = page.waitForResponse((res) => res.url().startsWith(intake + '/feishu/'));
      await feishu.getByRole('button', { name: '连接只读来源' }).click();
      const response = await pending;
      expect(response.status()).toBe(204);
      await pilot.processFeishuQueue();
      await sourceList.getByRole('button', { name: new RegExp(name) }).click();
      await feishu.getByRole('button', { name: '查看最新差异' }).click();
      return response.url();
    }

    async function publish() {
      const prepared = page.waitForResponse(
        (res) => res.url().startsWith(intake) && res.url().endsWith('/prepare'),
      );
      await dialog.getByRole('button', { name: '准备发布', exact: true }).click();
      const draft = await prepared;
      expect(draft.status(), await draft.text()).toBe(201);
      const { version } = await draft.json();
      const pending = page.waitForResponse(imports + '/' + version + '/publish');
      await dialog.getByRole('button', { name: '确认发布' }).click();
      expect((await pending).status()).toBe(200);
      await expect(dialog.getByRole('button', { name: '确认发布' })).toHaveCount(0);
    }

    const wiki = await connect('合成 Wiki', 'wiki', 'wikiroot');
    const catalog = await (await page.request.get(intake)).json();
    const wikiBatch = await (
      await page.request.get(intake + '/batches/' + catalog.feishu[0].batch)
    ).json();
    const mounted = wikiBatch.files.find(
      (item: { mounts?: unknown[] }) => (item.mounts?.length ?? 0) > 1,
    );
    const diff = dialog.getByRole('region', { name: '来源差异' });
    await diff.getByRole('button').filter({ hasText: mounted.path }).click();
    await expect(dialog.getByRole('list', { name: '飞书挂载位置' })).toBeVisible();
    await expect(dialog.getByRole('list', { name: '跳过的来源资料' })).toContainText('bitable');
    await publish();
    await connect('合成云盘', 'drive', 'driveroot');
    await diff.getByRole('button').filter({ hasText: '子目录/上传.txt' }).click();
    const original = await dialog.getByRole('link', { name: '下载原件' }).getAttribute('href');
    expect(await (await page.request.get(pilot.url + original)).text()).toContain('F-47');
    await publish();

    const search = () =>
      page.request.post(pilot.url + '/api/search', {
        data: { library_id: 'team-handbook', query: 'Feishu Drive marker F-47' },
      });
    expect(await (await search()).text()).toContain('F-47');
    await dialog.getByRole('button', { name: '来源更新' }).click();
    await sourceList.getByRole('button', { name: /合成 Wiki/ }).click();
    const sync = page.waitForResponse(wiki + '/sync');
    await feishu.getByRole('button', { name: '立即核对' }).click();
    expect((await sync).status()).toBe(204);
    await pilot.processFeishuQueue(true);
    await expect(dialog.getByRole('alert').filter({ hasText: '知识库已隔离' })).toBeVisible();
    expect((await search()).status()).toBe(403);
    expect((await page.request.get(pilot.url + original)).status()).toBe(403);
    const recheck = page.waitForResponse(wiki + '/sync');
    await feishu.getByRole('button', { name: '重新核对权限' }).click();
    expect((await recheck).status()).toBe(204);
    await pilot.processFeishuQueue();
    expect((await search()).status()).toBe(403);
    const restored = page.waitForResponse(wiki + '/restore');
    page.once('dialog', (confirmation) => void confirmation.accept());
    await feishu.getByText('来源详情', { exact: true }).click();
    await feishu.getByRole('button', { name: '确认恢复访问' }).click();
    expect((await restored).status()).toBe(204);
    expect((await search()).status()).toBe(200);
  } finally {
    await pilot.dispose();
  }
});
