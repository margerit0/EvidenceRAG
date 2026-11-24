import { type APIRequestContext } from '@playwright/test';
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
export const unknownQuestion = '请模拟调用结果待定。';

type ProviderInputs = { embedding: number; rerank: string[]; model: string[]; held: number };
type Prompt = { question: string; evidence: { text: string }[]; candidates?: unknown[] };

function modelReply(prompt: Prompt) {
  if (prompt.candidates && !prompt.candidates.length) {
    return { action: 'search_docs', query: prompt.question };
  }
  if (prompt.candidates && !prompt.evidence.length) {
    return { action: 'read_passage', evidence_id: 1 };
  }
  if (
    prompt.candidates &&
    prompt.question.includes('演练班组') &&
    !prompt.question.includes('继续原版')
  ) {
    return { action: 'clarify', question: '请补充本次演练的班组。' };
  }
  const answer = {
    answerable: !!prompt.evidence.length,
    blocks: prompt.evidence.length ? [{ text: prompt.evidence[0].text, citations: [1] }] : [],
  };
  return prompt.candidates ? { action: 'answer', answer } : answer;
}

function offlineProvider(inputs: ProviderInputs) {
  return httpServer(async (request, response) => {
    try {
      let raw = '';
      request.setEncoding('utf8');
      for await (const chunk of request) raw += chunk;
      const body = JSON.parse(raw);
      let result: object;
      switch (request.url) {
        case '/v1/embeddings':
          inputs.embedding++;
          result = { data: [{ index: 0, embedding: vector }] };
          break;
        case '/v1/rerank':
          inputs.rerank.push(JSON.stringify(body));
          result = {
            results: body.documents.map((_document: string, index: number) => ({
              index,
              relevance_score: 1,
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

export async function sharedPilot(admin: APIRequestContext, id: string, output: string) {
  const sourceRegistry = testRegistry('ZHRAG_TEST_DATABASE_URL');
  const restoreRegistry = process.env.ZHRAG_PILOT_RESTORE_DATABASE_URL
    ? testRegistry('ZHRAG_PILOT_RESTORE_DATABASE_URL')
    : sourceRegistry;
  const name = `zhrag_pilot_${id}`;
  const commandOptions = { cwd: repositoryRoot, windowsHide: true, timeout: 30_000 };
  const execute = (action: string, token?: string) =>
    run(testPython, [fixture, action, id, output], {
      ...commandOptions,
      env: { ...process.env, ...(token && { ZHRAG_ADMIN_SESSION_TOKEN: token }) },
    });
  const inputs: ProviderInputs = { embedding: 0, rerank: [], model: [], held: 0 };
  const provider = offlineProvider(inputs);
  let proxy: Server | undefined;
  let active: ReturnType<typeof backend> | undefined;
  let provisioned = false;
  let managed = false;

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
    const serve = (registry: URL, database: string) =>
      backend(
        admin,
        'scripts/serve.py',
        [
          ...(managed
            ? ['--managed-libraries', 'all-staff', 'team-handbook']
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
        { ...process.env, ZHRAG_DATABASE_URL: databaseUrl(registry, database) },
      );
    active = serve(sourceRegistry, name);
    return {
      url,
      inputs,
      start: () => active!.start(),
      stop: () => active!.stop(),
      backupAndRestore: () => execute('restore'),
      stageUpdate: () => execute('stage-v2'),
      killSwitch: (token: string) => execute('kill-switch', token),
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
              ZHRAG_DATABASE_URL: databaseUrl(sourceRegistry, name),
              ZHRAG_ADMIN_SESSION_TOKEN: token,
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
