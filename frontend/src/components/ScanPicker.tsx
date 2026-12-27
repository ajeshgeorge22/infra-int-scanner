import { Link } from "react-router-dom";
import { buttonClass, Empty, ErrorNote, Loading, Select } from "@/components/ui";
import { scanLabel } from "@/lib/format";
import { useFilters, useReportScans } from "@/lib/hooks";

/** Resolves the scan a page should show: the one in the URL, otherwise the newest with a report. */
export function useSelectedScan() {
  const filters = useFilters();
  const { scans, error, isPending, refetch } = useReportScans();
  const id = filters.get("scan") || scans?.[0]?.id;
  const scan = scans?.find((s) => s.id === id);
  let gate = null;
  if (!id) {
    gate = isPending ? <Loading /> : error ? <ErrorNote error={error} retry={() => void refetch()} /> : (
      <Empty title="No finished scans yet" action={<Link to="/scan" className={buttonClass("primary")}>Start a scan</Link>}>
        This page fills in after the first scan finishes.
      </Empty>
    );
  }
  const options = (scans ?? []).map((s) => ({ value: s.id, label: scanLabel(s) }));
  if (id && !scan) options.unshift({ value: id, label: `Scan ${id.slice(0, 8)}` });
  const picker = id ? <Select label="Scan" hideLabel options={options} value={id} onValue={(scan) => { filters.set({ scan }); }} /> : null;
  return { id, scan, gate, picker };
}
