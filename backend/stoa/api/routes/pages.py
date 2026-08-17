import mimetypes
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from sqlalchemy import select

from stoa.api.deps import get_session, get_storage_dep
from stoa.api.schemas import (
    LogEntryOut, PageBacklinkOut, PageDetailOut, PageLinkOut, PageSummaryOut,
    SourceContentOut, SourceDetailOut, SourcePassageOut,
)
from stoa.auth.deps import require_brain
from stoa.bundle.layout import uri_to_key
from stoa.models import Chunk, Page, Source
from stoa.repository import (
    get_page_by_path, list_events, list_pages, page_backlinks,
    page_outgoing_links,
)

router = APIRouter()


def _title(page: Page) -> str:
    """A human title for a page: its first markdown `# ` heading, else its filename stem."""
    for line in page.body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    stem = page.path.rsplit("/", 1)[-1]
    return stem[:-3] if stem.endswith(".md") else stem


def _iso(dt) -> str:
    return dt.isoformat() if dt is not None else ""


@router.get("/brains/{brain_id}/pages", response_model=list[PageSummaryOut])
def list_brain_pages(bid: uuid.UUID = Depends(require_brain("read")),
                     session: Session = Depends(get_session)) -> list[PageSummaryOut]:
    """The live catalog of every page in the brain (the index.md equivalent)."""
    return [PageSummaryOut(path=p.path, kind=p.kind, title=_title(p), updated_at=_iso(p.updated_at))
            for p in list_pages(session, bid)]


@router.get("/brains/{brain_id}/pages/by-path", response_model=PageDetailOut)
def get_page(bid: uuid.UUID = Depends(require_brain("read")), path: str = Query(...),
             session: Session = Depends(get_session)) -> PageDetailOut:
    """A single page's body plus its outgoing [[wikilinks]] and resolved backlinks.
    `path` is a query param because page paths contain slashes (e.g. entities/alice.md)."""
    page = get_page_by_path(session, bid, path)
    if page is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="page not found")
    links = [PageLinkOut(target_path=l.target_path, resolved=l.resolved_page_id is not None)
             for l in page_outgoing_links(session, page.id)]
    backlinks = [PageBacklinkOut(path=p.path, title=_title(p))
                 for p in page_backlinks(session, page.id)]
    return PageDetailOut(path=page.path, kind=page.kind, title=_title(page), body=page.body,
                         updated_at=_iso(page.updated_at), links=links, backlinks=backlinks)


