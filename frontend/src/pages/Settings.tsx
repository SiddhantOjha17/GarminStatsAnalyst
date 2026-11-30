import { useEffect, useRef, useState } from "react";
import { api, post, useApi } from "../api";

export default function Settings() {
  const [tick, setTick] = useState(0);
  const { data: st } = useApi("/status", [tick]);
  const [msg, setMsg] = useState("");
  const file = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (st?.sync?.state !== "running") return;
    const t = setInterval(() => setTick((x) => x + 1), 2000);
    return () => clearInterval(t);
  }, [st?.sync?.state]);
  const doImport = async () => {
    const f = file.current?.files?.[0]; if (!f) return;
    const fd = new FormData(); fd.append("file", f); setMsg("Importing… (large exports can take a minute)");
    try { const r = await fetch("/api/import", { method: "POST", body: fd }); const j = await r.json(); setMsg(r.ok ? `Imported: ${j.daily_rows} daily rows, ${j.activities} activities from ${j.files} files.` : j.detail); setTick((x) => x + 1); }
    catch (e: any) { setMsg(e.message); }
  };
  const act = async (fn: () => Promise<any>) => { try { await fn(); setMsg(""); } catch (e: any) { setMsg(e.message); } setTick((x) => x + 1); };
  return (
    <>
      <h2>Data &amp; sync</h2><p className="sub">Everything stays on this computer. Only chat questions send (computed) summaries to the Anthropic API.</p>
      <div className="grid g2">
        <div className="card"><h3>Status</h3>
          <table><tbody><tr><td>Days of data</td><td>{st?.days ?? "…"} {st?.first && `(${st.first} → ${st.last})`}</td></tr>
            <tr><td>Last sync</td><td>{st?.last_synced ?? "never"}</td></tr>
            <tr><td>Garmin login</td><td>{st?.garmin_logged_in ? "✓ tokens present" : "not logged in"}</td></tr>
            <tr><td>Chat (Anthropic key)</td><td>{st?.chat_configured ? "✓ configured" : "! ANTHROPIC_API_KEY missing in .env"}</td></tr></tbody></table>
        </div>
        <div className="card"><h3>1 · Import your Garmin export (history)</h3>
          <p className="note">Request it at garmin.com → Account → Data Management → Export Your Data. Upload the zip they email you.</p>
          <div className="row"><input type="file" accept=".zip" ref={file} /><button className="primary" onClick={doImport}>Import</button></div>
        </div>
        <div className="card"><h3>2 · Keep it fresh (live sync)</h3>
          {!st?.garmin_logged_in && <p className="note">One-time login in a terminal (handles MFA, password isn’t stored):<br /><code>uv run python -m app.ingest.garmin_sync login</code></p>}
          <div className="row"><button className="primary" disabled={!st?.garmin_logged_in || st?.sync?.state === "running"} onClick={() => act(() => post("/sync"))}>Sync now</button>
            <span className="note">{st?.sync?.state !== "idle" ? `${st?.sync?.state}: ${st?.sync?.message}` : "Also runs daily at 06:15 when logged in."}</span></div>
          {st?.sync?.result && <p className="note">{st.sync.result.days} days, {st.sync.result.activities} activities, {st.sync.result.errors} endpoint errors{st.sync.result.sample_errors?.length ? `: ${st.sync.result.sample_errors[0]}` : ""}</p>}
          <p className="note">Uses the unofficial <code>garminconnect</code> library; Garmin may change things and break it. The export always works as a fallback.</p>
        </div>
        <div className="card"><h3>Try it with demo data</h3>
          <p className="note">Loads a synthetic 8-month history (with planted patterns) so you can explore every page. Only works on an empty database.</p>
          <button disabled={(st?.days ?? 1) > 0} onClick={() => act(() => post("/demo"))}>Load demo data</button></div>
      </div>
      {msg && <p className="note" style={{ marginTop: 12 }}>{msg}</p>}
    </>
  );
}
