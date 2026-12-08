// Client for the platform skill store (`/skills/upload`, `/skills/managed`).
// `id` is a string because snowflake ids exceed JS's safe-integer range.

import { authHeaders, notifyUnauthorized } from './authToken';

export interface ManagedSkill {
  id: string;
  name: string;
  skill_path: string | null;
  description: string;
  enabled: boolean;
  file_name: string | null;
  created_at: string | null;
  updated_at: string | null;
}

async function asJson<T>(res: Response): Promise<T> {
  if (res.status === 401) {
    notifyUnauthorized();
    throw new Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body?.detail) detail = body.detail;
    } catch {
      // non-JSON error body; keep the status-based message
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function listManagedSkills(enabled?: boolean): Promise<ManagedSkill[]> {
  const query = enabled === undefined ? '' : `?enabled=${enabled}`;
  const res = await fetch(`/skills/managed${query}`, { headers: { ...authHeaders() } });
  return asJson<ManagedSkill[]>(res);
}

export interface UploadSkillOptions {
  file: File;
  name?: string;
  description?: string;
  enabled?: boolean;
}

export async function uploadSkill(opts: UploadSkillOptions): Promise<ManagedSkill> {
  const form = new FormData();
  form.append('file', opts.file);
  if (opts.name?.trim()) form.append('name', opts.name.trim());
  if (opts.description?.trim()) form.append('description', opts.description.trim());
  form.append('enabled', String(opts.enabled ?? true));
  const res = await fetch('/skills/upload', {
    method: 'POST',
    headers: { ...authHeaders() },
    body: form,
  });
  return asJson<ManagedSkill>(res);
}

export async function setSkillEnabled(id: string, enabled: boolean): Promise<ManagedSkill> {
  const res = await fetch(`/skills/managed/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json', ...authHeaders() },
    body: JSON.stringify({ enabled }),
  });
  return asJson<ManagedSkill>(res);
}

export async function deleteSkill(id: string): Promise<ManagedSkill> {
  const res = await fetch(`/skills/managed/${id}`, {
    method: 'DELETE',
    headers: { ...authHeaders() },
  });
  return asJson<ManagedSkill>(res);
}

/** Download a skill archive as a blob (the endpoint requires the bearer token,
 *  so a plain link/href would be rejected with 401). */
export async function downloadSkill(id: string): Promise<Blob> {
  const res = await fetch(`/skills/managed/${id}/download`, {
    headers: { ...authHeaders() },
  });
  if (res.status === 401) {
    notifyUnauthorized();
    throw new Error('登录已过期，请重新登录');
  }
  if (!res.ok) {
    throw new Error(`下载失败：HTTP ${res.status}`);
  }
  return res.blob();
}
