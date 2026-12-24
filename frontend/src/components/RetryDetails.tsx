import { retryReason, retryStatus, type Invocation } from '../lib/model';

export function RetryDetails({ call, running }: { call: Invocation; running: boolean }) {
  if (!call.retry) return null;
  const history = call.retryHistory ?? [];
  const attempts = new Set(
    history.filter((retry) => retry.stage === 'attempt').map((retry) => retry.number),
  );
  return (
    <section className="decision-details retry-details" aria-label="模型调用重试">
      <h3>模型调用重试</h3>
      <p>
        {call.end === undefined && running
          ? retryStatus(call.retry)
          : `已发起 ${attempts.size} 次重试，最终状态见调用结果。`}
      </p>
      <ol>
        {history
          .filter((retry) => retry.stage === 'waiting')
          .map((retry) => (
            <li key={retry.number}>
              第 {retry.number}/{retry.max_retries} 次 · {retryReason(retry)} · 等待{' '}
              {retry.delay_seconds} 秒 ·{' '}
              {attempts.has(retry.number)
                ? '已发起请求'
                : call.end !== undefined || !running
                  ? '未发起请求'
                  : '等待中'}
            </li>
          ))}
      </ol>
    </section>
  );
}
