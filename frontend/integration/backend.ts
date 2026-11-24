import { expect, type APIRequestContext } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';

export const repositoryRoot = path.resolve('..');
export const testPython = path.join(
  repositoryRoot,
  '.venv',
  process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
);

export function backend(
  request: APIRequestContext,
  script: string,
  args: string[],
  port: number,
  env = process.env,
  readiness = '/healthz',
) {
  const url = `http://127.0.0.1:${port}`;
  let processHandle: ChildProcess | undefined;

  async function start() {
    let logs = '';
    let launchError: Error | undefined;
    processHandle = spawn(testPython, [script, '--port', String(port), ...args], {
      cwd: repositoryRoot,
      env,
      windowsHide: true,
      stdio: 'pipe',
    });
    processHandle.stdout?.on('data', (data) => {
      logs += String(data);
    });
    processHandle.stderr?.on('data', (data) => {
      logs += String(data);
    });
    processHandle.once('error', (error) => {
      launchError = error;
    });
    await expect
      .poll(async () => {
        if (launchError) throw launchError;
        if (processHandle?.exitCode !== null) throw new Error(logs);
        try {
          return (await request.get(`${url}${readiness}`, { timeout: 500 })).status();
        } catch {
          return 0;
        }
      })
      .toBe(200);
  }

  async function stop() {
    if (!processHandle?.pid || processHandle.exitCode !== null || processHandle.signalCode) return;
    const exit = once(processHandle, 'exit');
    processHandle.kill('SIGKILL');
    await exit;
    processHandle = undefined;
  }

  return { url, start, stop };
}
