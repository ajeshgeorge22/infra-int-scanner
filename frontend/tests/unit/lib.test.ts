import { chooseSeries, colorMap, niceTicks, timeTicks } from "@/components/charts";
import { initialValues, KINDS, toPayload } from "@/lib/connectionFields";
import { formatDuration, formatValue, safeHref, timeAgo } from "@/lib/format";
import { layoutMap } from "@/lib/layout";
import { changeText } from "@/pages/Compare";
import { query } from "@/services/api";
import type { ConnectionKind, InfraMap, MetricChange } from "@/types/api";

describe("formatting", () => {
  it.each([
    [0.123, "ratio", "12.3%"], [0.0421, "s", "42 ms"], [4.2, "s", "4.2 s"], [1536, "bytes", "1.5 KiB"],
    [5 * 2 ** 20, "bytes/s", "5 MiB/s"], [0, "bytes", "0 B"], [1234, "req/s", "1,234 req/s"], [null, "s", "No data"],
    [1, "instances", "1 instance"], [1, "s", "1 s"], [1, "req/s", "1 req/s"],
  ])("formats %s %s", (value, unit, expected) => { expect(formatValue(value, unit)).toBe(expected); });
  it("formats durations and ages", () => {
    expect(formatDuration(4.25)).toBe("4.3 s");
    expect(formatDuration(125)).toBe("2 min 5 s");
    expect(timeAgo("2026-01-01T00:00:00Z", Date.parse("2026-01-01T02:10:00Z"))).toBe("2 hours ago");
  });
  it("only links to web addresses", () => {
    expect(safeHref("http://grafana/d/1")).toBeTruthy();
    expect(safeHref("javascript:alert(1)")).toBeUndefined();
  });
  it("omits empty query values and repeats lists", () => { expect(query({ a: "", b: undefined, c: ["1", "2"], d: 0 })).toBe("?c=1&c=2&d=0"); });
});

describe("axis ticks", () => {
  it.each([[0.93, "ratio"], [34, "requests"], [7.3 * 2 ** 20, "bytes/s"], [0.0004, "ratio"]])("covers %s with few round steps", (max, unit) => {
    const ticks = niceTicks(max, unit);
    expect(ticks[0]).toBe(0);
    expect(ticks.at(-1)).toBeGreaterThanOrEqual(max);
    expect(ticks.length).toBeLessThanOrEqual(6);
  });
});

describe("time axis", () => {
  it.each([120, 300, 3600, 86400, 40 * 86400])("splits %s seconds into equal steps", (length) => {
    const start = 1_790_000_123;
    const ticks = timeTicks(start, start + length) ?? [];
    const steps = new Set(ticks.slice(1).map((t, i) => t - (ticks[i] ?? 0)));
    expect(steps.size).toBe(1);
    expect(ticks.length).toBeLessThanOrEqual(5);
    expect(ticks[0]).toBeGreaterThanOrEqual(start);
    expect(ticks.at(-1)).toBeLessThanOrEqual(start + length);
  });
  it("leaves very short windows to the chart", () => { expect(timeTicks(0, 30)).toBeUndefined(); });
});

describe("connection form", () => {
  it.each(Object.keys(KINDS) as ConnectionKind[])("starts %s with defaults that produce no credentials", (kind) => {
    expect(toPayload(kind, initialValues(kind)).secrets).toEqual({});
  });
  it("separates credentials from settings", () => {
    const values = { ...initialValues("kubernetes"), api_server: "https://x", namespaces: "a, b,", token: "t" };
    const { config, secrets } = toPayload("kubernetes", values);
    expect(config).toMatchObject({ auth: "token", namespaces: ["a", "b"], timeout_seconds: 10 });
    expect(secrets).toEqual({ token: "t" });
    expect(config).not.toHaveProperty("token");
  });
  it("explains malformed JSON", () => { expect(() => toPayload("prometheus", { metric_mappings: "{" })).toThrow("not valid JSON"); });
});

describe("map layout", () => {
  const node = (id: string, kind: "workload" | "service" | "node" = "workload") => ({ id, label: id, kind, basis: [], refs: [], data: {} });
  const edge = (source: string, target: string) => ({ source, target, kind: "depends_on" as const, basis: [], refs: [] });
  it("puts callers left of dependencies and survives cycles", () => {
    const map: InfraMap = { scan_id: "s", nodes: [node("web"), node("api"), node("db"), node("node:n", "node")], edges: [edge("web", "api"), edge("api", "db")] };
    const at = layoutMap(map);
    const x = (id: string) => at.get(id)?.x ?? -1;
    expect(x("web")).toBeLessThan(x("api"));
    expect(x("api")).toBeLessThan(x("db"));
    const y = (id: string) => at.get(id)?.y ?? -1;
    expect(y("node:n")).toBeGreaterThan(Math.max(y("web"), y("api"), y("db")));
    expect(y("web")).not.toBe(y("api")); // A line from web to db does not run behind api.
    expect(layoutMap({ ...map, edges: [edge("web", "api"), edge("api", "web")] }).size).toBe(4);
  });
});

describe("metric change wording", () => {
  const base: MetricChange = { metric: "m", title: "t", component: "c", unit: "s", before: 1, after: 1, change: 0, change_ratio: 0 };
  it.each([
    [{}, "No change"], [{ change: 0.5, change_ratio: 0.5 }, "+50%"], [{ change: -0.5, change_ratio: -0.5 }, "-50%"],
    [{ change: 4, change_ratio: 4 }, "5.0 times as high"], [{ unit: "ratio", before: 0.455, after: 0.79, change: 0.335, change_ratio: 0.736 }, "+33.5 points"], [{ before: null }, "Only in the second scan"], [{ after: null }, "Only in the first scan"],
  ])("%o", (extra, expected) => { expect(changeText({ ...base, ...extra })).toBe(expected); });
});

describe("chart series", () => {
  const line = (component: string, peak: number, title = component) => ({ metric: "cpu_saturation", component, title, unit: "ratio", ref: title, points: [[0, 0], [60, peak]] as [number, number][] });

  it("keeps the busiest components when a chart is full", () => {
    const series = ["a", "b", "c", "d", "e", "f"].map((name, i) => line(name, 0.1 * (i + 1))).concat(line("storefront", 0.95));
    const chosen = chooseSeries(series, colorMap(series.map((s) => s.component)));
    expect(chosen.map((c) => c.item.component)).toEqual(["b", "c", "d", "e", "f", "storefront"]);
    expect(new Set(chosen.map((c) => c.color)).size).toBe(6);
    expect(chosen[0]?.color).toBe("var(--series-2)"); // Unchanged by the missing first one.
  });

  it("gives calls of the same component different colors", () => {
    const calls = [line("web", 1, "web to api"), line("web", 2, "web to cart")];
    const [first, second] = chooseSeries(calls, colorMap(["web"]));
    expect(first?.color).toBe("var(--series-1)");
    expect(second?.color).toBe("var(--series-2)");
  });
});
