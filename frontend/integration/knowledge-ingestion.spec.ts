import { expect, test } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { readFile, rename } from 'node:fs/promises';
import { chooseHandbook, sharedPilot, signIn, startInvestigation } from './shared-pilot';

test('M5 joint intake pilot recovers old originals and keeps isolation across restore', async ({
  browser,
  page,
  request,
}, info) => {
  test.skip(info.project.name !== 'shared-pilot', 'requires real Milvus and PostgreSQL');
  test.setTimeout(360_000);
  const pilot = await sharedPilot(
    request,
    randomUUID().replaceAll('-', ''),
    info.outputPath('fixture'),
    true,
    true,
    true,
  );
  const reader = await browser.newPage({ ignoreHTTPSErrors: true });
  const library = 'team-handbook';
  const intake = pilot.url + '/api/admin/directory-ingestion/' + library;
  const imports = pilot.url + '/api/admin/imports/' + library;
  const admin = page.request;
  const employee = reader.request;
  const newId = () => randomUUID().replaceAll('-', '');
  const sources = { directory: newId(), github: newId(), feishu: newId() };
  const github = intake + '/github/' + sources.github;
  const feishu = intake + '/feishu/' + sources.feishu;
  const versions: string[] = [];
  const timings: { source: string; round: number; files: number; failed: number; ms: number }[] =
    [];
  const history: { url: string; marker: string; raw: Buffer }[] = [];
  const errors: Record<string, number> = {};

  async function get(url: string, client = admin) {
    const response = await client.get(url);
    expect(response.status(), url + ' ' + (await response.text())).toBe(200);
    return response.json();
  }

  async function post(url: string, data?: object, status = 204) {
    const response = await admin.post(url, { data });
    expect(response.status(), await response.text()).toBe(status);
    return status === 204 ? undefined : response.json();
  }

  async function search(marker: string, status = 200) {
    const response = await employee.post(pilot.url + '/api/search', {
      data: { library_id: library, query: marker },
    });
    expect(response.status(), await response.text()).toBe(status);
    return response.text();
  }

  async function publish(batch: string, skipFailed = false) {
    const draft = await post(
      batch + '/prepare',
      { base_generation: versions.length, skip_failed: skipFailed },
      201,
    );
    const receipt = await post(imports + '/' + draft.version + '/publish', undefined, 200);
    expect(receipt).toMatchObject({ version: draft.version, generation: versions.length + 1 });
    versions.push(draft.version);
  }

  type IntakeFile = {
    path: string;
    status: string;
    changes: string | null;
    error: string | null;
    ordinal: number;
  };

  async function review(
    source: keyof typeof sources,
    round: number,
    batch: string,
    started: number,
    pathSuffix: string,
  ) {
    const result = await get(batch);
    expect(result.source_id).toBe(sources[source]);
    const files: IntakeFile[] = result.files;
    const failed = files.filter((file) => file.status === 'failed');
    timings.push({
      source,
      round,
      files: files.length,
      failed: failed.length,
      ms: Math.round(performance.now() - started),
    });
    expect(files.every((file) => ['ready', 'failed'].includes(file.status))).toBe(true);
    for (const file of failed) {
      expect(file.error).toBe('invalid_text');
      errors[file.error!] = (errors[file.error!] ?? 0) + 1;
    }
    const file = files.find((item) => item.path.endsWith(pathSuffix));
    expect(file?.changes).toBe(round === 1 ? 'added' : 'updated');
    return batch + '/files/' + file!.ordinal + '/review';
  }

  async function readAnswer(marker: string, historical: boolean) {
    expect(await search(marker)).toContain(marker);
    const run = await startInvestigation(reader, marker);
    expect(run.library_release).toBe(versions.at(-1));
    await expect(reader.locator('.answer-body')).toContainText(marker);
    const url = pilot.url + '/api/investigations/' + run.run_id;
    const completed = await get(url, employee);
    const cited = completed.response.sources.find((source: { text: string }) =>
      source.text.includes(marker),
    );
    expect(cited).toMatchObject({ citation_id: 1 });
    if (historical) {
      const citation = url + '/citations/1';
      const opened = reader.waitForEvent('popup');
      await reader.getByRole('button', { name: '查看引用 1', exact: true }).first().click();
      await reader.getByRole('link', { name: '打开版本原件' }).click();
      const view = await opened;
      expect(view.url()).toBe(citation + '/document');
      await expect(view.locator('main')).toContainText(marker);
      await view.close();
      const original = await employee.get(citation + '/original');
      expect(original.status()).toBe(200);
      const raw = await original.body();
      expect(raw.toString('utf8')).toContain(marker);
      history.push({ url, marker, raw });
    }
  }

  async function quickAnswer(marker: string, previous?: string) {
    await reader.getByRole('button', { name: '快速问答', exact: true }).click();
    await expect(reader.getByRole('heading', { name: '快速问答' })).toBeVisible();
    await reader.getByRole('textbox', { name: '问答问题' }).fill(marker);
    const sent = reader.waitForResponse(
      (response) =>
        response.url().endsWith('/api/quick-answers') && response.request().method() === 'POST',
    );
    await reader.getByRole('button', { name: previous ? '发送追问' : '发送问题' }).click();
    const response = await sent;
    expect(response.status(), await response.text()).toBe(200);
    expect(response.request().postDataJSON().previous_turn_id).toBe(previous);
    const answer = await response.json();
    expect(answer.library_release).toBe(versions.at(-1));
    const turn = reader.getByRole('article', { name: marker, exact: true });
    await expect(turn.locator('.quick-response')).toContainText(marker);
    await turn.getByRole('button', { name: '查看引用 1' }).click();
    const popup = reader.waitForEvent('popup');
    await reader.getByRole('link', { name: '打开原文' }).click();
    const original = await popup;
    await expect(original.locator('main')).toContainText(marker);
    const documentUrl = original.url();
    await original.close();
    await reader.keyboard.press('Escape');
    await turn.getByRole('button', { name: '引用不支持' }).click();
    await expect(turn.getByRole('status')).toHaveText('反馈已保存');
    return { id: answer.turn_id as string, documentUrl };
  }

  async function upload(round: number) {
    const marker = '山岚目录凭证 D-' + (round === 1 ? '41' : '82');
    const files = [{ path: 'north/policy.md', raw: Buffer.from('# North\n' + marker) }];
    if (round === 1) {
      for (let i = 0; i < 48; i++) {
        files.push({
          path: 'notes/note-' + i + '.md',
          raw: Buffer.from('# Note\nTrial note ' + i),
        });
      }
      files.push({ path: 'invalid.txt', raw: Buffer.from([255]) });
    }
    const started = performance.now();
    const batch = intake + '/batches/' + newId();
    await post(batch, {
      source_id: sources.directory,
      files: files.map(({ path, raw }) => ({ path, size: raw.length })),
    });
    for (const [ordinal, file] of files.entries()) {
      const response = await admin.put(batch + '/files/' + ordinal, {
        data: file.raw,
        headers: { 'Content-Type': 'application/octet-stream' },
      });
      expect(response.status()).toBe(204);
    }
    await pilot.processDirectoryQueue({ parseOnly: true });
    const document = await review('directory', round, batch, started, 'north/policy.md');
    expect(await (await admin.get(document)).text()).toContain(marker);
    if (round === 1) {
      const failed = await post(batch + '/prepare', { base_generation: 0 }, 409);
      expect(failed.code).toBe('directory_batch_failed');
    }
    await publish(batch, round === 1);
    return marker;
  }

  async function capture(source: 'github' | 'feishu', round: number) {
    const started = performance.now();
    const url = source === 'github' ? github : feishu;
    const field = source === 'github' ? 'commit' : 'revision';
    if (round === 2) await post(url + '/sync');
    if (source === 'github')
      await pilot.processGitHubQueue(false, round === 1 ? 'browser' : 'm5-v2');
    else await pilot.processFeishuQueue(false, round);
    const state = (await get(intake))[source][0];
    expect(state.last_checked).toBeTruthy();
    expect(state['captured_' + field]).toMatch(/^[a-f0-9]{40,64}$/);
    expect(state['captured_' + field]).not.toBe(state['published_' + field]);
    const batch = intake + '/batches/' + state.batch;
    const document = await review(
      source,
      round,
      batch,
      started,
      source === 'github' ? 'policy.md' : '原制度.docx.json',
    );
    const marker =
      source === 'github'
        ? 'Browser capture marker B-' + (round === 1 ? '41' : '82')
        : '飞书流程标记 W-' + (40 + round);
    expect(await (await admin.get(document)).text()).toContain(marker);
    if (source === 'github' && round === 2) {
      await page.getByRole('button', { name: '资料管理' }).click();
      const dialog = page.getByRole('main', { name: '资料管理' });
      await dialog.getByRole('combobox', { name: '切换知识库' }).click();
      await page.getByRole('option', { name: '团队手册库' }).click();
      await dialog.getByRole('button', { name: '来源更新' }).click();
      await dialog
        .getByRole('region', { name: 'GitHub 接入' })
        .getByRole('button', { name: '查看最新差异' })
        .click();
      const prepare = page.waitForResponse(batch + '/prepare');
      await dialog.getByRole('button', { name: '准备发布', exact: true }).click();
      const draft = await prepare;
      expect(draft.status(), await draft.text()).toBe(201);
      const { version } = await draft.json();
      const confirm = page.waitForResponse(imports + '/' + version + '/publish');
      await dialog.getByRole('button', { name: '确认发布' }).click();
      const published = await confirm;
      expect(published.status(), await published.text()).toBe(200);
      expect(await published.json()).toMatchObject({ version, generation: versions.length + 1 });
      versions.push(version);
    } else {
      await publish(batch);
    }
    expect((await get(intake))[source][0]['published_' + field]).toBe(state['captured_' + field]);
    return marker;
  }

  function rollback(version: string, previous: string, generation: number) {
    return {
      version,
      previous_version: previous,
      generation,
      request_id: 'rollback-' + newId(),
    };
  }

  async function checkSaved(status: number) {
    for (const { url, marker, raw } of history) {
      for (const route of ['', '/citations/1', '/citations/1/document', '/citations/1/original']) {
        const response = await employee.get(url + route);
        expect(response.status(), route).toBe(status);
        if (status === 200) {
          if (route.endsWith('/original')) expect(await response.body()).toEqual(raw);
          else expect(await response.text()).toContain(marker);
        } else {
          expect(await response.text()).not.toContain(marker);
        }
      }
      if (status === 403) expect((await employee.get(url + '/events')).status()).toBe(403);
    }
    const listing = await get(pilot.url + '/api/investigations', employee);
    if (status === 403) expect(listing.runs).toHaveLength(0);
    else expect(listing.runs.length).toBeGreaterThanOrEqual(history.length);
  }

  try {
    await pilot.startManaged();
    await page.goto(pilot.url + '/workbench/');
    await signIn(page, 'pilot-admin');
    await reader.goto(pilot.url + '/workbench/');
    await signIn(reader, 'pilot-b');
    const { users } = await get(pilot.url + '/api/admin/access');
    const adminUser = users.find((user: { username: string }) => user.username === 'pilot-admin');
    const readerUser = users.find((user: { username: string }) => user.username === 'pilot-b');
    const members = pilot.url + '/api/admin/libraries/' + library + '/members/';
    expect((await admin.put(members + adminUser.id)).status()).toBe(204);
    expect((await employee.get(intake)).status()).toBe(403);
    await post(intake + '/sources/' + sources.directory, { name: 'M5 目录' });
    await post(github, {
      name: 'M5 GitHub',
      installation: 17,
      repository_id: 44,
      owner: 'fixture-owner',
      repository: 'synthetic-docs',
      branch: 'pilot/sync',
      directory: 'handbook',
      readers_confirmed: true,
    });
    await post(feishu, {
      name: 'M5 飞书',
      app_id: 'cli_fixture',
      kind: 'wiki',
      root_token: 'wikiroot',
      web_host: 'fixture.feishu.cn',
      readers_confirmed: true,
    });

    const firstDirectory = await upload(1);
    await chooseHandbook(reader);
    const crossApi = pilot.url + '/api/cross-library-searches';
    const crossSearch = await employee.post(crossApi, {
      data: { library_ids: ['all-staff', library], query: firstDirectory },
    });
    expect(crossSearch.status(), await crossSearch.text()).toBe(200);
    const { search_id: searchId, hits } = await crossSearch.json();
    const directoryHit = hits.find(
      (hit: { library_id: string; text: string }) =>
        hit.library_id === library && hit.text.includes(firstDirectory),
    );
    expect(directoryHit.library_release).toBe(versions[0]);
    const crossOriginal = `${crossApi}/${searchId}/hits/${directoryHit.id}`;
    const crossDetail = await get(crossOriginal, employee);
    expect(crossDetail.original_url).toBe(new URL(crossOriginal).pathname + '/document');
    const savedQuick = await quickAnswer(firstDirectory);
    await readAnswer(firstDirectory, true);
    await readAnswer(await capture('github', 1), true);
    const feishuFirst = await capture('feishu', 1);
    await readAnswer(feishuFirst, true);
    const secondDirectory = await upload(2);
    const currentQuick = await quickAnswer(secondDirectory, savedQuick.id);
    expect(currentQuick.id).not.toBe(savedQuick.id);
    expect(JSON.parse(pilot.inputs.rerank.at(-1)!).query).toContain(firstDirectory);
    expect(await (await employee.get(savedQuick.documentUrl)).text()).toContain(firstDirectory);
    expect((await admin.get(savedQuick.documentUrl)).status()).toBe(404);
    expect(await (await employee.get(crossOriginal + '/document')).text()).toContain(
      firstDirectory,
    );
    expect(await (await employee.get(crossOriginal + '/original')).text()).toContain(
      firstDirectory,
    );
    expect((await admin.get(crossOriginal + '/document')).status()).toBe(404);
    await readAnswer(secondDirectory, false);
    const nextGitHub = await capture('github', 2);
    await readAnswer(nextGitHub, false);
    await readAnswer(await capture('feishu', 2), false);
    expect(
      await post(imports + '/rollback', rollback(versions[5], versions[4], 6), 200),
    ).toMatchObject({ version: versions[4], generation: 7 });
    expect(await search(feishuFirst)).toContain(feishuFirst);
    await checkSaved(200);
    expect((await admin.get(history[0].url + '/citations/1/original')).status()).toBe(404);

    await post(feishu + '/sync');
    const revokedAt = performance.now();
    await pilot.processFeishuQueue(true, 2);
    const supplierCalls = () => [
      pilot.inputs.embedding,
      pilot.inputs.rerank.length,
      pilot.inputs.model.length,
    ];
    const beforeDenial = supplierCalls();
    await search(feishuFirst, 403);
    const revokeMs = Math.round(performance.now() - revokedAt);
    await checkSaved(403);
    expect((await employee.get(savedQuick.documentUrl)).status()).toBe(403);
    for (const suffix of ['', '/document', '/original']) {
      expect((await employee.get(crossOriginal + suffix)).status()).toBe(403);
    }
    const deniedRollback = await admin.post(imports + '/rollback', {
      data: rollback(versions[4], versions[5], 7),
    });
    expect(deniedRollback.status()).toBe(403);
    expect(supplierCalls()).toEqual(beforeDenial);

    await pilot.stop();
    const recoveryStarted = performance.now();
    await pilot.backupAndRestore();
    const restoreMs = Math.round(performance.now() - recoveryStarted);
    await rename(
      info.outputPath('fixture', 'directory-originals'),
      info.outputPath('source-originals-offline'),
    );
    if (!process.env.ZHRAG_PILOT_MILVUS_SOURCE_READER) {
      await rename(
        info.outputPath('fixture', 'web-import.db'),
        info.outputPath('source-vectors-offline.db'),
      );
    }
    await pilot.startRestored();
    expect((await request.get(pilot.url + '/readyz')).status()).toBe(200);
    await checkSaved(403);
    expect((await employee.get(crossOriginal + '/document')).status()).toBe(403);
    await post(feishu + '/sync');
    await pilot.processFeishuQueue(false, 2);
    await search(feishuFirst, 403);
    await post(feishu + '/restore');
    await checkSaved(200);
    expect(await (await employee.get(savedQuick.documentUrl)).text()).toContain(firstDirectory);
    expect(await (await employee.get(crossOriginal + '/document')).text()).toContain(
      firstDirectory,
    );
    expect(supplierCalls()).toEqual(beforeDenial);
    expect(await search(nextGitHub)).toContain(nextGitHub);

    expect((await admin.delete(members + readerUser.id)).status()).toBe(204);
    const beforeMemberDenial = supplierCalls();
    await search(nextGitHub, 403);
    await checkSaved(403);
    expect(supplierCalls()).toEqual(beforeMemberDenial);

    const { events } = await get(
      pilot.url + '/api/admin/audit?library_id=' + library + '&limit=200',
    );
    type Audit = { action: string; resource_id: string; actor_username: string | null };
    const action = (name: string, id: string, who: string | null = 'pilot-admin') =>
      expect(events).toContainEqual(
        expect.objectContaining({
          action: name,
          resource_id: id,
          actor_username: who,
        } satisfies Audit),
      );
    action('directory.source.create', sources.directory);
    action('github.source.create', sources.github);
    action('github.source.sync', sources.github);
    action('feishu.source.create', sources.feishu);
    action('feishu.source.sync', sources.feishu);
    action('feishu.source.access_unverified', sources.feishu, null);
    action('feishu.source.restore', sources.feishu);
    action('library.register', versions[0]);
    for (const version of versions.slice(1)) action('library.activate', version);
    action('library.rollback', versions[4]);
    action('library.revoke', library);
    const metrics = JSON.parse(
      await readFile(info.outputPath('fixture', 'recovery-metrics.json'), 'utf8'),
    );
    expect(metrics).toMatchObject({ collections: 6 });
    const report = {
      timings,
      errors,
      revokeMs,
      restoreMs,
      recoveredCitations: history.length,
      ...metrics,
    };
    await info.attach('m5-metrics', {
      body: JSON.stringify(report, null, 2),
      contentType: 'application/json',
    });
    console.log(JSON.stringify(report));
  } finally {
    await reader.close();
    await pilot.dispose();
  }
});
