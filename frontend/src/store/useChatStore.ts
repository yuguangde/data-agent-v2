import { create } from 'zustand';

import {
  attachAgent,
  cancelRun,
  deleteConversation,
  getThread,
  listConversations,
  streamAgent,
} from '../api/client';
import type {
  Clarification,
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

/** Coerce a server ``clarification`` payload into the frontend shape (or drop it). */
function clarificationFrom(raw: unknown): Clarification | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const c = raw as { question?: unknown; options?: unknown; multi?: unknown };
  if (!Array.isArray(c.options)) return undefined;
  return {
    question: String(c.question ?? ''),
    options: c.options.map((o) => String(o)),
    multi: Boolean(c.multi),
  };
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

const ACTIVE_THREAD_KEY = 'data-agent.activeThread';

/** Remember the current thread across reloads so a refresh re-opens it. */
function readActiveThread(): string | null {
  try {
    return window.localStorage.getItem(ACTIVE_THREAD_KEY);
  } catch {
    return null;
  }
}

function writeActiveThread(id: string | null): void {
  try {
    if (id) window.localStorage.setItem(ACTIVE_THREAD_KEY, id);
    else window.localStorage.removeItem(ACTIVE_THREAD_KEY);
  } catch {
    // Storage may be unavailable (private mode); persistence is best-effort.
  }
}

/**
 * In-flight runs are resumable across a refresh: we persist the last rendered
 * assistant bubble together with the stream cursor that produced it. On resume
 * we reattach from that (exclusive) cursor, so only unseen events are applied
 * on top of the restored bubble — no re-streaming from zero, no lost tokens.
 */
const RESUME_KEY = 'data-agent.resume';
/** Throttle writes: cursor+message are saved as a pair, so skipped frames replay. */
const RESUME_PERSIST_MS = 400;
/** Repaint cadence for streamed tokens (ms) — coalesces token bursts into frames. */
const STREAM_FLUSH_MS = 40;

interface ResumeSnapshot {
  assistantId: string;
  /** Stream id of the last event folded into ``message`` (resume is exclusive). */
  lastEventId: string;
  message: Message;
}

type ResumeMap = Record<string, ResumeSnapshot>;

function readResumeMap(): ResumeMap {
  try {
    const raw = window.localStorage.getItem(RESUME_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? (parsed as ResumeMap) : {};
  } catch {
    return {};
  }
}

function readResume(threadId: string): ResumeSnapshot | null {
  return readResumeMap()[threadId] ?? null;
}

function writeResume(threadId: string, snapshot: ResumeSnapshot): void {
  try {
    const map = readResumeMap();
    map[threadId] = snapshot;
    window.localStorage.setItem(RESUME_KEY, JSON.stringify(map));
  } catch {
    // Best-effort; a later frame will retry.
  }
}

function clearResume(threadId: string): void {
  try {
    const map = readResumeMap();
    if (map[threadId] === undefined) return;
    delete map[threadId];
    if (Object.keys(map).length === 0) window.localStorage.removeItem(RESUME_KEY);
    else window.localStorage.setItem(RESUME_KEY, JSON.stringify(map));
  } catch {
    // Best-effort.
  }
}

function clearAllResume(): void {
  try {
    window.localStorage.removeItem(RESUME_KEY);
  } catch {
    // Best-effort.
  }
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
  /**
   * Answer a finite-choice clarification: hide the picker on ``messageId`` and
   * post ``text`` as the next user turn on the same ``threadId``.
   */
  answerClarification: (threadId: string, messageId: string, text: string) => Promise<void>;
  stop: () => void;
  /** Clear all in-memory chat state (e.g. on logout). */
  reset: () => void;
}

export const useChatStore = create<ChatState>((set, get) => {
  /** Consume one event stream into an assistant message, then refresh the index. */
  const pump = async (
    threadId: string,
    assistantId: string,
    events: AsyncGenerator<SSEEvent>,
    controller: AbortController,
  ): Promise<void> => {
    /** The live assistant bubble, read back before each repaint. */
    const bubble = (): Message | undefined =>
      get()
        .conversations.find((c) => c.threadId === threadId)
        ?.messages.find((m) => m.id === assistantId);
    /** Replace the assistant bubble in a single store update. */
    const paint = (next: Message): void =>
      set((state) => ({
        conversations: patchMessage(state.conversations, threadId, assistantId, () => next),
      }));

    let cursor = '0';
    let lastPersist = 0;
    let errored = false;
    let closed = false;
    let pending: SSEEvent[] = [];
    let timer: ReturnType<typeof setTimeout> | null = null;

    /** Fold buffered events onto the live bubble and repaint once.
     *
     * Tokens arrive one per model chunk; repainting per token re-parses the whole
     * markdown answer every time (O(n²) over the run). Instead we buffer and
     * flush on a ~{@link STREAM_FLUSH_MS} cadence, capping re-renders to ~25/s.
     */
    const flush = (persist: boolean): void => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      if (pending.length === 0) return;
      const batch = pending;
      pending = [];
      const current = bubble();
      if (!current) return;
      let next = current;
      for (const evt of batch) next = applyEvent(next, evt);
      paint(next);
      // Persist the bubble + its cursor as a pair (throttled). Frames skipped by
      // the throttle replay from the cursor on the next resume.
      if (persist && cursor) {
        const now = Date.now();
        if (now - lastPersist >= RESUME_PERSIST_MS) {
          writeResume(threadId, { assistantId, lastEventId: cursor, message: next });
          lastPersist = now;
        }
      }
    };

    const schedule = (): void => {
      if (timer !== null) return;
      timer = setTimeout(() => {
        timer = null;
        flush(true);
      }, STREAM_FLUSH_MS);
    };

    try {
      for await (const evt of events) {
        if (evt.event === 'error') errored = true;
        if (evt.id) cursor = evt.id;
        pending.push(evt);
        if (evt.event === 'end' || evt.event === 'error') {
          // Terminal frame: render everything buffered, then stop resuming.
          flush(false);
          clearResume(threadId);
          closed = true;
          break;
        }
        schedule();
      }
      // Apply any trailing frames if the stream ended without a terminal event.
      if (pending.length > 0) flush(false);
      if (!errored && !closed) {
        const current = bubble();
        if (current) paint(finishPlan(current));
      }
    } catch (err) {
      flush(false);
      errored = true;
      if (!controller.signal.aborted) {
        const message = err instanceof Error ? err.message : String(err);
        const current = bubble();
        if (current) paint({ ...current, status: 'error', error: message });
      }
    } finally {
      if (timer !== null) clearTimeout(timer);
      set({ streaming: false, abortController: null });
      // Sync titles/ordering with the server-side index.
      void get().loadConversations().catch(() => {});
    }
  };

  return {
    conversations: [],
    activeThreadId: readActiveThread(),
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
      // Re-open the conversation the user was on before a reload.
      const saved = readActiveThread();
      if (saved) {
        const conv = get().conversations.find((c) => c.threadId === saved);
        if (conv && conv.messages.length === 0) {
          void get().selectChat(saved);
        } else if (!conv) {
          writeActiveThread(null);
        }
      }
    },

    newChat: () => {
      writeActiveThread(null);
      set({ activeThreadId: null });
    },

    selectChat: async (id) => {
      writeActiveThread(id);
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

        // A finite-choice clarification still awaiting an answer: reattach the
        // picker to the last assistant bubble so it survives a reload.
        const clarification = clarificationFrom(detail.clarification);
        if (clarification) {
          for (let i = messages.length - 1; i >= 0; i--) {
            if (messages[i].role !== 'assistant') continue;
            messages[i] = { ...messages[i], clarification };
            break;
          }
        }

        // A refresh during a run leaves an unfinished checkpoint: reattach and
        // resume the run's events so the in-flight answer continues where it
        // left off. If we persisted a bubble+cursor before the reload we restore
        // it and attach from that cursor; otherwise replay from 0 to rebuild.
        const resumable = detail.status === 'running' || detail.status === 'interrupted';
        const saved = resumable ? readResume(id) : null;
        const assistantId = saved?.assistantId ?? uid();
        if (resumable) {
          messages.push(
            saved
              ? { ...saved.message, status: 'streaming' as const }
              : {
                  id: assistantId,
                  role: 'assistant',
                  content: '',
                  status: 'streaming',
                  planStatus: 'running',
                  steps: [],
                  toolCalls: [],
                  skills: [],
                },
          );
        }

        set((state) => ({
          conversations: state.conversations.map((c) =>
            c.threadId === id ? { ...c, messages, title: detail.title ?? c.title } : c,
          ),
        }));

        if (resumable) {
          const controller = new AbortController();
          set({ streaming: true, abortController: controller });
          // Resume from the persisted cursor (exclusive) so only unseen events
          // are applied on top of the restored bubble; fall back to a full
          // replay from 0 when we have no snapshot.
          const cursor = saved?.lastEventId ?? '0';
          await pump(id, assistantId, attachAgent(id, cursor, controller.signal), controller);
        }
      } catch {
        // Leave the (empty) conversation as-is on failure.
      }
    },

    deleteChat: async (id) => {
      const prev = get().conversations;
      if (get().activeThreadId === id) writeActiveThread(null);
      clearResume(id);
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

    stop: () => {
      const id = get().activeThreadId;
      if (id) {
        // The run is being cancelled; don't try to resume it after a reload.
        clearResume(id);
        void cancelRun(id).catch(() => {});
      }
      get().abortController?.abort();
    },

    reset: () => {
      writeActiveThread(null);
      clearAllResume();
      set({ conversations: [], activeThreadId: null, streaming: false, abortController: null });
    },

    send: async (content) => {
      const { activeThreadId, conversations } = get();
      let threadId = activeThreadId;

      if (!threadId) {
        threadId = `t-${uid()}`;
        writeActiveThread(threadId);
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

      // A fresh run replaces the stream, so any earlier resume snapshot is stale.
      clearResume(threadId);
      const controller = new AbortController();
      set({ streaming: true, abortController: controller });

      await pump(
        threadId,
        assistantId,
        streamAgent(
          { query: content, thread_id: threadId, activate_skills: [] },
          controller.signal,
        ),
        controller,
      );
    },

    answerClarification: async (threadId, messageId, text) => {
      // Never stack a new run on top of an in-flight one.
      if (get().streaming) return;
      // Hide the picker immediately by clearing it from its bubble.
      set((state) => ({
        conversations: patchMessage(state.conversations, threadId, messageId, (m) => ({
          ...m,
          clarification: undefined,
        })),
      }));
      // Continue on the thread the picker belongs to, even if focus moved away.
      if (get().activeThreadId !== threadId) {
        writeActiveThread(threadId);
        set({ activeThreadId: threadId });
      }
      await get().send(text);
    },
  };
});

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

/**
 * Pure reducer: fold one SSE event into a message and return the new message.
 * Pure (rather than mutating via a setter) so ``pump`` can apply a *batch* of
 * buffered events in one store update.
 */
function applyEvent(m: Message, evt: SSEEvent): Message {
  const d = evt.data ?? {};

  switch (evt.event) {
    case 'skill_loaded':
      return { ...m, skills: (d.skills as string[]) ?? [] };
    case 'plan':
      return { ...m, plan: (d.steps as PlanStep[]) ?? [] };
    case 'step_started': {
      const step: StepState = {
        step_id: d.step_id as number,
        description: d.description as string,
        output: '',
        status: 'running',
      };
      return { ...m, steps: [...(m.steps ?? []), step] };
    }
    case 'token': {
      const steps = [...(m.steps ?? [])];
      const last = steps[steps.length - 1];
      if (last) {
        steps[steps.length - 1] = { ...last, output: `${last.output ?? ''}${d.text ?? ''}` };
      }
      return { ...m, steps };
    }
    case 'answer_token':
      return { ...m, content: `${m.content}${d.text ?? ''}` };
    case 'tool_call': {
      const calls: ToolCall[] = (d.calls ?? []).map((c: ToolCall) => ({
        id: c.id,
        name: c.name,
        args: c.args ?? {},
        status: 'running',
      }));
      return { ...m, toolCalls: [...(m.toolCalls ?? []), ...calls] };
    }
    case 'tool_result': {
      const toolCalls = (m.toolCalls ?? []).map((t) => {
        const byId = Boolean(d.tool_call_id && t.id === d.tool_call_id);
        const byName = !d.tool_call_id && t.status === 'running' && t.name === d.name;
        return byId || byName ? { ...t, result: d.content as string, status: 'done' as const } : t;
      });
      return { ...m, toolCalls };
    }
    case 'step_done': {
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
    }
    case 'clarification':
      // A finite-choice clarification prompt → render an option picker.
      return { ...m, clarification: clarificationFrom(d) };
    case 'final':
      // Keep the streamed text if we already have it; otherwise fall back to
      // the full answer (e.g. the model didn't stream any tokens).
      return { ...m, content: m.content || ((d.answer as string) ?? '') };
    case 'plan_completed':
      // All plan steps executed (the answer may still be streaming in).
      return {
        ...m,
        planStatus: 'completed',
        steps: (m.steps ?? []).map((s) =>
          s.status === 'running' ? { ...s, status: 'done' as const } : s,
        ),
      };
    case 'end': {
      // A run that finished while we were (re)connecting may only send this
      // terminal summary, so hydrate plan/steps/skills when nothing streamed.
      const fallbackPlan = planFromDetail(d.plan);
      const fallbackSteps = stepsFromDetail(Array.isArray(d.steps) ? d.steps : []);
      return {
        ...finishPlan(m),
        content: m.content || (d.answer as string) || '',
        plan: m.plan && m.plan.length > 0 ? m.plan : fallbackPlan.length ? fallbackPlan : undefined,
        steps:
          m.steps && m.steps.length > 0 ? m.steps : fallbackSteps.length ? fallbackSteps : undefined,
        skills:
          m.skills && m.skills.length > 0
            ? m.skills
            : ((d.active_skills as string[]) ?? m.skills),
        // Recover the picker when reconnect only yields the terminal summary.
        clarification: m.clarification ?? clarificationFrom(d.clarification),
      };
    }
    case 'error':
      return {
        ...m,
        status: 'error' as const,
        error: (d.message as string) ?? '未知错误',
      };
    default:
      return m;
  }
}
