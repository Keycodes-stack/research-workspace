"use client";

import "@syncfusion/ej2-tailwind3-theme/styles/document-editor-container/index.css";
import { useEffect, useRef, useState } from "react";
import { registerLicense } from "@syncfusion/ej2-base";
import {
  DocumentEditorContainerComponent,
  Ribbon,
  Toolbar,
  type CommentElementBox,
  type DocumentEditor,
} from "@syncfusion/ej2-react-documenteditor";
import { File02, MessageTextSquare02, PresentationChart01 } from "@untitledui/icons";
import { BinocularsIcon } from "@hugeicons/core-free-icons";
import Icon, { huge, untitled, type AnyIcon } from "@/components/v2/dashboard/Icon";
import CommentsPanel from "@/components/v2/workspace/CommentsPanel";
import { INITIAL_SFDT } from "@/lib/v2/workspaceSfdt";
import { CURRENT_USER, type Comment } from "@/lib/v2/workspaceDoc";
import { markdownToSfdt } from "@/lib/v2/tiptapToSfdt";
import { api, ApiError } from "@/lib/api";
import type { DecisionReport } from "@/lib/types";

DocumentEditorContainerComponent.Inject(Toolbar, Ribbon);

/* Same licence handling as the work package editor: without a key the editor
   works and shows Syncfusion's trial notice — never hidden. */
const LICENSE = process.env.NEXT_PUBLIC_SYNCFUSION_LICENSE_KEY;
if (LICENSE) registerLicense(LICENSE);

const RAIL: { id: "comments" | "review" | "document" | "present"; label: string; icon: AnyIcon }[] = [
  { id: "comments", label: "Comments", icon: untitled(MessageTextSquare02) },
  { id: "review", label: "Track changes", icon: huge(BinocularsIcon) },
  { id: "document", label: "Formatting pane", icon: untitled(File02) },
  { id: "present", label: "Read-only view", icon: untitled(PresentationChart01) },
];

const fmtTime = (iso: string) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
};

/**
 * The final document in the same Syncfusion Word editor as the work package
 * Workspace (File/Home/Insert/Layout ribbon, comments side panel, dark rail).
 * Opens the edited SFDT copy when one exists, otherwise the stored document
 * converted from Markdown. Edits autosave like the work package document;
 * editing an approved version saves as a new draft version server-side, so
 * the approved original is never overwritten (onSaved receives that draft).
 */
