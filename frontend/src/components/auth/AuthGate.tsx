import { ReactNode, useEffect, useState } from "react";
import { getAuthConfig } from "../../api/auth";

/** Renders children only when the instance has auth enabled; otherwise renders `fallback`
 * (default: nothing). The single switch that keeps all sharing UI hidden on no-auth instances. */
export function AuthGate({ children, fallback = null }: { children: ReactNode; fallback?: ReactNode }) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  useEffect(() => { getAuthConfig().then((c) => setEnabled(c.auth_enabled)).catch(() => setEnabled(false)); }, []);
  if (enabled === null) return null;
  return <>{enabled ? children : fallback}</>;
}
