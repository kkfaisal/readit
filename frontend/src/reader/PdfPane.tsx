import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import "react-pdf/dist/Page/TextLayer.css";
import type { Anchor, NewAnchor } from "../lib/api";

pdfjs.GlobalWorkerOptions.workerSrc = new URL("pdfjs-dist/build/pdf.worker.min.mjs", import.meta.url).toString();

export interface PdfPaneHandle {
  scrollToPage: (page: number) => void;
}

interface Props {
  url: string;
  anchors: Anchor[];
  activeAnchorId: string | null;
  pending: NewAnchor | null;
  onSelect: (selection: NewAnchor) => void;
  onOpenAnchor: (id: string) => void;
}

interface FloatingAsk {
  selection: NewAnchor;
  top: number;
  left: number;
}

type Rect = [number, number, number, number];

const MIN_AREA_PX = 12;

/** Merge the many small rectangles a text selection produces into one per line. */
function mergeLineRects(rects: Rect[]): Rect[] {
  const sorted = [...rects].sort((a, b) => a[1] - b[1] || a[0] - b[0]);
  const lines: Rect[] = [];
  for (const r of sorted) {
    const last = lines[lines.length - 1];
    if (last && Math.abs(last[1] - r[1]) < r[3] * 0.5) {
      const x1 = Math.min(last[0], r[0]);
      const y1 = Math.min(last[1], r[1]);
      const x2 = Math.max(last[0] + last[2], r[0] + r[2]);
      const y2 = Math.max(last[1] + last[3], r[1] + r[3]);
      lines[lines.length - 1] = [x1, y1, x2 - x1, y2 - y1];
    } else {
      lines.push([...r]);
    }
  }
  return lines;
}

