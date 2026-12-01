import { describe, expect, it } from "vitest";
import type { QANode } from "../lib/api";
import { FULL, TILES, edgePath, layoutTree, type Placed } from "./treeLayout";

const { boxW: BOX_W, gapX: GAP_X, gapY: GAP_Y } = FULL;

let n = 0;
function node(parent: QANode | null, relation: QANode["relation"], status: QANode["status"] = "done"): QANode {
  n += 1;
  return {
    id: `n${n}`,
    anchor_id: "a",
    parent_id: parent?.id ?? null,
    relation,
    question: `q${n}`,
    answer: "",
    status,
    error: null,
    pages: [],
    provider: null,
    model: null,
    created_at: "",
  };
}

function children(nodes: QANode[]) {
  const map = new Map<string | null, QANode[]>();
  for (const x of nodes) map.set(x.parent_id, [...(map.get(x.parent_id) ?? []), x]);
  return map;
}

const finder = (placed: Placed[]) => (key: string) => placed.find((p) => p.item.key === key)!;

describe("layoutTree", () => {
  it("keeps follow-ups directly under their answer even when a branch beside it is tall", () => {
    const root = node(null, "root");
    const branch = node(root, "branch");
    const branchFollow = node(branch, "followup");
    const follow = node(root, "followup");
    const all = [root, branch, branchFollow, follow];
    const heights = { [root.id]: 200, [branch.id]: 600, [branchFollow.id]: 600, [follow.id]: 150 };

    const at = finder(layoutTree([root], children(all), heights).placed);
    expect(at(root.id)).toMatchObject({ x: 0, y: 0 });
    expect(at(follow.id)).toMatchObject({ x: 0, y: 200 + GAP_Y }); // not pushed below the branch
    expect(at(`ask-${follow.id}`).y).toBe(200 + GAP_Y + 150 + GAP_Y);
    expect(at(branch.id)).toMatchObject({ x: BOX_W + GAP_X, y: 0 }); // level with its parent
    expect(at(branchFollow.id).y).toBe(600 + GAP_Y);
  });

  it("stacks branches in the same lane without overlap", () => {
    const root = node(null, "root");
    const b1 = node(root, "branch");
    const follow = node(root, "followup");
    const b2 = node(follow, "branch");
    const all = [root, b1, follow, b2];
    const heights = { [root.id]: 100, [b1.id]: 500, [follow.id]: 100, [`ask-${b1.id}`]: 50 };

    const at = finder(layoutTree([root], children(all), heights).placed);
    const b1Bottom = at(`ask-${b1.id}`).y + 50;
    expect(at(b2.id).x).toBe(BOX_W + GAP_X);
    expect(at(b2.id).y).toBe(b1Bottom + GAP_Y); // below b1's column, not on top of it
  });

  it("adds a draft box for '+', no follow-up box while answering, and the right edges", () => {
    const root = node(null, "root");
    const streaming = node(root, "followup", "answering");
    const { placed, edges } = layoutTree([root], children([root, streaming]), {}, { branchDraft: root.id });
    const keys = placed.map((p) => p.item.key);

    expect(keys).toContain(`branch-ask-${root.id}`);
    expect(keys).not.toContain(`ask-${streaming.id}`);
    expect(edges.map((e) => [e.kind, e.from, e.to])).toEqual([
      ["followup", root.id, streaming.id],
      ["branch", root.id, `branch-ask-${root.id}`],
    ]);
  });

  it("puts the selection on top: first question below it, other questions branch right", () => {
    const q1 = node(null, "root");
    const q2 = node(null, "root");
    const heights = { "anchor-a": 120, [q1.id]: 80, [q2.id]: 80 };
    const { placed, edges } = layoutTree([q1, q2], children([q1, q2]), heights, { anchorId: "a" });
    const at = finder(placed);

    expect(at("anchor-a")).toMatchObject({ x: 0, y: 0 });
    expect(at(q1.id)).toMatchObject({ x: 0, y: 120 + GAP_Y });
    expect(at(q2.id)).toMatchObject({ x: BOX_W + GAP_X, y: 0 });
    expect(edges.filter((e) => e.from === "anchor-a").map((e) => [e.kind, e.to])).toEqual([
      ["followup", q1.id],
      ["branch", q2.id],
    ]);
  });

  it("tile view is narrower and has no ask boxes", () => {
    const root = node(null, "root");
    const follow = node(root, "followup");
    const { placed } = layoutTree([root], children([root, follow]), {}, { geometry: TILES, withAsk: false });
    expect(placed.map((p) => p.item.kind)).toEqual(["node", "node"]);
    expect(placed[0].w).toBe(TILES.boxW);
    expect(placed[1].y).toBe(TILES.estNode + TILES.gapY);
  });
});

describe("edgePath", () => {
  it("draws follow-ups straight down and branches as an elbow ending at the child", () => {
    const from: Placed = { item: { key: "a", kind: "ask", parentId: "x" }, x: 0, y: 0, w: BOX_W, h: 100 };
    const below = { ...from, y: 140 };
    expect(edgePath({ key: "e", kind: "followup", from: "a", to: "b" }, from, below)).toBe(`M ${BOX_W / 2} 102 V 137`);

    const parent: Placed = { item: { key: "p", kind: "node", node: node(null, "root") }, x: 0, y: 0, w: BOX_W, h: 100 };
    const right = { ...from, x: BOX_W + GAP_X, y: 200 };
    const d = edgePath({ key: "e", kind: "branch", from: "p", to: "b" }, parent, right);
    expect(d.startsWith(`M ${BOX_W + 18} 50`)).toBe(true); // just past the "+" button
    expect(d.endsWith(`H ${BOX_W + GAP_X - 3}`)).toBe(true);
  });
});
