"use client";

import "@syncfusion/ej2-tailwind3-theme/styles/document-editor-container/index.css";
import { useCallback, useEffect, useRef, useState } from "react";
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
import CommentsPanel from "./CommentsPanel";
import FindingDetail from "./FindingDetail";
import { INITIAL_SFDT } from "@/lib/v2/workspaceSfdt";
import { CURRENT_USER, type Comment } from "@/lib/v2/workspaceDoc";
import { plainToSfdt, tiptapToSfdt } from "@/lib/v2/tiptapToSfdt";
import { api, ApiError } from "@/lib/api";
import { useFitPageWidth } from "@/lib/v2/useFitPageWidth";
import type { EvidenceItem } from "@/lib/types";

DocumentEditorContainerComponent.Inject(Toolbar, Ribbon);

/* Free Syncfusion Community License key goes in .env.local as NEXT_PUBLIC_SYNCFUSION_LICENSE_KEY.
 * Without it the editor still works but shows Syncfusion's license notice. */
const LICENSE = process.env.NEXT_PUBLIC_SYNCFUSION_LICENSE_KEY;
if (LICENSE) registerLicense(LICENSE);

const AVATARS: Record<string, string> = {
  "Ibrahim Ghatila": "/images/avatar-ibrahim.png",
  "Omar Patel": "/images/avatar-omar.png",
};

const fmtTime = (iso: string) => {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }).replace(":", ".");
  const today = new Date().toDateString() === d.toDateString();
  return `${today ? "Today" : d.toLocaleDateString([], { day: "numeric", month: "short" })}, ${time}`;
};

/* Figma right rail: 50 wide, #101D37; buttons 32 x 32, radius 6, active #285CE0 */
const RAIL: { id: "comments" | "review" | "document" | "present"; label: string; icon: AnyIcon }[] = [
  { id: "comments", label: "Comments", icon: untitled(MessageTextSquare02) },
  { id: "review", label: "Track changes", icon: huge(BinocularsIcon) },
  { id: "document", label: "Formatting pane", icon: untitled(File02) },
  { id: "present", label: "Read-only view", icon: untitled(PresentationChart01) },
];

type Loaded = { sfdt: string; version: number; title: string };

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text || "null");
  } catch {
    return null;
  }
}

/* Finding-link fallback matching (see applyFindingLinks). The document text is
   rarely the stored claim verbatim: the AI draft rewords claims, appends a
   `[cite: <id>]` marker, or the paragraph carries a leading bullet and a
   baked-in field-code prefix / trailing `[n]` reference. Each candidate below
   is a verbatim string from (or derived only from) the finding itself, so a
   hit can only ever link text that belongs to that finding — never a fuzzy or
   neighbouring match. Candidates are tried most-specific first. */
const FINDING_SUBSTRING_LEN = 60;
const FINDING_MIN_SUBSTRING_LEN = 30;

/** Drop leading bullet/list markers, a baked-in `HYPERLINK ...` field-code
    prefix, and a trailing `[cite: ...]` / `[n]` citation suffix. */
function stripFindingArtifacts(claim: string): string {
  return claim
    .replace(/^[\s•·\-–—*]+/, "")
    .replace(/^HYPERLINK\s+\\l\s+"[^"]*"\s*(\\o\s+"[^"]*")?\s*/i, "")
    .replace(/\s*\[cite:[^\]]*\]\s*$/i, "")
    .replace(/\s*\[\d+\]\s*$/, "")
    .trim();
}

/** The opening of the claim, cut at a word boundary — distinctive enough to
    identify the finding (≥30 chars) while surviving a reworded tail. Empty
    for short claims, where the claim itself is already the search string. */
function findingSubstring(claim: string): string {
  if (claim.length <= FINDING_SUBSTRING_LEN) return "";
  const head = claim.slice(0, FINDING_SUBSTRING_LEN);
  const cut = head.lastIndexOf(" ");
  const sub = (cut >= FINDING_MIN_SUBSTRING_LEN ? head.slice(0, cut) : head).trim();
  return sub.length >= FINDING_MIN_SUBSTRING_LEN ? sub : "";
}

