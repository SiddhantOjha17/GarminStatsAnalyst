import { Link } from "react-router-dom";
import { INSIGHT_INFO } from "../infoIds";
import Info from "./Info";

export function NoData({ error }: { error?: { message: string; status?: number } | null }) {
  if (error && error.status !== 404) return <div className="empty err">Something went wrong: {error.message}</div>;
  return (
    <div className="card" style={{ maxWidth: 680, margin: "30px auto" }}>
      <h2 style={{ marginBottom: 6 }}>Welcome 👋</h2>
      <p className="sub">This app turns your Garmin data into baselines, trends, patterns and a coach you can ask questions. Everything stays on this computer. Three steps to get going:</p>
      <ol style={{ lineHeight: 1.7, paddingLeft: 20 }}>
        <li><b>Request your data from Garmin.</b> On garmin.com go to <i>Account → Data Management → Export Your Data</i>. They email a download link (usually within hours, sometimes a day or two).</li>
        <li><b>Upload the zip here</b> on <Link to="/settings">Data &amp; sync</Link>, without unzipping it. If Garmin sent several zips, select them all at once. You'll see progress and a summary of what was found.</li>
        <li><b>Optional:</b> log in once from a terminal to keep it fresh with the Refresh data button, and add an Anthropic key to <code>.env</code> to enable the AI coach.</li>
      </ol>
      <div className="row"><Link className="btn" to="/settings">Go to Data &amp; sync</Link><span className="note">Want a look around first? Load the demo data there.</span></div>
    </div>
  );
}

const SEV: Record<string, [string, string, string]> = {
  alert: ["▲", "crit", "Alert"], watch: ["!", "warn", "Watch"], positive: ["✓", "good", "Good"], info: ["i", "", "Info"],
};
export const SevChip = ({ s }: { s: string }) => { const [i, c, l] = SEV[s] ?? SEV.info; return <span className={`chip ${c}`}>{i} {l}</span>; };
export const ConfChip = ({ c }: { c: string }) => <span className={`chip ${c === "strong" ? "blue" : ""}`}>{c}</span>;

const sgn = (v: number, d = 2) => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d);

function Evidence({ i }: { i: any }) {
  const ev = i.evidence ?? {};
  if (i.kind !== "lag_correlation" || ev.rho == null) return null;
  const when = ev.lag === 0 ? "same day / night" : `${ev.lag} day${ev.lag > 1 ? "s" : ""} later`;
  const rows: [string, string, string][] = [
    ["Spearman ρ", sgn(ev.rho), "evidence_rho"],
    ["95% confidence interval", `${sgn(ev.ci[0])} … ${sgn(ev.ci[1])}`, "evidence_ci"],
    ["Adjusted p (q)", ev.q < 0.001 ? "< 0.001" : ev.q.toFixed(3), "evidence_q"],
    ["Paired days", `${ev.n} (effective ${Math.round(ev.n_eff)})`, "evidence_pairs"],
    ["Effect per SD", `${sgn(ev.effect_per_sd, 1)} ${ev.effect_unit ?? ""}`.trim(), "evidence_effect"],
    ["Tests run", String(ev.tests_run), "fdr"],
  ];
  return (
    <details className="evidence">
      <summary>Details</summary>
      <div className="evgrid">
        <div><div className="k">Timing</div><div className="v">{when}</div></div>
        {rows.map(([k, v, id]) => <div key={k}><div className="k">{k}<Info id={id} /></div><div className="v">{v}</div></div>)}
      </div>
    </details>
  );
}

export function InsightCard({ i, onDismiss }: { i: any; onDismiss?: (id: string) => void }) {
  const infoId = INSIGHT_INFO[`${i.kind}:${i.metric}`] ?? INSIGHT_INFO[i.kind];
  return (
    <div className="insight">
      <div className="row" style={{ marginBottom: 4 }}>
        <SevChip s={i.severity} />{i.confidence !== "n/a" && <><ConfChip c={i.confidence} /><Info id="confidence" /></>}
        {i.n != null && <span className="note">n={i.n}</span>}{i.window && <span className="note">{i.window}</span>}
        {onDismiss && <button className="link" onClick={() => onDismiss(i.id)} style={{ marginLeft: "auto" }}>Dismiss</button>}
      </div>
      <h4>{i.title}{infoId && <Info id={infoId} />}</h4><p>{i.text}</p>
      <Evidence i={i} />
      {i.caveats?.length > 0 && (
        <div className="caveats">
          {i.caveats.map((c: string, k: number) => <span key={k}>{k > 0 && " · "}{c}{c.startsWith("Partly built in") && <Info id="partly_built_in" />}</span>)}
        </div>
      )}
    </div>
  );
}
