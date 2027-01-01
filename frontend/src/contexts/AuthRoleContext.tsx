import { createContext, useContext, useMemo, type ReactNode } from "react";
import type { UserRole } from "../types/api";

interface AuthRoleContextValue {
  role: UserRole;
  canWrite: boolean;
}

const AuthRoleContext = createContext<AuthRoleContextValue>({
  role: "read_only",
  canWrite: false,
});

interface AuthRoleProviderProps {
  role: UserRole;
  children: ReactNode;
}

export function AuthRoleProvider({ role, children }: AuthRoleProviderProps) {
  const value = useMemo<AuthRoleContextValue>(
    () => ({
      role,
      canWrite: role !== "read_only",
    }),
    [role]
  );

  return <AuthRoleContext.Provider value={value}>{children}</AuthRoleContext.Provider>;
}

export function useUserRole(): UserRole {
  return useContext(AuthRoleContext).role;
}

export function useCanWrite(): boolean {
  return useContext(AuthRoleContext).canWrite;
}
