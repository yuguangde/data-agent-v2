import { authHeaders, notifyUnauthorized } from './authToken';
import type { ConversationSummary, SSEEvent, ThreadDetail } from './types';

export interface AgentRequest {
  query: string;
  thread_id: string;
  activate_skills?: string[];
}

async function getJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { ...init, headers: { ...authHeaders(), ...init?.headers } });
  if (res.status === 401) {
    notifyUnauthorized();
    throw new Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    throw new Error(`请求失败：HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

/** List the current user's conversations (most-recently-updated first). */
export function listConversations(): Promise<ConversationSummary[]> {
  return getJson<ConversationSummary[]>('/agent/conversations');
}

/** Fetch a thread's transcript + execution summary by id. */
export function getThread(threadId: string): Promise<ThreadDetail> {
  return getJson<ThreadDetail>(`/agent/threads/${encodeURIComponent(threadId)}`);
}

/** Delete a conversation (and its checkpoint state) on the server. */
export function deleteConversation(threadId: string): Promise<{ deleted: boolean }> {
  return getJson<{ deleted: boolean }>(`/agent/conversations/${encodeURIComponent(threadId)}`, {
    method: 'DELETE',
  });
}

interface RawEvent {
  event: string;
  data: unknown;
  id?: string;
}

function parseSseBlock(block: string): RawEvent | null {
  let event = 'message';
  let id: string | undefined;
  const dataLines: string[] = [];
  for (const line of block.split('\n')) {
    if (line.startsWith(':')) continue; // comment / keep-alive
    if (line.startsWith('event:')) {
      event = line.slice(6).trim();
    } else if (line.startsWith('id:')) {
      id = line.slice(3).trim();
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
  return { event, data, id };
}

/** Hand-rolled SSE reader: parse `res.body` into typed events. */
async function* readSse(res: Response): AsyncGenerator<SSEEvent> {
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
        yield { event: parsed.event, data: parsed.data, id: parsed.id } as SSEEvent;
      }
    }
  }
}

function checkStreamResponse(res: Response): void {
  if (res.status === 401) {
    notifyUnauthorized();
    throw new Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    throw new Error(`请求失败：HTTP ${res.status}`);
  }
}

/**
 * Start an agent run over `POST /agent/stream` (the endpoint is a POST, so we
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
  checkStreamResponse(res);
  yield* readSse(res);
}

/**
 * Reattach to an in-flight run via `GET /agent/runs/{id}/stream`, replaying
 * buffered events from `lastEventId` so a refresh can resume seamlessly.
 */
export async function* attachAgent(
  threadId: string,
  lastEventId: string,
  signal: AbortSignal,
): AsyncGenerator<SSEEvent> {
  const path = `/agent/runs/${encodeURIComponent(threadId)}/stream?last_event_id=${lastEventId}`;
  const res = await fetch(path, { headers: { ...authHeaders() }, signal });
  checkStreamResponse(res);
  yield* readSse(res);
}

/** Ask the server to cancel a running agent task. */
export async function cancelRun(threadId: string): Promise<{ cancelled: boolean }> {
  return getJson<{ cancelled: boolean }>(`/agent/runs/${encodeURIComponent(threadId)}/cancel`, {
    method: 'POST',
  });
}
