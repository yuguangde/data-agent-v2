import { authHeaders, notifyUnauthorized } from './authToken';
import type { SSEEvent } from './types';

export interface AgentRequest {
  query: string;
  thread_id: string;
  activate_skills?: string[];
}

interface RawEvent {
  event: string;
  data: unknown;
}

function parseSseBlock(block: string): RawEvent | null {
  let event = 'message';
  const dataLines: string[] = [];
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue; // comment / keep-alive
    if (line.startsWith('event:')) {
      event = line.slice(6).trim();
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart());
    }
  }
  if (dataLines.length === 0) return null;
  const text = dataLines.join('\n');
  let data: unknown = text;
  try {
    data = JSON.parse(text);
  } catch {
    // keep the raw string for non-JSON payloads
  }
  return { event, data };
}

/**
 * Stream an agent run over `POST /agent/stream` (the endpoint is a POST, so we
 * hand-roll SSE parsing over the fetch body instead of using `EventSource`).
 */
export async function* streamAgent(
  request: AgentRequest,
  signal: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const res = await fetch('/agent/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify(request),
    signal,
  });

  if (res.status === 401) {
    notifyUnauthorized();
    throw new Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    throw new Error(`请求失败：HTTP ${res.status}`);
  }
  if (!res.body) {
    throw new Error('当前环境不支持流式响应');
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');

    let sep: number;
    while ((sep = buffer.indexOf('\n\n')) >= 0) {
      const block = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      const parsed = parseSseBlock(block);
      if (parsed) {
        yield { event: parsed.event, data: parsed.data } as SSEEvent;
      }
    }
  }
}
