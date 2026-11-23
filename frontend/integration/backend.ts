import { expect, type APIRequestContext } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';
import { once } from 'node:events';
import path from 'node:path';

export function backend(request: APIRequestContext, script: string, args: string[], port: number) {
  const root = path.resolve('..');
  const python = path.join(
    root,
    '.venv',
    process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  );
  const url = `http://127.0.0.1:${port}`;
  let processHandle: ChildProcess | undefined;

  async function start() {
    let logs = '';
    processHandle = spawn(python, [script, '--port', String(port), ...args], {
      cwd: root,
      windowsHide: true,
      stdio: 'pipe',
    });
    processHandle.stdout?.on('data', (data) => {
      logs += String(data);
    });
    processHandle.stderr?.on('data', (data) => {
      logs += String(data);
    });
    await expect
      .poll(async () => {
        if (processHandle?.exitCode !== null) throw new Error(logs);
        try {
          return (await request.get(`${url}/healthz`, { timeout: 500 })).status();
        } catch {
          return 0;
        }
      })
      .toBe(200);
  }

  async function stop() {
    if (!processHandle || processHandle.exitCode !== null || processHandle.signalCode) return;
    const exit = once(processHandle, 'exit');
    processHandle.kill('SIGKILL');
    await exit;
    processHandle = undefined;
  }

  return { url, start, stop };
}
