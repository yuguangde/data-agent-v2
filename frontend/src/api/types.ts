// Shared frontend data model for conversations and SSE events.

export interface PlanStep {
  id: number;
  description: string;
  needs_skills: string[];
  expected_output: string;
}

export interface ToolCall {
  id?: string;
  name: string;
  args: Record<string, unknown>;
  result?: string;
  status: 'running' | 'done';
}

export interface StepState {
  step_id: number;
  description: string;
  output: string;
  ok?: boolean;
  tools_used?: string[];
  status: 'running' | 'done';
}

/** A finite-choice clarifying question: render an option picker for it. */
export interface Clarification {
  question: string;
  options: string[];
  /** true → multi-select (checkbox); false → single-select (radio). */
  multi: boolean;
}

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status: 'streaming' | 'done' | 'error';
  /** Plan/step execution lifecycle, independent of answer streaming. */
  planStatus?: 'running' | 'completed';
  plan?: PlanStep[];
  skills?: string[];
  steps?: StepState[];
  toolCalls?: ToolCall[];
  /** Pending finite-choice clarification to render as an option picker. */
  clarification?: Clarification;
  error?: string;
}

export interface Conversation {
  threadId: string;
  title: string;
  messages: Message[];
  updatedAt: number;
}

// ---- Server conversation API payloads (snake_case, as returned by FastAPI) ----

export interface ConversationSummary {
  thread_id: string;
  title: string;
  updated_at: string | null;
}

export interface ThreadMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ThreadDetail {
  thread_id: string;
  title: string | null;
  messages: ThreadMessage[];
  task: string | null;
  answer: string | null;
  plan: unknown;
  steps: unknown[];
  active_skills: string[];
  iterations: number;
  done: boolean;
  next: string[];
  /** Pending finite-choice clarification, if the last turn was one. */
  clarification?: Clarification | null;
  /** Live run state: running | done | error | cancelled | interrupted | null. */
  status?: string | null;
  /** Highest event id buffered server-side for this thread's current run. */
  last_event_id?: string;
}

// One parsed Server-Sent Event from the backend. `data` is the JSON payload.
export interface SSEEvent {
  event: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: any;
  /** Monotonic event id, used to resume a dropped stream. */
  id?: string;
}
