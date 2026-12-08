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

export interface Message {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status: 'streaming' | 'done' | 'error';
  plan?: PlanStep[];
  skills?: string[];
  steps?: StepState[];
  toolCalls?: ToolCall[];
  error?: string;
}

export interface Conversation {
  threadId: string;
  title: string;
  messages: Message[];
  updatedAt: number;
}

// One parsed Server-Sent Event from the backend. `data` is the JSON payload.
export interface SSEEvent {
  event: string;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: any;
}
