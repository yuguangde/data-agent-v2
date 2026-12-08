import { create } from 'zustand';

import { streamAgent } from '../api/client';
import type { Conversation, Message, PlanStep, SSEEvent, StepState, ToolCall } from '../api/types';

const STORAGE_KEY = 'data-agent.conversations';

function uid(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function loadConversations(): Conversation[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as Conversation[];
    return parsed.map((c) => ({
      ...c,
      messages: c.messages.map((m) =>
        m.status === 'streaming' ? { ...m, status: 'error' as const, error: '连接已中断' } : m,
      ),
    }));
  } catch {
    return [];
  }
}

function persist(conversations: Conversation[]): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(conversations));
  } catch {
    // storage may be unavailable (private mode / quota); ignore.
  }
}

function patchMessage(
  conversations: Conversation[],
  threadId: string,
  messageId: string,
  fn: (m: Message) => Message,
): Conversation[] {
  return conversations.map((c) =>
    c.threadId === threadId
      ? {
          ...c,
          updatedAt: Date.now(),
          messages: c.messages.map((m) => (m.id === messageId ? fn(m) : m)),
        }
      : c,
  );
}

interface ChatState {
  conversations: Conversation[];
  activeThreadId: string | null;
  streaming: boolean;
  abortController: AbortController | null;
  newChat: () => void;
  selectChat: (id: string) => void;
  deleteChat: (id: string) => void;
  send: (content: string) => Promise<void>;
  stop: () => void;
}

export const useChatStore = create<ChatState>((set, get) => ({
  conversations: loadConversations(),
  activeThreadId: null,
  streaming: false,
  abortController: null,

  newChat: () => set({ activeThreadId: null }),

  selectChat: (id) => set({ activeThreadId: id }),

  deleteChat: (id) =>
    set((state) => ({
      conversations: state.conversations.filter((c) => c.threadId !== id),
      activeThreadId: state.activeThreadId === id ? null : state.activeThreadId,
    })),

  stop: () => get().abortController?.abort(),

  send: async (content) => {
    const { activeThreadId, conversations } = get();
    let threadId = activeThreadId;

    if (!threadId) {
      threadId = `t-${uid()}`;
      const fresh: Conversation = {
        threadId,
        title: content.slice(0, 30),
        messages: [],
        updatedAt: Date.now(),
      };
      set({ conversations: [fresh, ...conversations], activeThreadId: threadId });
    }

    const userMsg: Message = { id: uid(), role: 'user', content, status: 'done' };
    const assistantId = uid();
    const assistantMsg: Message = {
      id: assistantId,
      role: 'assistant',
      content: '',
      status: 'streaming',
      steps: [],
      toolCalls: [],
      skills: [],
    };

    set((state) => ({
      conversations: state.conversations.map((c) =>
        c.threadId === threadId
          ? {
              ...c,
              title: c.title || content.slice(0, 30),
              messages: [...c.messages, userMsg, assistantMsg],
              updatedAt: Date.now(),
            }
          : c,
      ),
    }));

    const controller = new AbortController();
    set({ streaming: true, abortController: controller });

    const apply = (fn: (m: Message) => Message) =>
      set((state) => ({
        conversations: patchMessage(state.conversations, threadId as string, assistantId, fn),
      }));

    let errored = false;
    try {
      for await (const evt of streamAgent(
        { query: content, thread_id: threadId as string, activate_skills: [] },
        controller.signal,
      )) {
        if (evt.event === 'error') errored = true;
        applyEvent(evt, apply);
      }
      if (!errored) {
        apply((m) => ({ ...m, status: 'done' }));
      }
    } catch (err) {
      errored = true;
      if (!controller.signal.aborted) {
        const message = err instanceof Error ? err.message : String(err);
        apply((m) => ({ ...m, status: 'error', error: message }));
      }
    } finally {
      set((state) => {
        persist(state.conversations);
        return { streaming: false, abortController: null };
      });
    }
  },
}));

function applyEvent(evt: SSEEvent, apply: (fn: (m: Message) => Message) => void): void {
  const d = evt.data ?? {};

  switch (evt.event) {
    case 'skill_loaded':
      apply((m) => ({ ...m, skills: (d.skills as string[]) ?? [] }));
      break;
    case 'plan':
      apply((m) => ({ ...m, plan: (d.steps as PlanStep[]) ?? [] }));
      break;
    case 'step_started':
      apply((m) => {
        const step: StepState = {
          step_id: d.step_id as number,
          description: d.description as string,
          output: '',
          status: 'running',
        };
        return { ...m, steps: [...(m.steps ?? []), step] };
      });
      break;
    case 'token':
      apply((m) => {
        const steps = [...(m.steps ?? [])];
        const last = steps[steps.length - 1];
        if (last) {
          steps[steps.length - 1] = { ...last, output: `${last.output ?? ''}${d.text ?? ''}` };
        }
        return { ...m, steps };
      });
      break;
    case 'answer_token':
      apply((m) => ({ ...m, content: `${m.content}${d.text ?? ''}` }));
      break;
    case 'tool_call': {
      const calls: ToolCall[] = (d.calls ?? []).map((c: ToolCall) => ({
        id: c.id,
        name: c.name,
        args: c.args ?? {},
        status: 'running',
      }));
      apply((m) => ({ ...m, toolCalls: [...(m.toolCalls ?? []), ...calls] }));
      break;
    }
    case 'tool_result':
      apply((m) => {
        const toolCalls = (m.toolCalls ?? []).map((t) => {
          const byId = Boolean(d.tool_call_id && t.id === d.tool_call_id);
          const byName = !d.tool_call_id && t.status === 'running' && t.name === d.name;
          return byId || byName ? { ...t, result: d.content as string, status: 'done' as const } : t;
        });
        return { ...m, toolCalls };
      });
      break;
    case 'step_done':
      apply((m) => {
        const steps = (m.steps ?? []).map((s) =>
          s.step_id === d.step_id
            ? {
                ...s,
                output: (d.output as string) ?? s.output,
                ok: d.ok as boolean,
                tools_used: (d.tools_used as string[]) ?? [],
                status: 'done' as const,
              }
            : s,
        );
        return { ...m, steps };
      });
      break;
    case 'final':
      // Keep the streamed text if we already have it; otherwise fall back to
      // the full answer (e.g. the model didn't stream any tokens).
      apply((m) => ({ ...m, content: m.content || ((d.answer as string) ?? '') }));
      break;
    case 'end':
      apply((m) => ({
        ...m,
        content: m.content || (d.answer as string) || '',
        status: 'done' as const,
      }));
      break;
    case 'error':
      apply((m) => ({
        ...m,
        status: 'error' as const,
        error: (d.message as string) ?? '未知错误',
      }));
      break;
    default:
      break;
  }
}
