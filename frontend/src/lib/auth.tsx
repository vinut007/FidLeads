import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { ReactNode } from "react";
import { api, tokens } from "./api";
import type { Me } from "./types";

interface AuthState {
  me: Me | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  guestRedeem: (code: string) => Promise<void>;
  register: (input: {
    email: string;
    password: string;
    full_name: string;
    organization_name?: string;
  }) => Promise<void>;
  logout: () => Promise<void>;
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const refreshMe = useCallback(async () => {
    if (!tokens.access) {
      setMe(null);
      return;
    }
    try {
      const data = await api<Me>("/auth/me");
      setMe(data);
    } catch {
      setMe(null);
      tokens.clear();
    }
  }, []);

  useEffect(() => {
    (async () => {
      await refreshMe();
      setLoading(false);
    })();
  }, [refreshMe]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api<{ access_token: string; refresh_token: string }>("/auth/login", {
      method: "POST",
      auth: false,
      body: JSON.stringify({ email, password }),
    });
    tokens.set(res.access_token, res.refresh_token);
    await refreshMe();
  }, [refreshMe]);

  const register = useCallback(
    async (input: {
      email: string;
      password: string;
      full_name: string;
      organization_name?: string;
    }) => {
      const res = await api<{ access_token: string; refresh_token: string }>("/auth/register", {
        method: "POST",
        auth: false,
        body: JSON.stringify(input),
      });
      tokens.set(res.access_token, res.refresh_token);
      await refreshMe();
    },
    [refreshMe]
  );

  const guestRedeem = useCallback(async (code: string) => {
    const res = await api<{ access_token: string; refresh_token: string }>("/auth/guest-redeem", {
      method: "POST",
      auth: false,
      body: JSON.stringify({ code }),
    });
    tokens.set(res.access_token, res.refresh_token);
    await refreshMe();
  }, [refreshMe]);

  const logout = useCallback(async () => {
    try {
      if (tokens.refresh) {
        await api("/auth/logout", {
          method: "POST",
          auth: false,
          body: JSON.stringify({ refresh_token: tokens.refresh }),
        });
      }
    } catch {
      /* best effort */
    }
    tokens.clear();
    setMe(null);
  }, []);

  const value = useMemo(
    () => ({ me, loading, login, register, guestRedeem, logout, refreshMe }),
    [me, loading, login, register, guestRedeem, logout, refreshMe]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
