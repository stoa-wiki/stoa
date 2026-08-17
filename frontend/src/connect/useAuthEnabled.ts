import { useEffect, useState } from "react";
import { getAuthConfig } from "../api/auth";

// Does THIS stoa run with authentication turned on? Powers the connect UI's decision to offer PAT
// minting. The rule is fail-SAFE: default to `true` — while the config is loading OR if the
// fetch errors, we assume auth is ON and keep showing the token control. We only report `false` once
// GET /api/auth/config has CONFIRMED auth is off (STOA_AUTH_MODE=none, the local docker default),
// where POST /api/auth/tokens returns 400 ("identity not persisted") — so minting there would offer a
// dead button. Hiding minting on a guess would be worse (a real auth-on stoa needs the token control),
// hence the asymmetry: hide only on a confirmed OFF, never on loading/error.
export function useAuthEnabled(): boolean {
  const [authEnabled, setAuthEnabled] = useState(true);
  useEffect(() => {
    let alive = true;
    getAuthConfig()
      .then((c) => { if (alive) setAuthEnabled(c.auth_enabled); })
      .catch(() => { /* keep the safe default (true) — never hide minting on an error */ });
    return () => { alive = false; };
  }, []);
  return authEnabled;
}
