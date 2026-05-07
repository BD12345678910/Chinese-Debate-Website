import { createContext, useContext, useEffect, useState, ReactNode } from "react";
import { api } from "../api";

type User = { id: number; email: string };

type AuthCtx = {
  user: User | null;
  login: (email: string, password: string) => Promise<void>;
  signup: (email: string, password: string) => Promise<void>;
  logout: () => void;
};

const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);

  useEffect(() => {
    const raw = localStorage.getItem("user");
    if (raw) setUser(JSON.parse(raw));
  }, []);

  const persist = (token: string, u: User) => {
    localStorage.setItem("jwt", token);
    localStorage.setItem("user", JSON.stringify(u));
    setUser(u);
  };

  const value: AuthCtx = {
    user,
    login: async (email, password) => {
      const r = await api.login(email, password);
      persist(r.access_token, { id: r.user_id, email: r.email });
    },
    signup: async (email, password) => {
      const r = await api.signup(email, password);
      persist(r.access_token, { id: r.user_id, email: r.email });
    },
    logout: () => {
      localStorage.removeItem("jwt");
      localStorage.removeItem("user");
      setUser(null);
    },
  };

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth() {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
