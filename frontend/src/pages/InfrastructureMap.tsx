import "@xyflow/react/dist/style.css";
import { useQuery } from "@tanstack/react-query";
import { Background, Controls, type Edge, Handle, MarkerType, type Node, type NodeProps, Position, ReactFlow } from "@xyflow/react";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useSelectedScan } from "@/components/ScanPicker";
import { Badge, Card, Empty, ErrorNote, FixtureNote, Loading, PageHeader, PriorityBadge, Table } from "@/components/ui";
import { words } from "@/lib/format";
import { layoutMap } from "@/lib/layout";
import { api } from "@/services/api";
import type { InfraMap, MapNode } from "@/types/api";

type FlowNode = Node<{ item: MapNode; places: string[] }, "item">;
const declaredOnly = (basis: string[]) => !basis.includes("observed");
const basisText = (basis: string[]) => (basis.length > 1 ? "Observed and declared" : words(basis[0] ?? ""));

function MapNodeView({ data: { item, places }, selected }: NodeProps<FlowNode>) {
  const { ready, desired, worst, findings } = item.data;
  const small = item.kind === "service";
  return (
    <div className={`rounded-md border bg-surface text-left ${small ? "px-2.5 py-1 text-xs" : "w-48 px-3 py-2.5 text-sm"} ${declaredOnly(item.basis) ? "border-dashed" : ""} ${selected ? "border-accent outline-2 outline-accent" : "border-line-strong"}`}>
      {item.kind === "workload" && <Handle type="target" position={Position.Left} className="!size-1.5 !border-0 !bg-line-strong" isConnectable={false} />}
      <p className="truncate font-medium" title={item.label}>{small && <span className="font-normal text-ink-2">Service </span>}{item.label}</p>
      {!small && (
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-ink-2">
          <span>{item.kind === "node" ? "Node" : ready !== undefined ? `${String(ready)} of ${String(desired)} ready` : declaredOnly(item.basis) ? "Declared only" : "Seen in metrics"}</span>
          {worst && <PriorityBadge priority={worst} />}
        </div>
      )}
      {places.length > 0 && <p className="mt-0.5 truncate text-xs text-ink-2" title={places.join(", ")}>{item.kind === "node" ? `Runs ${places.join(", ")}` : `On ${places.join(", ")}`}</p>}
      {findings !== undefined && <span className="sr-only">{findings} findings</span>}
      {item.kind === "workload" && <Handle type="source" position={Position.Right} className="!size-1.5 !border-0 !bg-line-strong" isConnectable={false} />}
    </div>
  );
}
const nodeTypes = { item: MapNodeView };
const FIT = { padding: "5%", maxZoom: 1.1 } as const;

function Diagram({ map, onSelect }: { map: InfraMap; onSelect: (id: string | null) => void }) {
  const { nodes, edges } = useMemo(() => {
    const positions = layoutMap(map);
    // Placement is written on the cards. Lines to the nodes would run behind other workloads and look like theirs.
    const runs = map.edges.filter((e) => e.kind === "runs_on");
    const label = (id: string) => map.nodes.find((n) => n.id === id)?.label ?? id;
    const placesOf = (id: string) => [...runs.filter((e) => e.source === id).map((e) => label(e.target)), ...runs.filter((e) => e.target === id).map((e) => label(e.source))].sort();
    return {
      nodes: map.nodes.map((item): FlowNode => ({ id: item.id, type: "item", position: positions.get(item.id) ?? { x: 0, y: 0 }, data: { item, places: placesOf(item.id) }, ariaLabel: `${words(item.kind)} ${item.label}, ${basisText(item.basis)}` })),
      edges: map.edges.filter((e) => e.kind === "depends_on").map((e): Edge => ({
        id: `${e.source}|${e.target}`, source: e.source, target: e.target, markerEnd: { type: MarkerType.ArrowClosed, color: "var(--ink-2)" },
        style: { stroke: "var(--ink-2)", strokeWidth: 1.75, strokeDasharray: declaredOnly(e.basis) ? "6 5" : undefined },
        ariaLabel: `${e.source} depends on ${e.target}, ${basisText(e.basis)}`,
      })),
    };
  }, [map]);
  return (
    <div className="h-[34rem] overflow-hidden rounded-md border border-line bg-surface">
      <ReactFlow defaultNodes={nodes} defaultEdges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={FIT} minZoom={0.2} nodesConnectable={false} deleteKeyCode={null}
        onSelectionChange={({ nodes: chosen }) => { onSelect(chosen[0]?.id ?? null); }}>
        <Background color="var(--line)" gap={22} /><Controls showInteractive={false} fitViewOptions={FIT} />
      </ReactFlow>
    </div>
  );
}