/** Ordered verbatim search strings for one finding: the exact claim, then the
    `[cite: <id>]` marker (unique to this item), then the claim with leading
    bullet / field-code / trailing-citation artefacts stripped, then its
    opening substring. */
function findingSearchCandidates(item: EvidenceItem): string[] {
  const claim = item.claim_text?.trim() ?? "";
  if (!claim) return [];
  const stripped = stripFindingArtifacts(claim);
  const out: string[] = [];
  const push = (text: string) => {
    const value = text.trim();
    if (value && !out.includes(value)) out.push(value);
  };
  push(claim);
  push(`[cite: ${item.id}]`);
  push(`[cite:${item.id}]`);
  push(stripped);
  push(findingSubstring(stripped));
  return out;
}

/** Word-style document editor (Syncfusion) with the Figma comments panel and dark rail. The document is saved to the
 *  work package through the API, in the editor's own format (format "sfdt"). */
export default function DocEditor({ taskId, projectId }: { taskId: string; projectId: string }) {
  const ref = useRef<DocumentEditorContainerComponent | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const ready = useRef(false);
  const quotes = useRef<Record<string, string>>({});
  const versionRef = useRef(0);
  const lastSaved = useRef("");
  /* A save in flight, and whether an edit arrived while it was running. Two
     saves must never fly with the same base version: the second would 409
     against the first one's success. */
  const savingRef = useRef(false);
  const saveQueuedRef = useRef(false);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [loadError, setLoadError] = useState("");
  const [aiDrafted, setAiDrafted] = useState(false);
  const [status, setStatus] = useState<"saved" | "saving" | "unsaved" | "conflict">("saved");
  const [comments, setComments] = useState<Comment[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [draftQuote, setDraftQuote] = useState<string | null>(null);
  const draftRef = useRef<string | null>(null);
  const [panel, setPanel] = useState(true);
  const [tracking, setTracking] = useState(false);
  const [props, setProps] = useState(false);
  const [readOnly, setReadOnly] = useState(false);
  const [refsNote, setRefsNote] = useState("");
  /* the work package's findings, keyed by exact claim text — the only mapping the
     document gives us, re-applied on every open and never stored */
  const itemsRef = useRef<EvidenceItem[]>([]);
  const [finding, setFinding] = useState<EvidenceItem | null>(null);

  const de = (): DocumentEditor | null => ref.current?.documentEditor ?? null;
  const hostRef = useRef<HTMLDivElement | null>(null);
  const { fitSoon } = useFitPageWidth(de, hostRef, () => ready.current);
  const boxes = (): CommentElementBox[] => de()?.documentHelper.comments ?? [];
  const findBox = (id: string) => boxes().find((b) => b.commentId === id);

  /* keep Syncfusion's own comment pane closed – the Figma panel replaces it */
  const hidePane = () => {
    const e = de();
    if (e && e.showComments) e.showComments = false;
  };

  const sync = () => {
    setComments(
      boxes().map((b) => ({
        id: b.commentId,
        author: b.author,
        avatar: AVATARS[b.author] ?? "",
        time: fmtTime(b.date),
        quote: quotes.current[b.commentId] ?? "",
        body: b.text,
        resolved: b.isResolved,
        replies: b.replyComments.map((r) => ({
          id: r.commentId,
          author: r.author,
          avatar: AVATARS[r.author] ?? "",
          time: fmtTime(r.date),
          body: r.text,
        })),
      })),
    );
  };

  /* text each comment is anchored to – read once by selecting the range */
  const readQuotes = () => {
    const e = de();
    if (!e) return;
    for (const b of boxes()) {
      try {
        e.selection.selectComment(b);
        quotes.current[b.commentId] = e.selection.text.trim();
      } catch {
        /* comment without a range */
      }
    }
    e.selection.moveToDocumentStart();
    hidePane();
  };

  /* Load the document (in the editor's format) once; it is opened when the editor is created. */
  useEffect(() => {
    let live = true;
    api.workPackageDocument(taskId).then((doc) => {
      if (!live) return;
      const sfdt =
        doc.format === "sfdt" ? doc.body
        : doc.format === "tiptap" ? tiptapToSfdt(safeJson(doc.body))
        : plainToSfdt(doc.body);
      versionRef.current = doc.version;
      lastSaved.current = sfdt;
      setAiDrafted(doc.ai_drafted);
      setLoaded({ sfdt, version: doc.version, title: doc.title });
    }).catch((e) => {
      if (live) setLoadError(e instanceof Error ? e.message : "Could not load the document.");
    });
    return () => { live = false; };
  }, [taskId]);

  const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

  /* The gateway answers 502 ("upstream unavailable") while the AI service
     restarts or wakes up, and fetch throws (status 0) when the network drops:
     both are transient, worth one retry, and never a reason to strand the
     user's edits in "Couldn't save" until their next keystroke. */
  const isTransientSaveError = (err: unknown) =>
    err instanceof ApiError && (err.status === 0 || err.status === 502 || err.status === 503 || err.status === 504);

  /* A 409 means the stored version moved. If the stored body is exactly what
     this editor last saved, nothing else changed the document — our own
     earlier save landed but its response was lost — so adopting the stored
     version and retrying is safe. Any other stored body is a genuine change
     elsewhere: keep the conflict, never overwrite it. */
  const recoverStaleVersion = async (): Promise<boolean> => {
    try {
      const doc = await api.workPackageDocument(taskId);
      if (doc.format === "sfdt" && doc.body === lastSaved.current) {
        versionRef.current = doc.version;
        return true;
      }
    } catch {
      /* the reload check itself failed — stay in conflict */
    }
    return false;
  };

  const save = async () => {
    /* Serialise saves: an edit that arrives while a save is in flight is
       queued and saved afterwards, re-serialised with the fresh version,
       instead of racing the in-flight save on the same base version. */
    if (savingRef.current) {
      saveQueuedRef.current = true;
      return;
    }
    savingRef.current = true;
    try {
      let retries = 0;
      let recovered = false;
      for (;;) {
        const e = de();
        if (!e) return;
        const body = e.serialize();
        if (body === lastSaved.current) {
          setStatus("saved");
        } else {
          setStatus("saving");
          try {
            const res = await api.saveWorkPackageDocument(taskId, body, versionRef.current, "sfdt");
            versionRef.current = res.version;
            lastSaved.current = body;
            setAiDrafted(false); // the AI label goes once someone saves their own version
            setStatus("saved");
          } catch (err) {
            if (err instanceof ApiError && err.status === 409 && !recovered && (await recoverStaleVersion())) {
              recovered = true;
              continue;
            }
            if (isTransientSaveError(err) && retries < 1) {
              retries += 1;
              await sleep(1000);
              continue;
            }
            setStatus(err instanceof ApiError && err.status === 409 ? "conflict" : "unsaved");
          }
        }
        if (!saveQueuedRef.current) return;
        saveQueuedRef.current = false;
        retries = 0;
        recovered = false;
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

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
      try {
        de()?.removeEventListener("requestNavigate", handleRequestNavigate);
      } catch {
        /* editor already gone */
      }
    },
    // handleRequestNavigate only reads refs and stable setters
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  /* Clicking a finding's link inside the document opens its detail in the right
     sidebar — no navigation away from the workspace. Finding links are
     intra-document bookmark links (`HYPERLINK \l "evidence-<item id>"`), so the
     editor reports them with linkType "Bookmark" and the id in localReference
     (the `#evidence-<id>` form is still accepted for documents linked before
     this fix). isHandled stops the editor from following them anywhere — in
     particular it stops the container's own requestNavigate handler, which
     otherwise treats a `#evidence-...` address as an invalid file address and
     pops an "address of this site is not valid" dialog. */
  const handleRequestNavigate = useCallback((args: { navigationLink: string; localReference?: string; isHandled: boolean }) => {
    const id =
      /^#evidence-(.+)$/.exec(args.navigationLink ?? "")?.[1] ??
      /^evidence-(.+)$/.exec(args.localReference ?? "")?.[1];
    if (!id) return;
    args.isHandled = true;
    const item = itemsRef.current.find((i) => i.id === id);
    if (item) {
      setPanel(true);
      setFinding(item);
    }
  }, []);

  /* The document's Findings are plain text, so the links are applied in the editor
     after open(): each finding's claim text is located with the editor search and
     turned into a bookmark hyperlink (`HYPERLINK \l "evidence-<id>"`) with the same
     display text. A bookmark link — not a `#evidence-<id>` web-style address —
     is what keeps the container from popping its "address of this site is not
     valid" dialog: the container only handles non-Bookmark links. A claim the
     search cannot locate simply stays plain text; user edits to a finding line
     break its link, and the mapping is never stored — it is re-applied on every
     open. A claim already carrying a stale finding link from before this fix
     (a `#evidence-<id>` field saved in the document) has that field removed
     first, so the old address can never fire the dialog again; any other
     hyperlink on the text is left alone.
     The exact claim often is not in the document verbatim (reworded by the AI
     draft, a `[cite: <id>]` suffix, a leading bullet / field-code prefix, a
     trailing `[n]`), so when it is not found the fallbacks in
     findingSearchCandidates are tried in order and the text actually found is
     what gets linked — the display text is the found string, never the stored
     claim, so the document text is never rewritten. Each finding is linked in
     its own try/catch, so one item's error (a search or insert throwing) can
     never abort linking for the remaining findings. */
  const applyFindingLinks = async () => {
    let items: EvidenceItem[] = [];
    try {
      const r = await api.taskEvidence(taskId);
      items = r.items ?? [];
    } catch {
      return;
    }
    itemsRef.current = items;
    const e = de();
    if (!e) return;
    /* Locate one candidate string and leave the selection on it. A throw from
       the search itself is reported as "not found" so the next candidate (and,
       for a later finding, the next item) is still tried. */
    const locate = (text: string): boolean => {
      e.search.findAll(text);
      const results = e.search.searchResults;
      if (!results || results.length === 0) return false;
      results.index = 0;
      results.navigate();
      return true;
    };
    try {
      for (const item of items) {
        try {
          let found: string | null = null;
          for (const candidate of findingSearchCandidates(item)) {
            try {
              if (locate(candidate)) {
                found = candidate;
                break;
              }
            } catch {
              /* this candidate cannot be searched — try the next one */
            }
          }
          if (!found) continue;
          const stale = e.selection.getHyperlinkField();
          if (stale) {
            try {
              if (e.selection.getFieldCode(stale).includes("evidence-")) {
                e.editor.removeHyperlink();
                /* removal moves the caret — find the same text again */
                if (!locate(found)) continue;
              }
            } catch {
              /* a stale link we cannot remove stays; the new link is still applied */
            }
          }
          /* isBookmark=true writes `HYPERLINK \l "evidence-<id>"`; the screen tip is
             appended the same way insertHyperlink builds it (`" \o "View evidence"`).
             Display text is the text actually found, so the link never rewrites
             the document (exact claim, `[cite: id]` marker, stripped claim, or
             opening substring alike). */
          e.editor.insertHyperlinkInternal(`evidence-${item.id}" \\o "View evidence`, found, false, true);
        } catch {
          /* one finding failing to link must not stop the remaining findings */
        }
      }
    } finally {
      try {
        e.search.clearSearchHighlight();
        e.selection.moveToDocumentStart();
      } catch {
        /* editor already gone — linking is done either way */
      }
    }
  };

  const onCreated = () => {
    const c = ref.current;
    if (!c || !loaded) return;
    try {
      c.documentEditor.open(loaded.sfdt);
    } catch {
      c.documentEditor.open(INITIAL_SFDT); // unreadable stored copy – start from the template
    }
    c.documentEditor.documentName = loaded.title;
    /* Hyperlinks follow on Ctrl+click by default (useCtrlClickToFollowHyperlink),
       so a plain click on a finding only placed the cursor. Finding links must
       follow on a plain click, and the editor's own tooltip then reads
       "Click to follow link" instead of "Ctrl+Click to follow link". The
       container component does not forward this setting, so it is set on the
       inner editor directly. */
    c.documentEditor.useCtrlClickToFollowHyperlink = false;
    c.documentEditor.addEventListener("requestNavigate", handleRequestNavigate);
    c.ribbon?.showTab("Developer", false);
    readQuotes();
    sync();
    setActiveId(boxes().find((b) => !b.isResolved)?.commentId ?? null);
    ready.current = true;
    fitSoon();
    void applyFindingLinks().then(() => fitSoon());
  };

  useEffect(() => {
    if (ready.current) fitSoon();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [panel]);

  const onChange = () => {
    if (!ready.current) return;
    hidePane();
    sync();
    scheduleSave();
  };

  /* while composing a comment, the quote follows the user's selection */
  const onSelection = () => {
    const e = de();
    if (!e) return;
    const t = e.selection.text.trim();
    /* Selecting a whole finding line (e.g. triple-click) opens its detail too, so a
       finding stays clickable even where the editor wants Ctrl+click for links. While
       a comment is being drafted the selection belongs to the draft instead. */
    if (draftRef.current === null && t) {
      const hit = itemsRef.current.find((i) => i.claim_text.trim() === t);
      if (hit) {
        setPanel(true);
        setFinding(hit);
        return;
      }
    }
    if (draftRef.current === null) return;
    if (t) {
      draftRef.current = t;
      setDraftQuote(t);
    }
  };

  const startNew = () => {
    setPanel(true);
    const t = de()?.selection.text.trim() ?? "";
    draftRef.current = t;
    setDraftQuote(t);
  };

  const cancelNew = () => {
    draftRef.current = null;
    setDraftQuote(null);
  };

  const create = (body: string) => {
    const e = de();
    if (!e || !e.selection.text.trim()) return;
    const before = new Set(boxes().map((b) => b.commentId));
    const quote = e.selection.text.trim();
    e.editor.insertComment(body, { author: CURRENT_USER.name, dateTime: new Date() });
    const added = boxes().find((b) => !before.has(b.commentId));
    if (added) {
      quotes.current[added.commentId] = quote;
      setActiveId(added.commentId);
    }
    hidePane();
    cancelNew();
    sync();
    scheduleSave();
  };

  const reply = (id: string, body: string) => {
    const e = de();
    const b = findBox(id);
    if (!e || !b) return;
    e.editor.replyComment(b, body);
    hidePane();
    sync();
    scheduleSave();
  };

  const resolve = (id: string) => {
    const e = de();
    const b = findBox(id);
    if (!e || !b) return;
    e.editor.resolveComment(b);
    hidePane();
    if (activeId === id) setActiveId(null);
    sync();
    scheduleSave();
  };

  const focusComment = (id: string) => {
    setActiveId(id);
    const e = de();
    const b = findBox(id);
    if (!e || !b) return;
    e.selection.selectComment(b);
    hidePane();
  };

  const rail = (id: (typeof RAIL)[number]["id"]) => {
    const c = ref.current;
    if (!c) return;
    if (id === "comments") setPanel((v) => !v);
    if (id === "review") {
      c.enableTrackChanges = !tracking;
      setTracking(!tracking);
    }
    if (id === "document") {
      c.showPropertiesPane = !props;
      setProps(!props);
    }
    if (id === "present") {
      c.restrictEditing = !readOnly;
      setReadOnly(!readOnly);
    }
  };
  const railOn = { comments: panel, review: tracking, document: props, present: readOnly };

  /* Adds the work package's references at the end of the document. Refuses if the document already has a list, so
     running it twice never duplicates the list. */
  const insertReferences = async () => {
    const c = ref.current;
    if (!c) return;
    setRefsNote("");
    try {
      const refs = await api.taskReferences(taskId);
      if (c.documentEditor.serialize().includes(refs.heading)) {
        setRefsNote("This document already has a references list.");
        return;
      }
      c.documentEditor.selection.moveToDocumentEnd();
      c.documentEditor.editor.paste(tiptapToSfdt(refs.doc));
    } catch {
      setRefsNote("Could not insert the references.");
    }
  };

  const statusText =
    loadError ? loadError
    : status === "conflict" ? "Changed elsewhere. Reload the page to see the latest version."
    : status === "unsaved" ? "Couldn't save. Try again."
    : status === "saving" ? "Saving…"
    : "All changes saved";

  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <div className="flex items-end justify-between gap-3 px-4 pt-6 pb-4 sm:px-6 lg:px-10">
        <h1 className="text-2xl leading-[1.2] font-semibold tracking-[-0.02em] text-[#101D37] sm:text-[30px]">
          Work Package
        </h1>
        <div className="flex items-center gap-3 pb-1">
          <button
            type="button"
            onClick={() => void insertReferences()}
            disabled={readOnly || !loaded}
            className="rounded-[10px] border border-[#EDEDF0] bg-white px-3 py-1.5 text-xs font-semibold text-[#344054] hover:border-[#D0D5DD] disabled:opacity-60"
          >
            Insert references
          </button>
          <span className="text-[10px] leading-[1.5] tracking-[-0.02em] text-body" aria-live="polite">
            {refsNote && <span className="mr-2 text-[#B42318]">{refsNote}</span>}
            {readOnly && "Read-only · "}
            {tracking && "Tracking changes · "}
            {statusText}
            {status === "unsaved" && (
              <button
                type="button"
                onClick={() => void save()}
                className="ml-2 font-semibold text-blue underline underline-offset-2"
              >
                Retry
              </button>
            )}
          </span>
        </div>
      </div>
      {aiDrafted && <div role="note" className="mx-4 mb-2 rounded-[12px] border border-[#EDEDF0] bg-[#FAFAFA] p-3 text-xs text-[#344054] sm:mx-6 lg:mx-10">
        <span className="mr-2 rounded-md bg-[#F2F4F7] px-1.5 py-0.5 text-[11px] font-semibold text-[#475467]">AI suggested · review</span>
        Drafted from this work package's details when the project was created. Edit it freely; the label goes away when you save your changes.
      </div>}
      {/* the editor needs a fixed height: viewport minus top bar (64) and title row */}
      <div className="flex h-[calc(100dvh-140px)] min-h-[560px] border-t border-[#EDEDF0]">
        <div ref={hostRef} className="doc-editor-host min-w-0 flex-1">
          {loaded && (
            <DocumentEditorContainerComponent
              ref={ref}
              height="100%"
              width="100%"
              /* serialize() must emit the long-form SFDT the backend validates (sections/blocks/inlines/text):
                 with the editor's default optimizeSfdt:true it emits the optimized form (sec/b/i/tlp) instead,
                 and every save was refused with 422. The backend accepts both forms; long form stays the stored one. */
              documentEditorSettings={{ optimizeSfdt: false }}
              toolbarMode="Ribbon"
              ribbonLayout="Classic"
              fileMenuItems={["New", "Export", "Print"]}
              enableToolbar
              showPropertiesPane={false}
              enableComment
              currentUser={CURRENT_USER.name}
              created={onCreated}
              documentChange={() => { if (ready.current) fitSoon(); }}
              contentChange={onChange}
              selectionChange={onSelection}
            />
          )}
        </div>
        <div className="hidden shrink-0 lg:flex">
          {panel && (finding ? (
            <FindingDetail item={finding} projectId={projectId} taskId={taskId} onBack={() => setFinding(null)} />
          ) : (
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
          ))}
          <nav className="flex w-[50px] flex-col items-center gap-2 bg-[#101D37] pt-3">
            {RAIL.map((r) => (
              <button
                key={r.id}
                type="button"
                title={r.label}
                aria-label={r.label}
                aria-pressed={railOn[r.id]}
                onClick={() => rail(r.id)}
                className={`flex size-8 items-center justify-center rounded-md ${
                  railOn[r.id] ? "bg-white/15 text-white" : "text-white/90 hover:bg-white/10"
                }`}
              >
                <Icon icon={r.icon} size={16} stroke={1.3} />
              </button>
            ))}
          </nav>
        </div>
      </div>
    </div>
  );
}