export default function FinalDocEditor({ projectId, report, documentText, onSaved }: {
  projectId: string;
  report: DecisionReport;
  documentText: string;
  onSaved: (report: DecisionReport, createdNewVersion: boolean) => void;
}) {
  const ref = useRef<DocumentEditorContainerComponent | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ready = useRef(false);
  const quotes = useRef<Record<string, string>>({});
  const reportIdRef = useRef(report.id);
  const versionRef = useRef(report.edited_version ?? 0);
  const lastSaved = useRef("");
  const savingRef = useRef(false);
  const saveQueuedRef = useRef(false);
  const [status, setStatus] = useState<"saved" | "saving" | "unsaved" | "conflict">("saved");
  const [comments, setComments] = useState<Comment[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [draftQuote, setDraftQuote] = useState<string | null>(null);
  const draftRef = useRef<string | null>(null);
  const [panel, setPanel] = useState(false);
  const hostRef = useRef<HTMLDivElement | null>(null);
  const [rebuild, setRebuild] = useState(0);
  const rebuildSave = useRef(false);
  const [tracking, setTracking] = useState(false);
  const [props, setProps] = useState(false);
  const [readOnly, setReadOnly] = useState(false);
  const linkingRef = useRef(false);

  /* An edited copy saved by the old conversion has table rows as "a | b"
   * paragraphs and no real tables; offer rebuilding it from the document. */
  const oldStyleCopy = !!report.edited_sfdt
    && !report.edited_sfdt.includes("tableFormat")
    && report.edited_sfdt.includes(" | ");
  const initialSfdt = rebuild > 0 || !report.edited_sfdt
    ? markdownToSfdt(documentText)
    : report.edited_sfdt;

  const de = (): DocumentEditor | null => ref.current?.documentEditor ?? null;
  const boxes = (): CommentElementBox[] => de()?.documentHelper.comments ?? [];
  const findBox = (id: string) => boxes().find((b) => b.commentId === id);
  const hidePane = () => { const e = de(); if (e && e.showComments) e.showComments = false; };

  const sync = () => setComments(boxes().map((b) => ({
    id: b.commentId, author: b.author, avatar: "", time: fmtTime(b.date),
    quote: quotes.current[b.commentId] ?? "", body: b.text, resolved: b.isResolved,
    replies: b.replyComments.map((r) => ({
      id: r.commentId, author: r.author, avatar: "", time: fmtTime(r.date), body: r.text,
    })),
  })));

  const readQuotes = () => {
    const e = de();
    if (!e) return;
    for (const b of boxes()) {
      try { e.selection.selectComment(b); quotes.current[b.commentId] = e.selection.text.trim(); }
      catch { /* comment without a range */ }
    }
    e.selection.moveToDocumentStart();
    hidePane();
  };

  const save = async () => {
    if (savingRef.current) { saveQueuedRef.current = true; return; }
    savingRef.current = true;
    try {
      for (;;) {
        const e = de();
        if (!e) return;
        const body = e.serialize();
        if (body === lastSaved.current) {
          setStatus("saved");
        } else {
          setStatus("saving");
          try {
            const res = await api.saveFinalDocumentEdit(
              projectId, reportIdRef.current, body, versionRef.current);
            reportIdRef.current = res.report.id;
            versionRef.current = res.report.edited_version ?? versionRef.current + 1;
            lastSaved.current = body;
            setStatus("saved");
            onSaved(res.report, res.created_new_version);
          } catch (err) {
            setStatus(err instanceof ApiError && err.status === 409 ? "conflict" : "unsaved");
          }
        }
        if (!saveQueuedRef.current) return;
        saveQueuedRef.current = false;
      }
    } finally {
      savingRef.current = false;
    }
  };

  const scheduleSave = () => {
    setStatus("saving");
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void save(), 700);
  };

  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);

  const fitWidth = () => {
    try { de()?.fitPage("FitPageWidth"); } catch { /* editor not ready */ }
  };

  /* Refit now and again after layout settles — thread/comments toggling
   * animates the grid, and a single immediate fit can measure the old width
   * and leave text cut on the right. */
  const fitSoon = () => {
    fitWidth();
    requestAnimationFrame(() => fitWidth());
    setTimeout(() => fitWidth(), 350);
  };

  /* Evidence tags and source URLs are plain text in the stored document, so
   * links are applied in the editor after open (same approach as finding
   * links in the work package editor): "Evidence 048" opens the project
   * evidence page, a bare https URL opens the source. Display text is never
   * rewritten, already-linked text is skipped, and linking never triggers
   * an autosave (it must not turn an approved version into a draft). */
  const applyLinks = () => {
    const e = de();
    if (!e) return;
    const urls = [...new Set(documentText.match(/https?:\/\/[^\s|)]+/g) ?? [])]
      .map((u) => u.replace(/[.,;]+$/, ""));
    const tags = [...new Set(documentText.match(/Evidence \d{3}/g) ?? [])];
    const evidenceUrl = `${window.location.origin}/projects/${projectId}/evidence`;
    linkingRef.current = true;
    try {
      const linkAll = (text: string, url: string) => {
        try {
          e.search.findAll(text);
          const results = e.search.searchResults;
          if (!results) return;
          for (let i = results.length - 1; i >= 0; i--) {
            try {
              results.index = i;
              results.navigate();
              if (e.selection.getHyperlinkField()) continue;
              e.editor.insertHyperlink(url, text);
            } catch { /* one occurrence failing must not stop the rest */ }
          }
        } catch { /* text not found */ }
      };
      for (const url of urls) linkAll(url, url);
      for (const tag of tags) linkAll(tag, evidenceUrl);
    } finally {
      try {
        e.search.clearSearchHighlight();
        e.selection.moveToDocumentStart();
      } catch { /* editor gone */ }
      linkingRef.current = false;
      lastSaved.current = e.serialize();
    }
  };

  const onCreated = () => {
    const c = ref.current;
    if (!c) return;
    try { c.documentEditor.open(initialSfdt); }
    catch { c.documentEditor.open(INITIAL_SFDT); }
    c.documentEditor.documentName = "Final document";
    c.documentEditor.useCtrlClickToFollowHyperlink = false;
    c.ribbon?.showTab("Developer", false);
    applyLinks();
    fitSoon();
    lastSaved.current = c.documentEditor.serialize();
    readQuotes();
    sync();
    setActiveId(boxes().find((b) => !b.isResolved)?.commentId ?? null);
    ready.current = true;
    if (rebuildSave.current) {
      rebuildSave.current = false;
      lastSaved.current = "";
      scheduleSave();
    }
  };

  /* Keep the whole page inside the container: refit when it resizes
   * (thread open/close, window resize) so text is never cut on the right. */
  useEffect(() => {
    const host = hostRef.current;
    if (!host || typeof ResizeObserver === "undefined") return;
    let first = true;
    const ro = new ResizeObserver(() => {
      if (first) { first = false; return; }
      if (ready.current) fitSoon();
    });
    ro.observe(host);
    const onResize = () => { if (ready.current) fitSoon(); };
    window.addEventListener("resize", onResize);
    return () => { ro.disconnect(); window.removeEventListener("resize", onResize); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /* Comments/properties panels shrink the editor; refit after they toggle. */
  useEffect(() => {
    if (ready.current) fitSoon();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel, props]);

  const onChange = () => {
    if (!ready.current || linkingRef.current) return;
    hidePane();
    sync();
    scheduleSave();
  };

  const onSelection = () => {
    if (draftRef.current === null) return;
    const t = de()?.selection.text.trim() ?? "";
    if (t) { draftRef.current = t; setDraftQuote(t); }
  };

  const startNew = () => {
    setPanel(true);
    const t = de()?.selection.text.trim() ?? "";
    draftRef.current = t;
    setDraftQuote(t);
  };
  const cancelNew = () => { draftRef.current = null; setDraftQuote(null); };
  const create = (body: string) => {
    const e = de();
    if (!e || !e.selection.text.trim()) return;
    const before = new Set(boxes().map((b) => b.commentId));
    const quote = e.selection.text.trim();
    e.editor.insertComment(body, { author: CURRENT_USER.name, dateTime: new Date() });
    const added = boxes().find((b) => !before.has(b.commentId));
    if (added) { quotes.current[added.commentId] = quote; setActiveId(added.commentId); }
    hidePane(); cancelNew(); sync(); scheduleSave();
  };
  const reply = (id: string, body: string) => {
    const e = de(); const b = findBox(id);
    if (!e || !b) return;
    e.editor.replyComment(b, body);
    hidePane(); sync(); scheduleSave();
  };
  const resolve = (id: string) => {
    const e = de(); const b = findBox(id);
    if (!e || !b) return;
    e.editor.resolveComment(b);
    hidePane();
    if (activeId === id) setActiveId(null);
    sync(); scheduleSave();
  };
  const focusComment = (id: string) => {
    setActiveId(id);
    const e = de(); const b = findBox(id);
    if (!e || !b) return;
    e.selection.selectComment(b);
    hidePane();
  };

  const rail = (id: (typeof RAIL)[number]["id"]) => {
    const c = ref.current;
    if (!c) return;
    if (id === "comments") setPanel((v) => !v);
    if (id === "review") { c.enableTrackChanges = !tracking; setTracking(!tracking); }
    if (id === "document") { c.showPropertiesPane = !props; setProps(!props); }
    if (id === "present") { c.restrictEditing = !readOnly; setReadOnly(!readOnly); }
  };
  const railOn = { comments: panel, review: tracking, document: props, present: readOnly };

  const statusText =
    status === "conflict" ? "Changed elsewhere. Reload the page to see the latest version."
    : status === "unsaved" ? "Couldn't save. Try again."
    : status === "saving" ? "Saving…"
    : "All changes saved";

  return (
    <div className="flex min-w-0 flex-col overflow-hidden rounded-[14px] border border-[#EDEDF0] bg-white">
      <div className="flex items-center justify-between gap-3 px-4 py-2.5">
        <p className="text-xs text-[#667085]">
          {report.status === "approved" ? "Approved · edits save as a new draft" : "Draft"}
          {oldStyleCopy && rebuild === 0 && (
            <button type="button"
              onClick={() => { rebuildSave.current = true; ready.current = false; setRebuild(1); }}
              className="ml-3 font-semibold text-blue underline underline-offset-2">
              Rebuild tables
            </button>
          )}
        </p>
        <span className="shrink-0 text-[10px] text-[#667085]" aria-live="polite">
          {readOnly && "Read-only · "}{tracking && "Tracking changes · "}{statusText}
          {status === "unsaved" && (
            <button type="button" onClick={() => void save()}
              className="ml-2 font-semibold text-blue underline underline-offset-2">Retry</button>
          )}
        </span>
      </div>
      <div className="flex h-[calc(100dvh-170px)] min-h-[640px] border-t border-[#EDEDF0]">
        <div ref={hostRef} className="doc-editor-host min-w-0 flex-1">
          <DocumentEditorContainerComponent
            key={rebuild}
            ref={ref}
            height="100%"
            documentEditorSettings={{ optimizeSfdt: false }}
            toolbarMode="Ribbon"
            ribbonLayout="Classic"
            fileMenuItems={["New", "Export", "Print"]}
            enableToolbar
            showPropertiesPane={false}
            enableComment
            currentUser={CURRENT_USER.name}
            created={onCreated}
            contentChange={onChange}
            selectionChange={onSelection}
          />
        </div>
        <div className="hidden shrink-0 lg:flex">
          {panel && (
            <CommentsPanel
              comments={comments}
              activeId={activeId}
              draftQuote={draftQuote}
              onFocus={focusComment}
              onStartNew={startNew}
              onCancelNew={cancelNew}
              onCreate={create}
              onReply={reply}
              onResolve={resolve}
            />
          )}
          <nav className="flex w-[50px] flex-col items-center gap-2 bg-[#101D37] pt-3">
            {RAIL.map((r) => (
              <button key={r.id} type="button" title={r.label} aria-label={r.label}
                aria-pressed={railOn[r.id]} onClick={() => rail(r.id)}
                className={`flex size-8 items-center justify-center rounded-md ${
                  railOn[r.id] ? "bg-white/15 text-white" : "text-white/90 hover:bg-white/10"}`}>
                <Icon icon={r.icon} size={16} stroke={1.3} />
              </button>
            ))}
          </nav>
        </div>
      </div>
    </div>
  );
}
