import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";

import { api, ApiFailure } from "../../lib/api";
import type { Profile } from "../../app/types";

interface AuthState {
  profile: Profile | null;
  loading: boolean;
  refresh: () => Promise<void>;
  signIn: (email: string, password: string) => Promise<ApiFailure | null>;
  signOut: () => Promise<void>;
  setProfile: (profile: Profile | null) => void;
}

const AuthContext = createContext<AuthState | null>(null);

/**
 * Session state, fetched once per page load (§16.11).
 *
 * A 403 from `/api/auth/me/` is **not** an error: it is the normal "no
 * session" answer, and treating it as a failure would show an error banner to
 * every logged-out visitor. Only other statuses would surface, and there are
 * none on this route by contract.
 */
export function AuthProvider({ children }: { children: React.ReactNode }): React.ReactElement {
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      setProfile(await api.get<Profile>("/api/auth/me/"));
    } catch {
      setProfile(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const signIn = useCallback(async (email: string, password: string) => {
    try {
      const next = await api.post<Profile>("/api/auth/login/", { email, password });
      setProfile(next);
      return null;
    } catch (error) {
      if (error instanceof ApiFailure) return error;
      throw error;
    }
  }, []);

  const signOut = useCallback(async () => {
    await api.post<void>("/api/auth/logout/");
    setProfile(null);
  }, []);

  const value = useMemo<AuthState>(
    () => ({ profile, loading, refresh, signIn, signOut, setProfile }),
    [profile, loading, refresh, signIn, signOut],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useOptionalAuth(): AuthState | null {
  return useContext(AuthContext);
}

export function useAuth(): AuthState {
  const context = useContext(AuthContext);
  if (context === null) {
    throw new Error("useAuth must be used inside <AuthProvider>");
  }
  return context;
}