@router.get("/brains/{brain_id}/sources/{source_id}", response_model=SourceDetailOut)
def get_source_detail(source_id: str, bid: uuid.UUID = Depends(require_brain("read")),
                      session: Session = Depends(get_session)) -> SourceDetailOut:
    """Deep-link target — a source's metadata + its passages (chunks), so the ask response's
    `stoa_url` ("view in stoa") opens the exact source in-app. `require_brain` scopes to a brain the
    caller can see; we additionally require the source to belong to THAT brain (the path brain_id) so
    a source id from another brain can never resolve here (no cross-tenant leak). The passages are the
    denoised text stoa extracted (ordinal-keyed for the #passage-{n} anchor); the raw upload is
    untouched on disk. 404 when the source is missing or not in this brain."""
    try:
        sid = uuid.UUID(source_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
    src = session.get(Source, sid)
    if src is None or src.brain_id != bid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
    passages = [
        SourcePassageOut(ordinal=int(c.ordinal or 0), text=c.text)
        for c in session.execute(
            select(Chunk).where(Chunk.source_id == sid).order_by(Chunk.ordinal)
        ).scalars()
    ]
    return SourceDetailOut(id=str(src.id), brain_id=str(src.brain_id), title=src.title,
                           description=src.description or "", content_type=src.content_type or "",
                           status=src.status or "", passages=passages)


_MAX_CONTENT_BYTES = 200_000


def _capped(sid, variant, fmt, text, note=None):
    """Bound the served body to ~200KB so the reader never streams a huge document into the SPA;
    when we trim, say so in the note (honest degradation — no silent truncation)."""
    truncated = len(text.encode()) > _MAX_CONTENT_BYTES
    if truncated:
        text = text.encode()[:_MAX_CONTENT_BYTES].decode("utf-8", "ignore")
        note = (note + " " if note else "") + "Truncated — this document is large."
    return SourceContentOut(source_id=sid, variant=variant, format=fmt, text=text,
                            truncated=truncated, note=note)


@router.get("/brains/{brain_id}/sources/{source_id}/content", response_model=SourceContentOut)
def get_source_content(source_id: str, variant: str = "denoised",
                       bid: uuid.UUID = Depends(require_brain("read")),
                       session: Session = Depends(get_session),
                       storage=Depends(get_storage_dep)) -> SourceContentOut:
    """Reader body for the Denoised/Raw toggle. `variant=denoised` (default) serves the cleaned
    markdown, degrading gracefully: denoised_md → converted_md → passages (chunks) → description, each
    step noted. `variant=raw` serves the untouched original; a binary original (a PDF/image that isn't
    UTF-8 text) returns a typed note instead of raw bytes. Brain-scoped like get_source_detail — 404
    on an unknown or foreign source (no cross-tenant leak)."""
    try:
        sid = uuid.UUID(source_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
    src = session.get(Source, sid)
    if src is None or src.brain_id != bid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")

    def _read(uri):
        # ingest persists the scheme-prefixed value put() RETURNS (file://KEY / s3://BUCKET/KEY),
        # but storage.get() expects a BARE key — normalize through uri_to_key() so a real
        # Filesystem/S3 provider resolves it (a fake keyed on verbatim strings hid this → prod 502).
        try:
            return storage.get(uri_to_key(uri)).decode("utf-8")
        except UnicodeDecodeError:
            return None                 # binary sentinel — caller decides how to surface it
        except Exception:
            raise HTTPException(status_code=502, detail="Couldn't read the stored file.")

    if variant == "raw":
        if not src.storage_uri:
            return SourceContentOut(source_id=source_id, variant="raw", format="text", text="",
                                    note="No raw original stored.")
        text = _read(src.storage_uri)
        if text is None:
            return SourceContentOut(source_id=source_id, variant="raw", format="text", text="",
                                    is_binary=True,
                                    note="This original is a binary file (e.g. a PDF); switch to Denoised for the extracted text.")
        return _capped(source_id, "raw", "text", text)

    # denoised (default): fallback chain denoised_md → converted_md → passages → description
    for uri, fmt, note in ((src.denoised_md_uri, "markdown", None),
                           (src.converted_md_uri, "markdown", "Showing the converted text — no denoised version was stored.")):
        if uri:
            text = _read(uri)
            if text is not None:
                return _capped(source_id, "denoised", fmt, text, note)
    chunks = session.execute(
        select(Chunk).where(Chunk.source_id == src.id).order_by(Chunk.ordinal)
    ).scalars().all()
    if chunks:
        return _capped(source_id, "denoised", "text", "\n\n".join(c.text for c in chunks),
                       "Showing the extracted passages — no denoised document was stored.")
    return SourceContentOut(source_id=source_id, variant="denoised", format="text",
                            text=src.description or "", note="Only a short description is available for this source.")


def _safe_filename(title: str | None) -> str:
    """Strip CR/LF/quotes/backslashes so a Source.title can never inject a Content-Disposition
    header (a title is user/agent-supplied). Fall back to a generic name if nothing survives."""
    cleaned = "".join(c for c in (title or "") if c not in '"\\\r\n').strip()
    return cleaned or "download"


@router.get("/brains/{brain_id}/sources/{source_id}/raw")
def get_source_raw(source_id: str, bid: uuid.UUID = Depends(require_brain("read")),
                   session: Session = Depends(get_session),
                   storage=Depends(get_storage_dep)) -> Response:
    """Reader — the raw-file download for a BINARY original (a PDF/image the Denoised/Raw text
    reader can't render inline). Serves the untouched stored bytes as an `attachment` (download, not
    inline-render — an inline HTML/SVG original could XSS, so we force download + `nosniff`). The
    media type is guessed from the filename extension (`content_type` is the inferred GENRE, not a
    MIME type). Brain-scoped exactly like get_source_content — 404 on an unknown/foreign source (no
    cross-tenant leak); 502 when the stored file can't be read. Bytes flow through storage.get()
    (never a raw file open), so the FilesystemStorage `_full` traversal guard applies."""
    try:
        sid = uuid.UUID(source_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
    src = session.get(Source, sid)
    if src is None or src.brain_id != bid:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="source not found")
    if not src.storage_uri:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no raw original stored")
    try:
        # ingest persists the scheme-prefixed value put() RETURNS (file://KEY / s3://BUCKET/KEY);
        # storage.get() wants the BARE key — normalize via uri_to_key() or a real provider 502s.
        data = storage.get(uri_to_key(src.storage_uri))
    except Exception:
        raise HTTPException(status_code=502, detail="Couldn't read the stored file.")
    filename = _safe_filename(src.title)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return Response(
        content=data,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/brains/{brain_id}/log", response_model=list[LogEntryOut])
def get_log(bid: uuid.UUID = Depends(require_brain("read")),
            session: Session = Depends(get_session)) -> list[LogEntryOut]:
    """The live brain timeline (the log.md equivalent): events newest-first."""
    return [LogEntryOut(ts=_iso(e.ts), kind=e.kind, summary=e.summary)
            for e in list_events(session, bid)]
