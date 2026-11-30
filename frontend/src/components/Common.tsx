import { Link } from "react-router-dom";

export function NoData({ error }: { error?: { message: string; status?: number } | null }) {
  if (error && error.status !== 404) return <div className="empty err">Something went wrong: {error.message}</div>;
  return (
    <div className="empty">
      <h3>No data yet</h3>
      <p>Import your Garmin export or sync your account to get started.</p>
      <Link className="btn" to="/settings">Go to Data &amp; sync</Link>
    </div>
  );
}

const SEV: Record<string, [string, string, string]> = {
  alert: ["▲", "crit", "Alert"], watch: ["!", "warn", "Watch"], positive: ["✓", "good", "Good"], info: ["i", "", "Info"],
};
export const SevChip = ({ s }: { s: string }) => { const [i, c, l] = SEV[s] ?? SEV.info; return <span className={`chip ${c}`}>{i} {l}</span>; };
export const ConfChip = ({ c }: { c: string }) => <span className={`chip ${c === "strong" ? "blue" : ""}`}>{c}</span>;

export function InsightCard({ i, onDismiss }: { i: any; onDismiss?: (id: string) => void }) {
  return (
    <div className="insight">
      <div className="row" style={{ marginBottom: 4 }}>
        <SevChip s={i.severity} />{i.confidence !== "n/a" && <ConfChip c={i.confidence} />}
        {i.n != null && <span className="note">n={i.n}</span>}{i.window && <span className="note">{i.window}</span>}
        {onDismiss && <button className="link" onClick={() => onDismiss(i.id)} style={{ marginLeft: "auto" }}>Dismiss</button>}
      </div>
      <h4>{i.title}</h4><p>{i.text}</p>
      {i.caveats?.length > 0 && <div className="caveats">{i.caveats.join(" · ")}</div>}
    </div>
  );
}
