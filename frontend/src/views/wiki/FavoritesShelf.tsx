import { useNavigate } from "react-router-dom";
import { FileText, Star } from "lucide-react";
import { EntityDot } from "@/components/patterns/EntityType";
import { sourceRoute } from "@/lib/deeplink";
import { slugify } from "@/lib/slug";
import type { FavoriteItem } from "@/api/types";

/**
 * The favorites shelf: the caller's starred Library items (pages/concepts/sources) as quick
 * chips. Clicking a chip opens the item (a concept/page → its wiki page; a source → its deep-link).
 * Renders nothing when the shelf is empty (no dead space). Shown at the top of the Wiki Overview.
 */
export function FavoritesShelf({ favorites, onOpenPage }: { favorites: FavoriteItem[]; onOpenPage: (path: string) => void }) {
  const navigate = useNavigate();
  if (favorites.length === 0) return null;

  const open = (f: FavoriteItem) => {
    if (f.item_type === "source") navigate(sourceRoute(f.brain_id, f.item_ref));
    else if (f.item_type === "page") onOpenPage(f.item_ref);
    else onOpenPage(`entities/${slugify(f.title || f.item_ref)}.md`); // concept
  };

  return (
    <section className="mb-6">
      <div className="key-label mb-2.5 flex items-center gap-1.5">
        <Star className="size-3.5" aria-hidden /> Favorites
      </div>
      <div className="flex flex-wrap gap-2">
        {favorites.map((f) => (
          <button
            key={`${f.item_type}:${f.item_ref}`}
            onClick={() => open(f)}
            className="inline-flex items-center gap-2 rounded-full border border-line-strong bg-card px-3.5 py-1.5 text-[13px] transition-colors hover:border-primary/40"
          >
            {f.item_type === "concept" ? (
              <EntityDot type={f.subtitle || "concept"} />
            ) : (
              <FileText className="size-3.5 text-muted-foreground" aria-hidden />
            )}
            {f.title || f.item_ref}
          </button>
        ))}
      </div>
    </section>
  );
}
