import { Children, cloneElement, isValidElement, type ReactElement, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import { CiteMarker } from "@/components/patterns/CiteMarker";

/** Renders markdown text (headings, bold, lists, etc.) instead of showing it raw.
 * Used for chat answers and review summaries. Kept minimal — no raw HTML passthrough.
 *
 * Citation markers: chat answers cite sources with inline `[1]`, `[2]` markers that point at a
 * numbered Sources list. By default those are LITERAL text (so raw-source views and any consumer
 * without a click target stay byte-identical). Pass `onCiteClick` to opt in: each `[n]` in prose
 * becomes a clickable `.cite-marker` button (via {@link CiteMarker}) that fires the citation
 * number — a later task wires that to scroll the matching source into view. This mirrors
 * `WikiProse`'s components-override idiom, keeping the shared renderer plain unless asked. */
export function Markdown({
  children,
  onCiteClick,
}: {
  children: string;
  onCiteClick?: (n: number) => void;
}) {
  return (
    <div className="stoa-markdown">
      <ReactMarkdown components={onCiteClick ? citationComponents(onCiteClick) : undefined}>
        {children}
      </ReactMarkdown>
    </div>
  );
}

/** Prose containers whose text we scan for `[n]`. Recursion (below) reaches markers nested inside
 * emphasis/links within these, so `em`/`strong`/`a` don't need their own overrides. `code`/`pre`
 * are deliberately NOT overridden AND skipped during recursion, so `` `arr[1]` `` and fenced blocks
 * stay literal. Headings (`h1`–`h6`) are deliberately out of scope — citations never appear in
 * headings. Only these are installed, so the no-`onCiteClick` path renders with zero overrides.
 * Exported so the `td`/`th` branches can be regression-tested directly (the shared renderer has no
 * `remark-gfm`, so a markdown table stays literal text and can't reach those cell renderers). */
export function citationComponents(onCiteClick: (n: number) => void): Components {
  const wrap = (children: ReactNode) => splitCitations(children, onCiteClick);
  return {
    p: ({ node: _node, children, ...rest }) => <p {...rest}>{wrap(children)}</p>,
    li: ({ node: _node, children, ...rest }) => <li {...rest}>{wrap(children)}</li>,
    td: ({ node: _node, children, ...rest }) => <td {...rest}>{wrap(children)}</td>,
    th: ({ node: _node, children, ...rest }) => <th {...rest}>{wrap(children)}</th>,
  };
}

/** Walk an already-parsed markdown subtree and turn each `[n]` inside a *string* node into a
 * clickable {@link CiteMarker}, leaving everything else structurally intact. Recurses into nested
 * elements (so a marker inside **bold** or a table cell still becomes a button) but never descends
 * into `code`/`pre`, keeping code literal. Multi-digit (`[12]`) and adjacent (`[1][2]`) markers are
 * handled by the global regex; text with no marker is returned unchanged (byte-identical). */
function splitCitations(children: ReactNode, onCiteClick: (n: number) => void): ReactNode {
  return Children.map(children, (child) => {
    if (typeof child === "string") {
      const matches = [...child.matchAll(/\[(\d+)\]/g)];
      if (matches.length === 0) return child; // no marker → leave the text node untouched
      const parts: ReactNode[] = [];
      let last = 0;
      matches.forEach((m, i) => {
        const start = m.index ?? 0;
        if (start > last) parts.push(child.slice(last, start));
        parts.push(<CiteMarker key={i} n={Number(m[1])} onSelect={onCiteClick} />);
        last = start + m[0].length;
      });
      if (last < child.length) parts.push(child.slice(last));
      return parts;
    }
    if (isValidElement(child)) {
      // Keep inline code / fenced blocks literal — do NOT transform markers inside them.
      if (child.type === "code" || child.type === "pre") return child;
      const el = child as ReactElement<{ children?: ReactNode }>;
      if (el.props.children == null) return child;
      return cloneElement(el, undefined, splitCitations(el.props.children, onCiteClick));
    }
    return child;
  });
}
