// Auth API: register, OAuth2 password login (form-encoded) and current user.

import { authHeaders } from './authToken';

export interface AuthUser {
  id: string;
  username: string;
  is_active: boolean;
  created_at: string | null;
}

interface TokenResponse {
  access_token: string;
  token_type: string;
}

async function errorDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body?.detail === 'string' && body.detail) return body.detail;
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      // FastAPI validation error array
      const first = body.detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
  } catch {
    // non-JSON error body
  }
  return fallback;
}

export async function registerRequest(username: string, password: string): Promise<void> {
  const res = await fetch('/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    throw new Error(await errorDetail(res, '注册失败，请稍后重试'));
  }
}

export async function loginRequest(username: string, password: string): Promise<string> {
  const body = new URLSearchParams({ username, password });
  const res = await fetch('/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body,
  });
  if (!res.ok) {
    throw new Error(await errorDetail(res, '登录失败，请检查用户名和密码'));
  }
  const data = (await res.json()) as TokenResponse;
  return data.access_token;
}

export async function fetchMe(): Promise<AuthUser> {
  const res = await fetch('/auth/me', { headers: { ...authHeaders() } });
  if (!res.ok) {
    throw new Error(await errorDetail(res, '登录已过期'));
  }
  return (await res.json()) as AuthUser;
}
