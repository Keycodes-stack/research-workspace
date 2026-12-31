"use client";

import { useCallback, useEffect, useRef } from "react";
import type { DocumentEditor } from "@syncfusion/ej2-react-documenteditor";

/**
 * Keep the whole page inside its container, always.
 *
 * A large document (the final research report is 60+ pages) is still laying
 * out when the editor's `created` event fires: pageCount reads 1 and a single
 * fit at that moment measures an unfinished layout, leaving the editor
 * at 100% zoom with the page cut on the right and a horizontal scrollbar.
 * So fitting is repeated until the layout settles (page count stable across
 * two checks), and the zoom is set directly from the measured viewer width
 * and the section page width, which does not depend on the editor's
 * internal layout state. Refit on container resize (thread/comments/sidebar
 * toggling, window resize) so no state ever shows a cut page.
 */
export function useFitPageWidth(
  getEditor: () => DocumentEditor | null,
  hostRef: React.RefObject<HTMLDivElement | null>,
  isReady: () => boolean,
) {
  const timers = useRef<ReturnType<typeof setTimeout>[]>([]);
  /* Callers pass inline closures, so their identities change on every parent
   * render (for example when the chat thread toggles). Keep the latest
   * closures in refs and expose stable callbacks below; otherwise the
   * ResizeObserver effect is torn down and recreated after the layout has
   * already changed, and its first callback treats the new width as the
   * baseline instead of a resize. */
  const getEditorRef = useRef(getEditor);
  const isReadyRef = useRef(isReady);
  getEditorRef.current = getEditor;
  isReadyRef.current = isReady;
  const lastWidthRef = useRef<number | null>(null);

  const fitWidth = useCallback(() => {
    const e = getEditorRef.current();
    const host = hostRef.current;
    if (!e || !host) return;
    try {
      /* The container only refreshes the editor's internal size on window
       * resize, so a host resize (thread/comments toggling) leaves stale
       * bounds: fitPage() then recomputes the old zoom and the page keeps
       * its old width with a horizontal scrollbar. Refresh the size first,
       * then set the zoom directly from the actual viewer viewport — never
       * fitPage(), which would override it from those same stale bounds. */
      e.resize();
      const viewer = host.querySelector<HTMLElement>('[id$="_viewerContainer"]');
      const width = viewer?.clientWidth || host.clientWidth;
      const pageWidthPt = e.selection?.sectionFormat?.pageWidth || 595.3; // A4
      if (width > 80 && pageWidthPt > 0) {
        // Page width in CSS pixels at 100% (points are 1/72 inch, CSS 96/inch).
        // The editor's scroll content is page width plus its 30px page-left
        // margin on both sides, so leave 68px: the content stays a few
        // pixels narrower than the viewport and no horizontal scrollbar
        // ever appears, in either direction of a resize.
        const zoom = Math.min(1.5, Math.max(0.2, (width - 68) / (pageWidthPt * (96 / 72))));
        if (Math.abs((e.zoomFactor || 1) - zoom) > 0.005) e.zoomFactor = zoom;
      }
    } catch { /* editor not ready */ }
  }, [hostRef]);

  /* Fit now, after the next frame, and repeatedly while a large document is
   * still laying out — stop once the page count is stable and the zoom has
   * settled, or after ~6s at the latest. */
  const fitSoon = useCallback(() => {
    fitWidth();
    requestAnimationFrame(() => fitWidth());
    for (const t of timers.current) clearTimeout(t);
    timers.current = [];
    let lastPages = -1;
    let stable = 0;
    const delays = [150, 400, 800, 1400, 2200, 3200, 4500, 6000];
    for (const delay of delays) {
      timers.current.push(setTimeout(() => {
        fitWidth();
        const pages = getEditorRef.current()?.pageCount ?? 0;
        stable = pages > 0 && pages === lastPages ? stable + 1 : 0;
        lastPages = pages;
        if (stable >= 2) {
          for (const t of timers.current) clearTimeout(t);
          timers.current = [];
          fitWidth();
        }
      }, delay));
    }
  }, [fitWidth]);

  useEffect(() => () => { for (const t of timers.current) clearTimeout(t); }, []);

  /* Container resize = thread/comments/sidebar/window changed: refit. */
  useEffect(() => {
    const host = hostRef.current;
    if (!host || typeof ResizeObserver === "undefined") return;
    if (lastWidthRef.current === null) lastWidthRef.current = host.clientWidth;
    const ro = new ResizeObserver(() => {
      const width = host.clientWidth;
      if (lastWidthRef.current !== null && Math.abs(width - lastWidthRef.current) < 2) return;
      lastWidthRef.current = width;
      if (isReadyRef.current()) fitSoon();
    });
    ro.observe(host);
    const onResize = () => { if (isReadyRef.current()) fitSoon(); };
    window.addEventListener("resize", onResize);
    return () => { ro.disconnect(); window.removeEventListener("resize", onResize); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fitSoon]);

  return { fitWidth, fitSoon };
}
