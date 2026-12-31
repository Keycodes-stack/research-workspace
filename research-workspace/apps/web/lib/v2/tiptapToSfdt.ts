/* Converts a work package's stored document into the Syncfusion editor's format (SFDT).
 * Documents saved before the editor change are tiptap JSON; plain text is one paragraph per line.
 * The section layout (page size, margins, styles) comes from the starter document. */
import { INITIAL_SFDT } from "@/lib/v2/workspaceSfdt";

type Inline = { text: string; characterFormat?: Record<string, unknown> };
type Block = { paragraphFormat: { styleName: string }; inlines: Inline[] };
type TableBlock = Record<string, unknown>;
type AnyBlock = Block | TableBlock;
type Sfdt = Record<string, unknown> & { sections: Record<string, unknown>[] };
type Node = { type?: string; text?: string; marks?: { type: string }[]; content?: Node[]; attrs?: { level?: number } };

function paragraph(styleName: string, inlines: Inline[], prefix = ""): Block {
  const all = prefix ? [{ text: prefix }, ...inlines] : inlines;
  return { paragraphFormat: { styleName }, inlines: all.length ? all : [{ text: "" }] };
}

/* A4 page (595.3pt) minus the starter document's 56.7pt margins. Tables are
 * sized to exactly this width so nothing runs past the right margin. */
const CONTENT_WIDTH = 595.3 - 56.7 * 2;

const cellBorder = () => ({ color: "#D0D5DD", lineStyle: "Single", lineWidth: 0.5 });
const tableBorders = () => ({
  top: cellBorder(), left: cellBorder(), right: cellBorder(),
  bottom: cellBorder(), horizontal: cellBorder(), vertical: cellBorder(),
});

/** Rows of cell inlines as a real SFDT table: column widths share the page
 *  content width in proportion to their longest cell, text wraps inside cells. */
function tableBlock(rows: Inline[][][]): TableBlock {
  const cols = Math.max(1, ...rows.map((r) => r.length));
  const weights = Array.from({ length: cols }, (_, i) =>
    Math.sqrt(Math.max(8, ...rows.map((r) => (r[i] ?? []).reduce((n, x) => n + x.text.length, 0)))));
  const total = weights.reduce((a, b) => a + b, 0);
  const widths = weights.map((w) => Math.max(44, (w / total) * CONTENT_WIDTH));
  const scale = CONTENT_WIDTH / widths.reduce((a, b) => a + b, 0);
  const grid = widths.map((w) => Math.round(w * scale * 10) / 10);
  return {
    tableFormat: {
      borders: tableBorders(),
      tableAlignment: "Left",
      leftIndent: 0,
      cellSpacing: 0,
      preferredWidth: CONTENT_WIDTH,
      preferredWidthType: "Point",
      allowAutoFit: false,
      leftMargin: 5.4, rightMargin: 5.4, topMargin: 0, bottomMargin: 0,
    },
    grid,
    columnCount: cols,
    rows: rows.map((cells, r) => ({
      rowFormat: {
        isHeader: r === 0,
        allowBreakAcrossPages: true,
        heightType: "AtLeast",
        gridBefore: 0,
        gridAfter: 0,
      },
      cells: Array.from({ length: cols }, (_, i) => ({
        cellFormat: {
          borders: tableBorders(),
          cellWidth: grid[i],
          preferredWidth: grid[i],
          preferredWidthType: "Point",
          columnSpan: 1,
          rowSpan: 1,
          verticalAlignment: "Top",
          ...(r === 0 ? { shading: { backgroundColor: "#F2F4F7", foregroundColor: "#F2F4F7", texture: "Solid" } } : {}),
        },
        blocks: [paragraph("Normal", (cells[i] ?? []).map((x) =>
          r === 0 ? { ...x, characterFormat: { ...x.characterFormat, bold: true } } : x))],
      })),
    })),
  };
}

/** A blank document with the starter document's page setup and styles, and none of its content or comments. */
function blankDocument(): Sfdt {
  const template = JSON.parse(INITIAL_SFDT) as Sfdt;
  const section = (template.sections[0] ?? {}) as Record<string, unknown>;
  return { ...template, comments: [], sections: [{ ...section, blocks: [paragraph("Normal", [])] }] };
}

