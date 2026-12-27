import type { InfraMap, MapNode } from "@/types/api";

/** Layered layout: callers to the left of what they depend on, services above their workloads, nodes
 *  in a row below. Every other column is shifted down, so that lines across a column do not run behind its cards. */
export function layoutMap(map: InfraMap): Map<string, { x: number; y: number }> {
  const workloads = map.nodes.filter((n) => n.kind === "workload");
  const depends = map.edges.filter((e) => e.kind === "depends_on");
  const depth = new Map(workloads.map((n) => [n.id, 0]));
  // Longest path, limited to the node count so that a dependency cycle still ends.
  for (let pass = 0; pass < workloads.length; pass++) {
    let changed = false;
    for (const e of depends) {
      const next = (depth.get(e.source) ?? 0) + 1;
      if (depth.has(e.target) && next > (depth.get(e.target) ?? 0) && next < workloads.length) {
        depth.set(e.target, next);
        changed = true;
      }
    }
    if (!changed) break;
  }
  const COLUMN = 260, ROW = 150;
  const positions = new Map<string, { x: number; y: number }>();
  const used = new Map<number, number>();
  const place = (n: MapNode, column: number) => {
    const row = used.get(column) ?? 0;
    used.set(column, row + 1);
    positions.set(n.id, { x: column * COLUMN, y: row * ROW + (column % 2) * (ROW / 2) });
  };
  for (const n of [...workloads].sort((a, b) => a.id.localeCompare(b.id))) place(n, depth.get(n.id) ?? 0);
  const below = Math.max(0, ...[...positions.values()].map((p) => p.y + ROW));
  map.nodes.filter((m) => m.kind === "node").sort((a, b) => a.id.localeCompare(b.id)).forEach((n, i) => { positions.set(n.id, { x: i * COLUMN, y: below }); });
  const free = { count: 0 };
  for (const n of map.nodes.filter((m) => m.kind === "service")) {
    const target = map.edges.find((e) => e.kind === "selects" && e.source === n.id)?.target;
    const at = target ? positions.get(target) : undefined;
    positions.set(n.id, at ? { x: at.x + 14, y: at.y - 62 } : { x: free.count++ * COLUMN, y: -ROW });
  }
  return positions;
}
