import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createServer as httpServer, request as forward, type Server } from 'node:http';
import { createServer as httpsServer } from 'node:https';
import path from 'node:path';
import { promisify } from 'node:util';
import { backend, repositoryRoot, testPython } from './backend';

const run = promisify(execFile);
const host = '127.0.0.1';
const fixture = 'scripts/prepare_shared_pilot.py';
const model = 'synthetic-pilot';
const vector = [1, ...Array<number>(4095).fill(0)];
export const pilotPassword = 'synthetic-pilot-password';
export const unknownQuestion = '请模拟调用结果待定。';

export async function signIn(page: Page, username: string) {
  await page.getByLabel('用户名').fill(username);
  await page.getByLabel('密码').fill(pilotPassword);
  await page.getByRole('button', { name: '登录', exact: true }).click();
  await expect(page.locator('.session-user:visible')).toHaveText(username);
  await expect(page.getByRole('heading', { name: '快速问答' })).toBeVisible();
  await openInvestigation(page);
}

export async function openInvestigation(page: Page) {
  const fromQuickAnswers = page.locator('.quick-shell').getByRole('button', { name: '文档调查' });
  await expect(page.locator('.session-user:visible')).toBeVisible();
  if (await fromQuickAnswers.isVisible()) await fromQuickAnswers.click();
  await expect(page.getByRole('combobox', { name: '调查模型' })).toContainText('synthetic-pilot');
}

export async function chooseHandbook(page: Page) {
  await page.getByRole('combobox', { name: '知识库' }).click();
  await page.getByRole('option', { name: '团队手册库' }).click();
}

export async function startInvestigation(page: Page, query: string) {
  await openInvestigation(page);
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

type ProviderInputs = {
  embedding: number;
  embeddingText: string[][];
  rerank: string[];
  model: string[];
  held: number;
};
type Prompt = {
  question: string;
  supplements?: { reply: string }[];
  evidence: { text: string }[];
  candidates?: unknown[];
};

function modelReply(prompt: Prompt) {
  if (prompt.candidates && !prompt.candidates.length) {
    return { intent: 'open', action: 'search_docs', query: prompt.question };
  }
  if (prompt.candidates && !prompt.evidence.length) {
    return { action: 'read_passage', evidence_id: 1 };
  }
  if (
    prompt.candidates &&
    prompt.question.includes('演练班组') &&
    !prompt.supplements?.some(({ reply }) => reply.includes('继续原版'))
  ) {
    return {
      intent: 'open',
      action: 'clarify',
      question: '请补充本次演练的班组。',
      clarification_preview: [{ label: '演练', summary: '资料涉及本次演练。', candidate_ids: [1] }],
    };
  }
  const answer = {
    answerable: !!prompt.evidence.length,
    blocks: prompt.evidence.length ? [{ text: prompt.evidence[0].text, citations: [1] }] : [],
  };
  return prompt.candidates ? { intent: 'open', action: 'answer', answer } : answer;
}

function offlineProvider(inputs: ProviderInputs, preferExactMatch: boolean) {
  return httpServer(async (request, response) => {
    try {
      let raw = '';
      request.setEncoding('utf8');
      for await (const chunk of request) raw += chunk;
      const body = JSON.parse(raw);
      let result: object;
      switch (request.url) {
        case '/v1/embeddings': {
          const texts: string[] = Array.isArray(body.input) ? body.input : [body.input];
          inputs.embedding++;
          inputs.embeddingText.push(texts);
          result = { data: texts.map((_text, index) => ({ index, embedding: vector })) };
          break;
        }
        case '/v1/rerank':
          inputs.rerank.push(JSON.stringify(body));
          const question = String(body.query).split('\n', 1)[0];
          result = {
            results: body.documents.map((document: string, index: number) => ({
              index,
              relevance_score: !preferExactMatch || document.includes(question) ? 1 : 0,
            })),
          };
          break;
        case '/v1/chat/completions': {
          const messages: { role: string; content: string }[] = body.messages;
          const user = messages.at(-1);
          if (!user) throw new Error('Missing model prompt');
          const prompt: Prompt = JSON.parse(user.content);
          inputs.model.push(
            JSON.stringify([...messages.slice(0, -1), { ...user, content: prompt }]),
          );
          if (prompt.question.includes(unknownQuestion)) {
            inputs.held++;
            return;
          }
          result = {
            model,
            choices: [
              { finish_reason: 'stop', message: { content: JSON.stringify(modelReply(prompt)) } },
            ],
          };
          break;
        }
        default:
          response.writeHead(404).end();
          return;
      }
      response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(result));
    } catch {
      response.writeHead(400).end();
    }
  });
}