function inlinesOf(node: Node): Inline[] {
  if (node.type === "text") {
    const format: Record<string, unknown> = {};
    for (const mark of node.marks ?? []) {
      if (mark.type === "bold") format.bold = true;
      if (mark.type === "italic") format.italic = true;
      if (mark.type === "underline") format.underline = "Single";
    }
    return [{ text: node.text ?? "", ...(Object.keys(format).length ? { characterFormat: format } : {}) }];
  }
  if (node.type === "hardBreak") return [{ text: "\v" }];
  return (node.content ?? []).flatMap(inlinesOf);
}

function blocksOf(node: Node, prefix = ""): AnyBlock[] {
  switch (node.type) {
    case "paragraph":
      return [paragraph("Normal", inlinesOf(node), prefix)];
    case "heading":
      return [paragraph(`Heading ${node.attrs?.level ?? 1}`, inlinesOf(node), prefix)];
    case "bulletList":
      return (node.content ?? []).flatMap((item) => (item.content ?? []).flatMap((c, i) => blocksOf(c, i === 0 ? "• " : "   ")));
    case "orderedList":
      return (node.content ?? []).flatMap((item, n) => (item.content ?? []).flatMap((c, i) => blocksOf(c, i === 0 ? `${n + 1}. ` : "   ")));
    case "table":
      return [tableBlock((node.content ?? []).map((row) =>
        (row.content ?? []).map((cell) => inlinesOf(cell))))];
    case "horizontalRule":
      return [paragraph("Normal", [])];
    default:
      return (node.content ?? []).flatMap((child) => blocksOf(child));
  }
}

/** Stored tiptap JSON (or null for an empty document) as SFDT. */
export function tiptapToSfdt(json: unknown): string {
  const doc = blankDocument();
  const root = (json ?? {}) as Node;
  const blocks = (root.content ?? []).flatMap((n) => blocksOf(n));
  if (blocks.length) doc.sections[0].blocks = blocks;
  return JSON.stringify(doc);
}

/** Plain text (one paragraph per line) as SFDT. */
export function plainToSfdt(text: string): string {
  const doc = blankDocument();
  doc.sections[0].blocks = (text || "").split("\n").map((line) => paragraph("Normal", line ? [{ text: line }] : []));
  return JSON.stringify(doc);
}

/** The final document's stored Markdown as SFDT, for opening it in the same
 *  Syncfusion Word editor the work package workspace uses. Headings keep their
 *  level, bullets/numbers keep a marker, table rows become a real table fitted
 *  to the page width, **bold** stays bold. */
export function markdownToSfdt(text: string): string {
  const doc = blankDocument();
  const blocks: AnyBlock[] = [];
  let tableRows: Inline[][][] = [];
  const flushTable = () => {
    if (tableRows.length) blocks.push(tableBlock(tableRows));
    tableRows = [];
  };
  const inlines = (line: string): Inline[] =>
    line.replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, "$1 ($2)")
      .split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part) =>
      part.startsWith("**") && part.endsWith("**")
        ? { text: part.slice(2, -2), characterFormat: { bold: true } }
        : { text: part });
  for (const raw of (text || "").split("\n")) {
    const line = raw.trim();
    if (/^\|[|:\-\s]+\|$/.test(line)) continue; // table separator
    if (line.startsWith("|") && line.endsWith("|") && line.length > 1) {
      const cells = line.replace(/^\||\|$/g, "").split("|").map((c) => inlines(c.trim()));
      tableRows.push(cells);
      continue;
    }
    flushTable();
    if (!line) { blocks.push(paragraph("Normal", [])); continue; }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      blocks.push(paragraph(`Heading ${Math.min(heading[1].length, 3)}`, inlines(heading[2])));
      continue;
    }
    if (line.startsWith("- ") || line.startsWith("* ")) {
      blocks.push(paragraph("Normal", inlines(line.slice(2)), "• "));
      continue;
    }
    blocks.push(paragraph("Normal", inlines(line)));
  }
  flushTable();
  if (blocks.length) doc.sections[0].blocks = blocks;
  return JSON.stringify(doc);
}