export const PdfPane = forwardRef<PdfPaneHandle, Props>(function PdfPane(
  { url, anchors, activeAnchorId, pending, onSelect, onOpenAnchor },
  ref,
) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [numPages, setNumPages] = useState(0);
  const [width, setWidth] = useState(600);
  const [zoom, setZoom] = useState(1);
  const [areaMode, setAreaMode] = useState(false);
  const [floating, setFloating] = useState<FloatingAsk | null>(null);
  const [drag, setDrag] = useState<{ page: number; x0: number; y0: number; x1: number; y1: number } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Fit pages to the pane width.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(Math.max(320, el.clientWidth - 32)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useImperativeHandle(ref, () => ({
    scrollToPage: (page: number) => {
      const el = scrollRef.current?.querySelector(`[data-page="${page}"]`);
      el?.scrollIntoView({ behavior: "smooth", block: "start" });
    },
  }));

  // Scroll to the active selection when it changes (e.g. picked from the question list).
  useEffect(() => {
    const anchor = anchors.find((a) => a.id === activeAnchorId);
    if (!anchor) return;
    const pageEl = scrollRef.current?.querySelector<HTMLElement>(`[data-page="${anchor.page}"]`);
    const scroller = scrollRef.current;
    if (!pageEl || !scroller) return;
    const y = anchor.rects[0]?.[1] ?? 0;
    const target = pageEl.offsetTop + y * pageEl.clientHeight - 80;
    if (Math.abs(scroller.scrollTop - target) > scroller.clientHeight * 0.6) {
      scroller.scrollTo({ top: target, behavior: "smooth" });
    }
  }, [activeAnchorId, anchors]);

  // ---------------------------------------------------------------- text selection

  /** The saved selection under the pointer, if any (highlights do not block text selection). */
  const anchorAt = useCallback(
    (e: React.MouseEvent): string | null => {
      const pageEl = (e.target as Element).closest<HTMLElement>("[data-page]");
      if (!pageEl) return null;
      const box = pageEl.getBoundingClientRect();
      const x = (e.clientX - box.left) / box.width;
      const y = (e.clientY - box.top) / box.height;
      const page = Number(pageEl.dataset.page);
      const hit = anchors.find(
        (a) => a.page === page && a.rects.some(([rx, ry, rw, rh]) => x >= rx && x <= rx + rw && y >= ry - 0.003 && y <= ry + rh + 0.003),
      );
      return hit?.id ?? null;
    },
    [anchors],
  );

  const [hoverAnchor, setHoverAnchor] = useState<string | null>(null);
  const onMouseMove = (e: React.MouseEvent) => {
    if (areaMode || e.buttons) return;
    const id = anchorAt(e);
    if (id !== hoverAnchor) setHoverAnchor(id);
  };

  const onMouseUp = useCallback((e: React.MouseEvent) => {
    if (areaMode) return;
    const sel = window.getSelection();
    const text = sel?.toString().replace(/\s+/g, " ").trim() ?? "";
    if (!sel || sel.rangeCount === 0 || text.length < 2) {
      setFloating(null);
      // A plain click on a highlighted passage or area opens its questions.
      const hit = anchorAt(e);
      if (hit) onOpenAnchor(hit);
      return;
    }
    const range = sel.getRangeAt(0);
    const startEl = (range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement) as Element | null;
    const pageEl = startEl?.closest<HTMLElement>("[data-page]");
    const scroller = scrollRef.current;
    if (!pageEl || !scroller) return;
    const box = pageEl.getBoundingClientRect();
    const rects = Array.from(range.getClientRects())
      .filter((r) => r.width > 1 && r.height > 1 && r.top >= box.top - 2 && r.bottom <= box.bottom + 2)
      .map((r) => [(r.left - box.left) / box.width, (r.top - box.top) / box.height, r.width / box.width, r.height / box.height] as Rect);
    if (!rects.length) return;
    const merged = mergeLineRects(rects);
    const last = range.getClientRects()[range.getClientRects().length - 1];
    const sbox = scroller.getBoundingClientRect();
    setFloating({
      selection: { kind: "text", page: Number(pageEl.dataset.page), rects: merged, quote: text.slice(0, 8000) },
      top: last.bottom - sbox.top + scroller.scrollTop + 6,
      left: Math.min(last.right - sbox.left, sbox.width - 150),
    });
  }, [areaMode, anchorAt, onOpenAnchor]);

  const askFloating = () => {
    if (!floating) return;
    onSelect(floating.selection);
    setFloating(null);
    window.getSelection()?.removeAllRanges();
  };

  // ---------------------------------------------------------------- area selection

  const pagePoint = (e: React.MouseEvent, pageEl: HTMLElement) => {
    const r = pageEl.getBoundingClientRect();
    return { x: Math.min(Math.max(e.clientX - r.left, 0), r.width), y: Math.min(Math.max(e.clientY - r.top, 0), r.height) };
  };

  const startArea = (e: React.MouseEvent<HTMLDivElement>, page: number) => {
    if (!areaMode || e.button !== 0) return;
    e.preventDefault();
    const p = pagePoint(e, e.currentTarget);
    setDrag({ page, x0: p.x, y0: p.y, x1: p.x, y1: p.y });
  };

  const moveArea = (e: React.MouseEvent<HTMLDivElement>, page: number) => {
    if (!drag || drag.page !== page) return;
    const p = pagePoint(e, e.currentTarget);
    setDrag({ ...drag, x1: p.x, y1: p.y });
  };

  const endArea = (e: React.MouseEvent<HTMLDivElement>, page: number) => {
    if (!drag || drag.page !== page) return;
    const pageEl = e.currentTarget;
    const x = Math.min(drag.x0, drag.x1);
    const y = Math.min(drag.y0, drag.y1);
    const w = Math.abs(drag.x1 - drag.x0);
    const h = Math.abs(drag.y1 - drag.y0);
    setDrag(null);
    if (w < MIN_AREA_PX || h < MIN_AREA_PX) return;
    const canvas = pageEl.querySelector("canvas");
    if (!canvas) return;
    // Crop from the rendered page canvas (it may be larger than CSS pixels on high-DPI screens).
    const sx = canvas.width / pageEl.clientWidth;
    const sy = canvas.height / pageEl.clientHeight;
    const out = document.createElement("canvas");
    const scale = Math.min(1, 1600 / Math.max(w * sx, h * sy)); // keep images a sensible size
    out.width = Math.round(w * sx * scale);
    out.height = Math.round(h * sy * scale);
    out.getContext("2d")?.drawImage(canvas, x * sx, y * sy, w * sx, h * sy, 0, 0, out.width, out.height);
    const text = textInArea(pageEl, x, y, w, h);
    onSelect({
      kind: "area",
      page,
      rects: [[x / pageEl.clientWidth, y / pageEl.clientHeight, w / pageEl.clientWidth, h / pageEl.clientHeight]],
      quote: text || null,
      image: out.toDataURL("image/png"),
    });
    setAreaMode(false);
  };

  // ---------------------------------------------------------------- render

  const pageWidth = Math.round(width * zoom);

  return (
    <div className="pdf-pane">
      <div className="pdf-toolbar">
        <span className="pane-title">Paper</span>
        <button
          type="button"
          className={areaMode ? "" : "secondary"}
          onClick={() => {
            setAreaMode(!areaMode);
            setFloating(null);
          }}
          title="Drag a box around a figure, table or formula to ask about it"
        >
          {areaMode ? "Drag over the area… (Esc to cancel)" : "▭ Select area"}
        </button>
        <span className="muted small-text">{areaMode ? "" : "Or select text to ask about it"}</span>
        <span className="grow" />
        <button type="button" className="secondary" onClick={() => setZoom((z) => Math.max(0.5, z - 0.15))} aria-label="Zoom out">
          −
        </button>
        <span className="small-text">{Math.round(zoom * 100)}%</span>
        <button type="button" className="secondary" onClick={() => setZoom((z) => Math.min(2.5, z + 0.15))} aria-label="Zoom in">
          +
        </button>
      </div>
      <div
        className={`pdf-scroll ${areaMode ? "area-mode" : ""} ${hoverAnchor ? "over-anchor" : ""}`}
        ref={scrollRef}
        onMouseUp={onMouseUp}
        onMouseMove={onMouseMove}
        onMouseLeave={() => setHoverAnchor(null)}
        onKeyDown={(e) => e.key === "Escape" && setAreaMode(false)}
        tabIndex={-1}
      >
        {loadError && <p className="error">{loadError}</p>}
        <Document
          file={url}
          onLoadSuccess={(doc) => setNumPages(doc.numPages)}
          onLoadError={(e) => setLoadError(`The PDF could not be shown (${e.message}).`)}
          loading={<p className="muted">Opening the PDF…</p>}
        >
          {Array.from({ length: numPages }, (_, i) => i + 1).map((page) => (
            <div
              key={page}
              className="pdf-page"
              data-page={page}
              onMouseDown={(e) => startArea(e, page)}
              onMouseMove={(e) => moveArea(e, page)}
              onMouseUp={(e) => endArea(e, page)}
            >
              <Page pageNumber={page} width={pageWidth} renderAnnotationLayer={false} loading="" />
              {anchors
                .filter((a) => a.page === page)
                .map((a) => (
                  <div key={a.id}>
                    {a.rects.map((r, i) => (
                      <div
                        key={i}
                        className={`hl ${a.kind} ${a.id === activeAnchorId ? "active" : ""} ${a.id === hoverAnchor ? "hover" : ""}`}
                        style={{ left: `${r[0] * 100}%`, top: `${r[1] * 100}%`, width: `${r[2] * 100}%`, height: `${r[3] * 100}%` }}
                      />
                    ))}
                    <button
                      type="button"
                      className={`hl-marker ${a.id === activeAnchorId ? "active" : ""}`}
                      style={{ top: `${(a.rects[0]?.[1] ?? 0) * 100}%` }}
                      onClick={() => onOpenAnchor(a.id)}
                      title="Open your questions about this (or click the highlight)"
                      aria-label={`Open your questions about this ${a.kind === "area" ? "area" : "passage"}`}
                    >
                      ?
                    </button>
                  </div>
                ))}
              {pending?.page === page &&
                pending.rects.map((r, i) => (
                  <div
                    key={`pending-${i}`}
                    className="hl pending"
                    style={{ left: `${r[0] * 100}%`, top: `${r[1] * 100}%`, width: `${r[2] * 100}%`, height: `${r[3] * 100}%` }}
                  />
                ))}
              {drag?.page === page && (
                <div
                  className="drag-box"
                  style={{
                    left: Math.min(drag.x0, drag.x1),
                    top: Math.min(drag.y0, drag.y1),
                    width: Math.abs(drag.x1 - drag.x0),
                    height: Math.abs(drag.y1 - drag.y0),
                  }}
                />
              )}
              <span className="page-no">{page}</span>
            </div>
          ))}
        </Document>
        {floating && (
          <button type="button" className="ask-float" style={{ top: floating.top, left: floating.left }} onMouseUp={(e) => e.stopPropagation()} onClick={askFloating}>
            Ask about this
          </button>
        )}
      </div>
    </div>
  );
});

/** Text from the PDF text layer that lies inside the dragged area (helps the model). */
function textInArea(pageEl: HTMLElement, x: number, y: number, w: number, h: number): string {
  const box = pageEl.getBoundingClientRect();
  const parts: string[] = [];
  pageEl.querySelectorAll<HTMLElement>(".textLayer span").forEach((span) => {
    const r = span.getBoundingClientRect();
    const cx = r.left - box.left + r.width / 2;
    const cy = r.top - box.top + r.height / 2;
    if (cx >= x && cx <= x + w && cy >= y && cy <= y + h && span.textContent) parts.push(span.textContent);
  });
  return parts.join(" ").replace(/\s+/g, " ").trim().slice(0, 4000);
}
