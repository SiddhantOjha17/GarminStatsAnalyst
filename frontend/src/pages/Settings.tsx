import { useCallback, useEffect, useState } from "react";
import { api, post, useApi } from "../api";
import ImportCard, { ImportReport } from "../components/ImportCard";
import Info from "../components/Info";

export default function Settings() {
  const [tick, setTick] = useState(0);
  const { data: st } = useApi("/status", [tick]);
  const { data: use } = useApi("/usage", [tick]);
  const [msg, setMsg] = useState("");
  const bump = useCallback(() => setTick((x) => x + 1), []);
  useEffect(() => {
    if (st?.sync?.state !== "running") return;
    const t = setInterval(bump, 2000);
    return () => clearInterval(t);
  }, [st?.sync?.state, bump]);
  const act = async (fn: () => Promise<any>) => { try { await fn(); setMsg(""); } catch (e: any) { setMsg(e.message); } setTick((x) => x + 1); };
  return (
    <>
      <h2>Data &amp; sync</h2><p className="sub">Everything stays on this computer. Only chat questions send (computed) summaries to the Anthropic API.</p>
      <div className="grid g2">
        <div className="card"><h3>Status</h3>
          <table><tbody><tr><td>Days of data<Info id="status_days" /></td><td>{st?.days ?? "…"} {st?.first && `(${st.first} → ${st.last})`}</td></tr>
            <tr><td>Last sync<Info id="last_sync" /></td><td>{st?.last_synced ?? "never"}</td></tr>
            <tr><td>Garmin login<Info id="garmin_login" /></td><td>{st?.garmin_logged_in ? "✓ tokens present" : "not logged in"}</td></tr>
            <tr><td>Chat (Anthropic key)<Info id="chat_key" /></td><td>{st?.chat_configured ? "✓ configured" : "! ANTHROPIC_API_KEY missing in .env"}</td></tr></tbody></table>
        </div>
        <ImportCard imp={st?.import} onChange={bump} />
        <div className="card"><h3>2 · Keep it fresh (live sync)<Info id="live_sync" /></h3>
          {!st?.garmin_logged_in && <p className="note">One-time login in a terminal (handles MFA, password isn’t stored):<br /><code>uv run python -m app.ingest.garmin_sync login</code></p>}
          <div className="row"><button className="primary" disabled={!st?.garmin_logged_in || st?.sync?.state === "running"} onClick={() => act(() => post("/sync"))}>Sync now</button>
            <span className="note">{st?.sync?.state !== "idle" ? `${st?.sync?.state}: ${st?.sync?.message}` : "Also runs daily at 06:15 when logged in."}</span></div>
          {st?.sync?.result && <p className="note">{st.sync.result.days} days, {st.sync.result.activities} activities, {st.sync.result.errors} endpoint errors{st.sync.result.sample_errors?.length ? `: ${st.sync.result.sample_errors[0]}` : ""}</p>}
          <p className="note">Uses the unofficial <code>garminconnect</code> library; Garmin may change things and break it. The export always works as a fallback.</p>
        </div>
        <div className="card"><h3>AI spend<Info id="ai_spend" /></h3>
          {use ? <><table><tbody>
            <tr><td>Today</td><td>${use.today_usd.toFixed(3)} of ${use.budget_usd.toFixed(2)} daily cap</td></tr>
            <tr><td>All time</td><td>${use.all_time_usd.toFixed(3)}</td></tr>
            {use.last_30d.map((p: any) => <tr key={p.purpose}><td>{p.purpose} (30d)</td><td>{p.n} calls · ${(p.cost ?? 0).toFixed(3)}</td></tr>)}</tbody></table>
            <p className="note">Chat: {use.models.chat} · Review: {use.models.review}. Change the cap with <code>LLM_DAILY_BUDGET_USD</code> in .env.</p></> : <p className="note">…</p>}
        </div>
        <div className="card"><h3>Try it with demo data</h3>
          <p className="note">Loads a synthetic 8-month history (with planted patterns) so you can explore every page. Only works on an empty database. Importing your real export later removes the demo data automatically.</p>
          <button disabled={(st?.days ?? 1) > 0} onClick={() => act(() => post("/demo"))}>Load demo data</button></div>
      </div>
      <div style={{ marginTop: 14 }}><div className="grid"><ImportReport imp={st?.import} /></div></div>
      {msg && <p className="note" style={{ marginTop: 12 }}>{msg}</p>}
    </>
  );
}