const Key = ({ dashed, children }: { dashed?: boolean; children: string }) => (
  <span className="flex items-center gap-2"><svg aria-hidden width="28" height="6"><line x1="0" y1="3" x2="28" y2="3" stroke="var(--ink-2)" strokeWidth="2" strokeDasharray={dashed ? "6 4" : undefined} /></svg>{children}</span>
);

export function InfrastructureMap() {
  const { id, scan, gate, picker } = useSelectedScan();
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error, refetch } = useQuery({ queryKey: ["map", id], queryFn: () => api.map(id ?? ""), enabled: Boolean(id) });
  const item = data?.nodes.find((n) => n.id === selected);
  return (
    <>
      <PageHeader title="Infrastructure map" actions={picker}>Components seen in live data, together with what the blueprints declare.</PageHeader>
      {gate ?? (error ? <ErrorNote error={error} retry={() => void refetch()} /> : !data ? <Loading /> : data.nodes.length === 0 ? <Empty title="This scan found no components" /> : (
        <div className="space-y-4">
          {scan?.fixture_data && <FixtureNote />}
          <div>
            <div className="mb-3 flex flex-wrap gap-x-6 gap-y-2 text-sm text-ink-2"><Key>Observed in live data</Key><Key dashed>Declared in a blueprint only</Key></div>
            <Diagram key={data.scan_id} map={data} onSelect={setSelected} />
          </div>
          {item && (
            <Card title={item.label} actions={<Badge>{basisText(item.basis)}</Badge>}>
              <dl className="grid gap-x-6 gap-y-1 text-sm sm:grid-cols-[auto_1fr]">
                <dt className="text-ink-2">Type</dt><dd>{item.data.type ?? words(item.kind)}</dd>
                {item.data.ready !== undefined && <><dt className="text-ink-2">Ready replicas</dt><dd>{item.data.ready} of {item.data.desired}</dd></>}
                {item.data.declared_replicas !== undefined && <><dt className="text-ink-2">Declared replicas</dt><dd>{item.data.declared_replicas}</dd></>}
                <dt className="text-ink-2">Findings</dt><dd>{item.data.findings ? <Link className="underline underline-offset-2" to={`/findings?scan=${data.scan_id}&resource=${encodeURIComponent(item.label)}`}>{item.data.findings}</Link> : "None"}</dd>
                <dt className="text-ink-2">Evidence</dt><dd className="font-mono text-xs">{item.refs.join(", ") || "None"}</dd>
              </dl>
            </Card>
          )}
          <Card title="Relationships" flush>
            <Table caption="Relationships" rows={data.edges} rowKey={(e) => `${e.source}|${e.target}|${e.kind}`} columns={[
              { header: "From", cell: (e) => e.source.replace(/^\w+:/, "") }, { header: "Relationship", cell: (e) => words(e.kind) },
              { header: "To", cell: (e) => e.target.replace(/^\w+:/, "") }, { header: "Basis", cell: (e) => basisText(e.basis) },
              { header: "Evidence", cell: (e) => <span className="font-mono text-xs">{e.refs.join(", ") || "None"}</span> },
            ]} />
          </Card>
        </div>
      ))}
    </>
  );
}
