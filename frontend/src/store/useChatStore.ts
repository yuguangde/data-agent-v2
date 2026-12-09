import { create } from 'zustand';

import {
  deleteConversation,
  getThread,
  listConversations,
  streamAgent,
} from '../api/client';
import type {
  Conversation,
  ConversationSummary,
  Message,
  PlanStep,
  SSEEvent,
  StepState,
  ToolCall,
} from '../api/types';

function uid(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** RFC3339 timestamp from the server -> epoch millis (tolerant of null). */
function toMillis(iso: string | null): number {
  if (!iso) return Date.now();
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? Date.now() : ms;
}

/** Build a sidebar entry from a server summary, keeping already-loaded messages. */
function summaryToConversation(row: ConversationSummary, prev?: Conversation): Conversation {
  return {
    threadId: row.thread_id,
    title: row.title,
    updatedAt: toMillis(row.updated_at),
    messages: prev?.messages ?? [],
  };
}

/** Coerce the persisted ``plan`` (``{ rationale, steps }``) into plan steps. */
function planFromDetail(plan: unknown): PlanStep[] {
  if (!plan || typeof plan !== 'object') return [];
  const raw = (plan as { steps?: unknown }).steps;
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((s): s is Record<string, unknown> => Boolean(s) && typeof s === 'object')
    .map((s) => ({
      id: Number(s.id),
      description: String(s.description ?? ''),
      needs_skills: Array.isArray(s.needs_skills) ? (s.needs_skills as string[]) : [],
      expected_output: String(s.expected_output ?? ''),
    }));
}

/** Coerce persisted ``step_results`` into completed step states for rendering. */
function stepsFromDetail(raw: unknown[]): StepState[] {
  return raw
    .filter((s): s is Record<string, unknown> => Boolean(s) && typeof s === 'object')
    .map((s) => ({
      step_id: Number(s.step_id),
      description: String(s.description ?? ''),
      output: String(s.output ?? ''),
      ok: typeof s.ok === 'boolean' ? s.ok : undefined,
      tools_used: Array.isArray(s.tools_used) ? (s.tools_used as string[]) : [],
      status: 'done' as const,
    }));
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
  /** Load the current user's conversation index from the server. */
  loadConversations: () => Promise<void>;
  newChat: () => void;
  /** Switch to a thread, hydrating its transcript from the server on demand. */
  selectChat: (id: string) => Promise<void>;
  /** Delete a thread on the server, removing it locally (with rollback on failure). */
  deleteChat: (id: string) => Promise<void>;
  send: (content: string) => Promise<void>;
  stop: () => void;
  /** Clear all in-memory chat state (e.g. on logout). */
  reset: () => void;
}

export const useChatStore = create<ChatState>((set, get) => ({
  conversations: [],
  activeThreadId: null,
  streaming: false,
  abortController: null,

  loadConversations: async () => {
    const rows = await listConversations();
    set((state) => {
      const byId = new Map(state.conversations.map((c) => [c.threadId, c]));
      const merged = rows.map((row) => summaryToConversation(row, byId.get(row.thread_id)));
      // Preserve a just-created conversation that is mid-stream and not yet in
      // the server index (the row is written at stream start, so this is rare).
      const seen = new Set(rows.map((r) => r.thread_id));
      const extras =
        state.streaming && state.activeThreadId && !seen.has(state.activeThreadId)
          ? state.conversations.filter((c) => c.threadId === state.activeThreadId)
          : [];
      return { conversations: [...extras, ...merged] };
    });
  },

  newChat: () => set({ activeThreadId: null }),

  selectChat: async (id) => {
    set({ activeThreadId: id });
    const convo = get().conversations.find((c) => c.threadId === id);
    // Already has messages loaded (including an in-flight stream) -> nothing to do.
    if (convo && convo.messages.length > 0) return;
    try {
      const detail = await getThread(id);
      const messages: Message[] = detail.messages.map((m, i) => ({
        id: `${id}-${i}`,
        role: m.role,
        content: m.content,
        status: 'done',
      }));

      // Reconstruct the run's execution trace (plan / process / skills) onto the
      // final assistant message, so a loaded conversation shows what live runs do.
      const plan = planFromDetail(detail.plan);
      const steps = stepsFromDetail(detail.steps);
      const skills = detail.active_skills ?? [];
      if (plan.length > 0 || steps.length > 0 || skills.length > 0) {
        for (let i = messages.length - 1; i >= 0; i--) {
          if (messages[i].role !== 'assistant') continue;
          messages[i] = {
            ...messages[i],
            plan: plan.length > 0 ? plan : undefined,
            steps: steps.length > 0 ? steps : undefined,
            skills: skills.length > 0 ? skills : undefined,
            planStatus: 'completed',
          };
          break;
        }
      }

      set((state) => ({
        conversations: state.conversations.map((c) =>
          c.threadId === id ? { ...c, messages, title: detail.title ?? c.title } : c,
        ),
      }));
    } catch {
      // Leave the (empty) conversation as-is on failure.
    }
  },

  deleteChat: async (id) => {
    const prev = get().conversations;
    set((state) => ({
      conversations: state.conversations.filter((c) => c.threadId !== id),
      activeThreadId: state.activeThreadId === id ? null : state.activeThreadId,
    }));
    try {
      await deleteConversation(id);
    } catch {
      set({ conversations: prev }); // rollback on failure
    }
  },

  stop: () => get().abortController?.abort(),

  reset: () =>
    set({ conversations: [], activeThreadId: null, streaming: false, abortController: null }),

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
      planStatus: 'running',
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
        apply(finishPlan);
      }
    } catch (err) {
      errored = true;
      if (!controller.signal.aborted) {
        const message = err instanceof Error ? err.message : String(err);
        apply((m) => ({ ...m, status: 'error', error: message }));
      }
    } finally {
      set({ streaming: false, abortController: null });
      // Sync titles/ordering with the server-side index.
      void get().loadConversations().catch(() => {});
    }
  },
}));

/** Mark the plan/step execution finished and stop any lingering step spinners. */
function finishPlan(m: Message): Message {
  return {
    ...m,
    status: 'done',
    planStatus: 'completed',
    steps: (m.steps ?? []).map((s) =>
      s.status === 'running' ? { ...s, status: 'done' as const } : s,
    ),
  };
}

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
    case 'plan_completed':
      // All plan steps executed (the answer may still be streaming in).
      apply((m) => ({
        ...m,
        planStatus: 'completed',
        steps: (m.steps ?? []).map((s) =>
          s.status === 'running' ? { ...s, status: 'done' as const } : s,
        ),
      }));
      break;
    case 'end':
      apply((m) => ({
        ...finishPlan(m),
        content: m.content || (d.answer as string) || '',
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