function tlsProxy(credentials: { key: Buffer; cert: Buffer }, upstreamPort: number) {
  return httpsServer(credentials, (request, response) => {
    const outbound = forward(
      {
        host,
        port: upstreamPort,
        path: request.url,
        method: request.method,
        headers: { ...request.headers, 'x-forwarded-proto': 'https' },
      },
      (upstream) => {
        response.writeHead(upstream.statusCode ?? 502, upstream.headers);
        response.flushHeaders();
        upstream.pipe(response);
      },
    );
    outbound.on('error', () => {
      if (response.headersSent) response.destroy();
      else response.writeHead(502).end();
    });
    response.on('close', () => outbound.destroy());
    request.pipe(outbound);
  });
}

async function listen(server: Server) {
  const listening = once(server, 'listening');
  server.listen(0, host);
  await listening;
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Expected a loopback TCP socket');
  return address.port;
}

async function close(server?: Server) {
  if (!server?.listening) return;
  const closed = once(server, 'close');
  server.close();
  server.closeAllConnections();
  await closed;
}

function databaseUrl(registry: URL, name: string) {
  const dsn = new URL(registry);
  dsn.pathname = `/${name}`;
  dsn.searchParams.delete('dbname');
  return dsn.href;
}

function testRegistry(variable: string) {
  const input = process.env[variable];
  const registry = input && URL.canParse(input) ? new URL(input) : undefined;
  if (!registry || !['postgres:', 'postgresql:'].includes(registry.protocol)) {
    throw new Error(`Set ${variable} to a disposable PostgreSQL URL`);
  }
  return registry;
}

