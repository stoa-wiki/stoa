# oss/design — stoa's canonical design tokens

**`tokens.css` is the single source of truth for stoa's palette + type.** It ships publicly with the
OSS app, so the public artifact is self-contained (no private dependency needed to render stoa).

## The rule: one source, imported inward — never copied

```
oss/design/tokens.css            ← THE canonical tokens (:root vars + @theme)   🌐 ships public
      ▲              ▲
      │ import       │ import
oss/frontend    any other surface
```

Every surface **imports** these tokens; **no surface forks the values.** A consumer depends
*inward* on this token file — the dependency only ever points inward (you import a color, not a
component), so it can never leak the other way.

- The **palette is deliberate** (fired-clay terracotta `#c25c34` + paper-ink + verdigris `#6a9488` +
  Fraunces serif — the "antiquity differentiator") and must not be relitigated. This file is the
  *code* source of truth that every surface consumes.
- The OSS app is shadcn/ui-based: **map** shadcn's names onto these tokens (e.g. `--primary: var(--accent)`),
  don't duplicate values.

## Status

The canonical file is landed here. **Wiring the app to import it** — remapping shadcn's names in
`oss/frontend` onto these tokens rather than duplicating values — is the ongoing
token-centralization work.
