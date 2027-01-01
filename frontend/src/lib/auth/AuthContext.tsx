import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, ApiError, getToken, setToken } from "../api/client";
import type { SessionInfo } from "../api/types";

type AuthValue = {
  session: SessionInfo | null;
  loading: boolean;
  notice: string;
  refresh: () => Promise<void>;
  logout: () => void;
};

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [notice, setNotice] = useState("");

  const refresh = useCallback(async () => {
    if (!getToken()) {
      setSession(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const payload = await api<SessionInfo>("/v1/session");
      setSession(payload);
      setNotice("");
    } catch (err) {
      setSession(null);
      if (err instanceof ApiError && err.status === 401) {
        setNotice("Your session expired. Sign in again to continue.");
      } else {
        setNotice((err as Error).message);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const onExpired = () => {
      setSession(null);
      setNotice("Your session expired. Sign in again to continue.");
    };
    window.addEventListener("iw-session-expired", onExpired);
    return () => window.removeEventListener("iw-session-expired", onExpired);
  }, [refresh]);

  const value = useMemo(
    () => ({
      session,
      loading,
      notice,
      refresh,
      logout: () => {
        setToken(null);
        setSession(null);
        setNotice("");
      },
    }),
    [session, loading, notice, refresh],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("AuthProvider missing");
  return ctx;
}