export async function sharedPilot(
  admin: APIRequestContext,
  id: string,
  output: string,
  fullRestore = false,
  webImport = false,
  directoryIntake = false,
) {
  const sourceRegistry = testRegistry('ZHRAG_TEST_DATABASE_URL');
  const restoreRegistry = process.env.ZHRAG_PILOT_RESTORE_DATABASE_URL
    ? testRegistry('ZHRAG_PILOT_RESTORE_DATABASE_URL')
    : sourceRegistry;
  const name = `zhrag_pilot_${id}`;
  const fixtureEnv = { ...process.env };
  const vectorKeys = ['SOURCE_READER', 'SOURCE_WRITER', 'TARGET_READER', 'TARGET_WRITER'] as const;
  if (!fullRestore) {
    for (const key of vectorKeys) delete fixtureEnv[`ZHRAG_PILOT_MILVUS_${key}`];
  }
  const vectorSettings = vectorKeys.map((key) => fixtureEnv[`ZHRAG_PILOT_MILVUS_${key}`]);
  const [sourceReader, sourceWriter, targetReader, targetWriter] = vectorSettings;
  const standalone = vectorSettings.some(Boolean);
  if (
    standalone &&
    (!vectorSettings.every(Boolean) || sourceRegistry.href === restoreRegistry.href)
  ) {
    throw new Error(
      'Standalone acceptance requires four vector profiles and an independent PostgreSQL DSN',
    );
  }
  const profileSecrets = new Map<string, Set<string>>();
  for (const config of vectorSettings) {
    if (!config) continue;
    const entries: Record<string, { token_env?: string }> = JSON.parse(
      await readFile(config, 'utf8'),
    );
    profileSecrets.set(
      config,
      new Set(Object.values(entries).flatMap(({ token_env }) => (token_env ? [token_env] : []))),
    );
  }

  function serviceEnv(profile: string, writer?: string) {
    const env = { ...fixtureEnv };
    const allowed = new Set([
      ...(profileSecrets.get(profile) ?? []),
      ...(profileSecrets.get(writer ?? '') ?? []),
    ]);
    for (const names of profileSecrets.values()) {
      for (const name of names) if (!allowed?.has(name)) delete env[name];
    }
    delete env.ZHRAG_MILVUS_ADMIN_TOKEN;
    delete env.ZHRAG_MILVUS_NEW_ADMIN_PASSWORD;
    return { ...env, ZHRAG_MILVUS_CONNECTIONS: profile };
  }
  const commandOptions = { cwd: repositoryRoot, windowsHide: true, timeout: 60_000 };
  const execute = (action: string, token?: string) =>
    run(testPython, [fixture, action, id, output], {
      ...commandOptions,
      env: { ...fixtureEnv, ...(token && { ZHRAG_ADMIN_SESSION_TOKEN: token }) },
    });
  const inputs: ProviderInputs = {
    embedding: 0,
    embeddingText: [],
    rerank: [],
    model: [],
    held: 0,
  };
  const provider = offlineProvider(inputs, fullRestore && directoryIntake);
  let proxy: Server | undefined;
  let active: ReturnType<typeof backend> | undefined;
  let provisioned = false;
  let managed = false;
  let recovered = false;

  async function dispose() {
    try {
      await active?.stop();
      await Promise.all([close(proxy), close(provider)]);
    } finally {
      if (provisioned) await execute('cleanup');
    }
  }

  try {
    await mkdir(output, { recursive: true });
    const envPath = path.join(output, 'provider.env');
    const keyPath = path.join(output, 'key.pem');
    const certPath = path.join(output, 'cert.pem');
    const originals = path.join(output, 'directory-originals');
    const restoredOriginals = path.join(output, 'restored-originals');
    const restoredMilvus = path.join(output, 'restored-milvus.json');
    const localProvider = `http://${host}:${await listen(provider)}`;
    await writeFile(
      envPath,
      [
        ['Embedding', 'Qwen/Qwen3-Embedding-8B'],
        ['ReRank', 'synthetic-rerank'],
        ['LLM', model],
      ]
        .flatMap(([key, value]) => [
          `${key}_BASE_URL=${localProvider}`,
          `${key}_API_KEY=synthetic-local`,
          `${key}_MODEL_NAME=${value}`,
        ])
        .join('\n'),
      'utf8',
    );
    await run(
      process.env.ZHRAG_PILOT_OPENSSL || 'openssl',
      [
        'req',
        '-x509',
        '-newkey',
        'rsa:2048',
        '-nodes',
        '-days',
        '1',
        '-batch',
        '-subj',
        '/CN=localhost',
        '-addext',
        `subjectAltName=IP:${host}`,
        '-keyout',
        keyPath,
        '-out',
        certPath,
      ],
      commandOptions,
    );
    await execute('prepare');
    provisioned = true;
    const slot = httpServer();
    const port = await listen(slot);
    await close(slot);
    const [key, cert] = await Promise.all([readFile(keyPath), readFile(certPath)]);
    proxy = tlsProxy({ key, cert }, port);
    const url = `https://${host}:${await listen(proxy)}`;
    function serve(registry: URL, database: string) {
      const restored = recovered && fullRestore;
      const readerProfile = (restored ? targetReader || restoredMilvus : sourceReader) || '';
      const writerProfile = restored ? targetWriter || restoredMilvus : sourceWriter;
      return backend(
        admin,
        'scripts/serve.py',
        [
          ...(managed
            ? [
                '--managed-libraries',
                'all-staff',
                'team-handbook',
                ...(webImport
                  ? [
                      '--web-import-uri',
                      standalone ? 'milvus://pilot' : path.join(output, 'web-import.db'),
                      ...(writerProfile ? ['--web-import-writer-connections', writerProfile] : []),
                    ]
                  : []),
                ...(directoryIntake
                  ? ['--directory-originals', restored ? restoredOriginals : originals]
                  : []),
              ]
            : ['--libraries', path.join(output, 'libraries.json')]),
          '--env',
          envPath,
          '--origin',
          url,
          '--enable-agent',
          '--enable-generation',
          '--generation-retries',
          '0',
          '--max-concurrency',
          '4',
        ],
        port,
        {
          ...serviceEnv(readerProfile, webImport ? writerProfile : undefined),
          ZHRAG_DATABASE_URL: databaseUrl(registry, database),
        },
        '/readyz',
      );
    }
    active = serve(sourceRegistry, name);
    const activeDatabaseUrl = () =>
      recovered
        ? databaseUrl(restoreRegistry, `${name}_restore`)
        : databaseUrl(sourceRegistry, name);
    const activeOriginals = () => (recovered && fullRestore ? restoredOriginals : originals);
    return {
      url,
      inputs,
      start: () => active!.start(),
      stop: () => active!.stop(),
      backupAndRestore: () => execute(fullRestore ? 'restore-managed' : 'restore'),
      indexUri: (filename: string) => (standalone ? 'milvus://pilot' : path.join(output, filename)),
      initialAlias: (library: string) =>
        `pilot_${library.replaceAll('-', '_')}${standalone ? '_' + id.slice(0, 12) : ''}_active`,
      processDirectoryQueue: ({ parseOnly = false } = {}) =>
        run(
          testPython,
          parseOnly
            ? [
                '-c',
                `
import sys
from pathlib import Path
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.library_releases import ReleaseRegistry
from zhrag.postgres import Postgres

directory = DirectoryIngestion(ReleaseRegistry(Postgres(sys.argv[1])), Path(sys.argv[2]))
while directory.process_next():
    pass
`,
                activeDatabaseUrl(),
                activeOriginals(),
              ]
            : ['scripts/directory_ingestion_worker.py', '--originals', activeOriginals(), '--once'],
          {
            ...commandOptions,
            env: { ...fixtureEnv, ZHRAG_DATABASE_URL: activeDatabaseUrl() },
          },
        ),
      processGitHubQueue: (revoked = false, revision = 'browser') =>
        run(
          testPython,
          [
            '-c',
            `
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from test_github_ingestion import FakeGitHub
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.github_ingestion import GitHubIngestion
from zhrag.library_releases import ReleaseRegistry
from zhrag.postgres import Postgres

db = Postgres(sys.argv[1])
directory = DirectoryIngestion(ReleaseRegistry(db), Path(sys.argv[2]))
remote = FakeGitHub()
marker = "B-41" if sys.argv[4] == "browser" else "B-82"
remote.commit(sys.argv[4], {"policy.md": f"# Policy\\nBrowser capture marker {marker}.".encode()})
remote.revoked = sys.argv[3] == "true"
assert GitHubIngestion(directory, remote.app()).process_next()
while directory.process_next():
    pass
`,
            activeDatabaseUrl(),
            activeOriginals(),
            String(revoked),
            revision,
          ],
          { ...commandOptions, env: fixtureEnv },
        ),
      processFeishuQueue: (revoked = false, revision = 1) =>
        run(
          testPython,
          [
            '-c',
            `
import sys
from pathlib import Path
sys.path.insert(0, "tests")
from test_feishu_ingestion import FakeFeishu
from zhrag.directory_ingestion import DirectoryIngestion
from zhrag.feishu_ingestion import FeishuIngestion
from zhrag.library_releases import ReleaseRegistry
from zhrag.postgres import Postgres

db = Postgres(sys.argv[1])
directory = DirectoryIngestion(ReleaseRegistry(db), Path(sys.argv[2]))
remote = FakeFeishu()
remote.revision = int(sys.argv[4])
if sys.argv[3] == "true":
    remote.revoke_path = "/wiki/v2/spaces/get_node"
assert FeishuIngestion(directory, remote.app()).process_next()
while directory.process_next():
    pass
`,
            activeDatabaseUrl(),
            activeOriginals(),
            String(revoked),
            String(revision),
          ],
          { ...commandOptions, env: fixtureEnv },
        ),
      stageUpdate: () => execute('stage-v2'),
      killSwitch: (token: string) => execute('kill-switch', token),
      async webReleaseState() {
        const { stdout } = await execute('web-release-state');
        return JSON.parse(stdout.trim());
      },
      async startManaged() {
        await active?.stop();
        managed = true;
        active = serve(sourceRegistry, name);
        await active.start();
      },
      async release(token: string, ...args: string[]) {
        try {
          const { stdout } = await run(testPython, ['scripts/manage_libraries.py', ...args], {
            ...commandOptions,
            env: {
              ...process.env,
              ZHRAG_DATABASE_URL: recovered
                ? databaseUrl(restoreRegistry, `${name}_restore`)
                : databaseUrl(sourceRegistry, name),
              ZHRAG_ADMIN_SESSION_TOKEN: token,
              ZHRAG_MILVUS_CONNECTIONS: (recovered ? targetWriter : sourceWriter) || '',
            },
          });
          return { code: 0, receipt: JSON.parse(stdout.trim().split(/\r?\n/).at(-1)!) };
        } catch (error) {
          const failure = error as { code?: number; stderr?: string };
          return { code: failure.code, stderr: failure.stderr };
        }
      },
      async startRestored() {
        await active?.stop();
        recovered = true;
        active = serve(restoreRegistry, `${name}_restore`);
        await active.start();
      },
      dispose,
    };
  } catch (error) {
    await dispose();
    throw error;
  }
}
