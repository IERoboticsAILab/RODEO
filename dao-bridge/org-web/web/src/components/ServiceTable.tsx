import { Service } from "../lib/types";
import { formatUnitsString } from "../lib/units";

// 0x8464135c8F25Da09e49BC8782676a84730C318bC -> 0x8464…18bC (full address on hover)
function shortAddr(a: string): string {
  return a && a.length > 12 ? `${a.slice(0, 6)}…${a.slice(-4)}` : a;
}

type ServiceRow = Service & {
  // optional normalized fields added by fetch wrappers
  priceToken?: string | number;
  priceIec?: string | number;
  priceWei?: string | number;
  owner?: string;
};

function priceLabel(row: ServiceRow): string {
  if (row.priceToken != null) return String(row.priceToken);
  if (row.priceIec != null) return String(row.priceIec);
  if (row.priceWei != null) return formatUnitsString(row.priceWei, 18, 4);
  if ((row as any).price != null) return String((row as any).price);
  return "0";
}

// A robot's agent can't edit a service on chain: a changed service is registered again and the old
// copy deactivated. Hide those outdated copies (inactive, same creator and kind as an active one); a
// service that is only switched off, with no newer copy, stays visible.
export function withoutOutdated<T extends ServiceRow>(rows: T[]): { rows: T[]; hidden: number } {
  const kind = (r: T) => `${(r.creator || r.owner || "").toLowerCase()}|${r.serviceCategory}|${r.serviceType}`;
  const live = new Set(rows.filter(r => r.active).map(kind));
  const shown = rows.filter(r => r.active || !live.has(kind(r)));
  return { rows: shown, hidden: rows.length - shown.length };
}

// colors
const YES_BG = "#a1d99b";
const NO_BG  = "#fc9272";

const badgeStyle = (bg: string): React.CSSProperties => ({
  backgroundColor: bg,
  color: "#111827",
});

export default function ServiceTable({
  rows,
  onAction,
}: {
  rows: ServiceRow[];
  onAction?: (id: number, action: "remove" | "activate" | "busy-on" | "busy-off") => void;
}) {
  const { rows: shown, hidden } = withoutOutdated(rows);
  return (
    <div className="card overflow-x-auto">
      <table className="table">
        <thead>
          <tr className="tr bg-gray-50 dark:bg-neutral-900">
            <th className="th">ID</th>
            <th className="th">Name</th>
            <th className="th">Price</th>
            <th className="th">Category</th>
            <th className="th">Type</th>
            <th className="th">Owner</th>
            <th className="th w-20 text-center">Active</th>
            <th className="th w-2 text-center">Status</th>
            {onAction ? <th className="th !text-center w-[16rem]">Actions</th> : null}
          </tr>
        </thead>
        <tbody>
          {shown.map((row) => {
            const activeAction  = row.active ? "remove" : "activate";
            const activeLabel  = row.active ? "Deactivate" : "Activate";
            const busyAction = row.busy ? "busy-off" : "busy-on";
            const busyLabel = row.busy ? "Set-Free" : "Set-Busy";
            return (
              <tr key={row.id} className="tr">
                <td className="td">{row.id}</td>
                <td className="td">{row.name ?? (row as any).serviceName ?? ""}</td>
                <td className="td">{priceLabel(row)} IEC</td>
                <td className="td">{row.serviceCategory ?? ""}</td>
                <td className="td">{row.serviceType}</td>
                <td className="td font-mono text-xs whitespace-nowrap" title={row.owner ?? row.creator}>
                  {shortAddr(row.owner ?? row.creator)}
                </td>
                <td className="td">
                  <span className="badge" style={badgeStyle(row.active ? YES_BG : NO_BG)}>{row.active ? "Yes" : "No"}</span>
                </td>
                <td className="td">
                  <span className="badge" style={badgeStyle(row.busy ? NO_BG : YES_BG)}>{row.busy ? "Busy" : "Free"}</span>
                </td>
                {onAction ? (
                  <td className="td min-w-[12rem]">
                    <div className="flex justify-center gap-2">
                      <button className="btn focus-ring" onClick={() => onAction(row.id, busyAction)}>
                        {busyLabel}
                      </button>
                      <button className="btn focus-ring" onClick={() => onAction(row.id, activeAction)}>
                        {activeLabel}
                      </button>
                    </div>
                  </td>
                ) : null}
              </tr>
            );
          })}
        </tbody>
      </table>
      {hidden ? (
        <p className="text-xs opacity-60 px-3 py-2">
          {hidden} outdated {hidden === 1 ? "version" : "versions"} of these services hidden (replaced on chain when a robot updated its service).
        </p>
      ) : null}
    </div>
  );
}
