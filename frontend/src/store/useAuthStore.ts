import { create } from 'zustand';

import { fetchMe, loginRequest, registerRequest, type AuthUser } from '../api/auth';
import {
  clearToken,
  getToken,
  setToken,
  setUnauthorizedHandler,
} from '../api/authToken';
import { useChatStore } from './useChatStore';

type AuthStatus = 'checking' | 'anonymous' | 'authenticated';

interface AuthState {
  status: AuthStatus;
  user: AuthUser | null;
  bootstrap: () => Promise<void>;
  login: (username: string, password: string) => Promise<void>;
  register: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

export const useAuthStore = create<AuthState>((set) => ({
  status: 'checking',
  user: null,

  bootstrap: async () => {
    if (!getToken()) {
      set({ status: 'anonymous', user: null });
      return;
    }
    try {
      const user = await fetchMe();
      set({ status: 'authenticated', user });
    } catch {
      clearToken();
      set({ status: 'anonymous', user: null });
    }
  },

  login: async (username, password) => {
    const token = await loginRequest(username, password);
    setToken(token);
    const user = await fetchMe();
    set({ status: 'authenticated', user });
  },

  // Registration does not return a token, so immediately log the new user in.
  register: async (username, password) => {
    await registerRequest(username, password);
    const token = await loginRequest(username, password);
    setToken(token);
    const user = await fetchMe();
    set({ status: 'authenticated', user });
  },

  logout: () => {
    clearToken();
    useChatStore.getState().reset();
    set({ status: 'anonymous', user: null });
  },
}));

// Any 401 on a protected request drops us back to the login screen.
setUnauthorizedHandler(() => useAuthStore.getState().logout());
