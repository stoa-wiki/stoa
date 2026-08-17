import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listFavorites, toggleFavorite } from "@/api/client";
import type { FavoriteItem } from "@/api/types";

/**
 * Favorites — the caller's starred Library items in a brain. `list` powers the favorites shelf;
 * `toggle` stars/unstars an item (page/concept/source) and refreshes both the shelf and any search
 * results (so a star lit in search shows up on the shelf and vice-versa). Resilient: a toggle failure
 * surfaces via the mutation's error state (the caller can retry) and never loses the surrounding view.
 */
export function useFavorites(brainId: string | null) {
  const qc = useQueryClient();

  const list = useQuery({
    queryKey: ["favorites", brainId],
    queryFn: () => listFavorites(brainId!),
    enabled: !!brainId,
  });

  const toggle = useMutation({
    mutationFn: ({ itemType, itemRef }: { itemType: string; itemRef: string }) =>
      toggleFavorite(brainId!, itemType, itemRef),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["favorites", brainId] });
      qc.invalidateQueries({ queryKey: ["library-search", brainId] });
    },
  });

  const favorites: FavoriteItem[] = list.data ?? [];
  const isFavorite = (itemType: string, itemRef: string) =>
    favorites.some((f) => f.item_type === itemType && f.item_ref === itemRef);

  return { favorites, isFavorite, toggle, isLoading: list.isLoading };
}
