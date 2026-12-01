import type { QANode } from "../lib/api";

/** Box sizes for the two canvas views (px). */
export interface Geometry {
  boxW: number;
  gapX: number; // between lanes: room for the "+" button and the branch arrow
  gapY: number; // between boxes in a column: room for the follow-up arrow
  estNode: number; // height guess before a box is measured
}
export const FULL: Geometry = { boxW: 460, gapX: 84, gapY: 52, estNode: 300 };
export const TILES: Geometry = { boxW: 290, gapX: 60, gapY: 36, estNode: 76 };
export const BOX_W = FULL.boxW;
const EST_ANCHOR = 130;
const EST_ASK = 58;
const EST_BRANCH_ASK = 120;

export type LayoutItem =
  | { key: string; kind: "anchor"; anchorId: string } // the selection from the PDF: top of the tree
  | { key: string; kind: "node"; node: QANode }
  | { key: string; kind: "ask"; parentId: string } // follow-up box at the end of a column
  | { key: string; kind: "branch-ask"; parentId: string }; // draft question from an answer's "+"

export interface Placed {
  item: LayoutItem;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Edge {
  key: string;
  kind: "followup" | "branch" | "ask";
  from: string;
  to: string;
}

export interface TreeLayout {
  placed: Placed[];
  edges: Edge[];
  width: number;
  height: number;
}

export interface LayoutOptions {
  geometry?: Geometry;
  anchorId?: string | null; // draw the selection as the first box, with arrows to its questions
  branchDraft?: string | null;
  withAsk?: boolean; // "Ask a follow-up…" boxes at the end of columns
}

/**
 * Lay out question trees in lanes.
 *
 * The selection (if given) sits at the top of lane 0; its first question hangs below it and any
 * further questions on the same selection start new lanes to the right. A column is a start node
 * plus its chain of follow-ups, stacked tightly in one lane, so a follow-up always sits right
 * under the answer it continues. Branches ("+") start a column in the next lane, level with the
 * answer they came from, pushed down only as far as needed to avoid overlapping columns.
 */
export function layoutTree(
  roots: QANode[],
  childrenOf: Map<string | null, QANode[]>,
  heights: Record<string, number>,
  { geometry = FULL, anchorId = null, branchDraft = null, withAsk = true }: LayoutOptions = {},
): TreeLayout {
  const { boxW, gapX, gapY, estNode } = geometry;
  const laneBottom: number[] = [];
  const placed: Placed[] = [];
  const edges: Edge[] = [];

  const height = (item: LayoutItem) =>
    heights[item.key] ??
    (item.kind === "node" ? estNode : item.kind === "anchor" ? EST_ANCHOR : item.kind === "ask" ? EST_ASK : EST_BRANCH_ASK);

  const place = (item: LayoutItem, lane: number, y: number): Placed => {
    const p = { item, x: lane * (boxW + gapX), y, w: boxW, h: height(item) };
    placed.push(p);
    return p;
  };

  type Pending = { start: QANode | null; draftFor: string | null; minY: number; from: string };

  const column = (
    start: QANode | null,
    draftFor: string | null,
    lane: number,
    minY: number,
    from: string | null,
    firstKind: Edge["kind"] = "branch",
  ) => {
    let y = Math.max(minY, laneBottom[lane] ?? 0);

    if (draftFor) {
      const item: LayoutItem = { key: `branch-ask-${draftFor}`, kind: "branch-ask", parentId: draftFor };
      const p = place(item, lane, y);
      if (from) edges.push({ key: `${from}=>${item.key}`, kind: "branch", from, to: item.key });
      laneBottom[lane] = y + p.h + gapY;
      return;
    }

    const later: Pending[] = [];
    let prev = from;
    let prevKind = firstKind;
    let last: QANode | null = null;
    for (let node: QANode | undefined = start ?? undefined; node; ) {
      const p = place({ key: node.id, kind: "node", node }, lane, y);
      if (prev) edges.push({ key: `${prev}=>${node.id}`, kind: prevKind, from: prev, to: node.id });
      const kids = childrenOf.get(node.id) ?? [];
      const follow = kids.find((k) => k.relation === "followup");
      for (const k of kids) if (k !== follow) later.push({ start: k, draftFor: null, minY: p.y, from: node.id });
      if (branchDraft === node.id) later.push({ start: null, draftFor: node.id, minY: p.y, from: node.id });
      y += p.h + gapY;
      prev = node.id;
      prevKind = "followup";
      last = node;
      node = follow;
    }
    if (withAsk && last && last.status !== "answering") {
      const item: LayoutItem = { key: `ask-${last.id}`, kind: "ask", parentId: last.id };
      const p = place(item, lane, y);
      edges.push({ key: `${last.id}=>${item.key}`, kind: "ask", from: last.id, to: item.key });
      y += p.h + gapY;
    }
    laneBottom[lane] = y;
    for (const b of later) column(b.start, b.draftFor, lane + 1, b.minY, b.from);
  };

  if (anchorId) {
    const anchor = place({ key: `anchor-${anchorId}`, kind: "anchor", anchorId }, 0, 0);
    laneBottom[0] = anchor.h + gapY;
    const [first, ...others] = roots;
    if (first) column(first, null, 0, 0, anchor.item.key, "followup");
    // More questions about the same selection branch off it to the right.
    for (const root of others) column(root, null, 1, anchor.y, anchor.item.key, "branch");
  } else {
    for (const root of roots) column(root, null, 0, 0, null);
  }

  const width = placed.reduce((m, p) => Math.max(m, p.x + p.w), 0) + 32;
  const totalHeight = placed.reduce((m, p) => Math.max(m, p.y + p.h), 0) + 24;
  return { placed, edges, width, height: totalHeight };
}

/** SVG path for an edge, between two placed boxes. Arrowheads are added with markers. */
export function edgePath(edge: Edge, from: Placed, to: Placed): string {
  if (edge.kind !== "branch") {
    const x = from.x + from.w / 2;
    return `M ${x} ${from.y + from.h + 2} V ${to.y - 3}`;
  }
  // Leave from the right edge (just past the "+" button on full answers) to the child's header.
  const hasPlus = from.item.kind === "node" && from.w >= FULL.boxW;
  const sx = from.x + from.w + (hasPlus ? 18 : 3);
  const sy = from.y + Math.min(from.h / 2, hasPlus ? 400 : 60);
  const ex = to.x - 3;
  const ey = to.y + Math.min(24, to.h / 2);
  const mid = sx + (ex - sx) / 2;
  const dy = ey - sy;
  if (Math.abs(dy) < 4) return `M ${sx} ${sy} H ${ex}`;
  const r = Math.min(12, Math.abs(dy) / 2, (ex - sx) / 2);
  const dir = dy > 0 ? 1 : -1;
  return [
    `M ${sx} ${sy}`,
    `H ${mid - r}`,
    `Q ${mid} ${sy} ${mid} ${sy + dir * r}`,
    `V ${ey - dir * r}`,
    `Q ${mid} ${ey} ${mid + r} ${ey}`,
    `H ${ex}`,
  ].join(" ");
}
