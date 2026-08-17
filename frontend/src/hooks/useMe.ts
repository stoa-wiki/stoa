import { useQuery } from "@tanstack/react-query";
import { getMe } from "@/api/auth";

/**
 * The instance-level "who am I" hook — the app's first use of INSTANCE-owner-ness (owner of the whole
 * stoa instance/operator, distinct from per-brain ownership, which is modeled separately via
 * `brain.shared`). Reads GET /auth/me and returns a flat, UI-friendly shape.
 *
 * Cache-friendly: identity is stable for a session, so we cache long (5 min) and
 * don't retry — this matches useOnboarding / useHostingEdition. Resilient default: while loading OR
 * on error, `isOwner` is FALSE, so an owner-only surface stays hidden until we positively know the
 * caller is the owner (never flash owner-only UI, never crash on a blip). In none-mode the backend
 * resolves the single operator as the implicit owner (is_owner=true), so a self-host operator sees
 * their owner-only surfaces exactly as expected.
 */
export function useMe(): { email: string; isOwner: boolean; source: string; loading: boolean } {
  const { data, isLoading } = useQuery({
    queryKey: ["me"],
    queryFn: getMe,
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
  return {
    email: data?.email ?? "",
    isOwner: data?.is_owner ?? false,
    source: data?.source ?? "",
    loading: isLoading,
  };
}
