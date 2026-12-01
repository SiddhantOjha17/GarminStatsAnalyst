import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import Info from "./Info";

type Imp = { state: "idle" | "running" | "done" | "error"; message: string; stage: string; done: number; total: number; result: any };

const STAGE: Record<string, string> = { upload: "Uploading", reading: "Reading the export", "daily data": "Importing daily health data", workouts: "Importing workouts", done: "Finishing up" };

/** Upload one or more Garmin export zips; shows live progress, then a plain-language report of what was found. */
export default function ImportCard({ imp, onChange }: { imp: Imp | undefined; onChange: () => void }) {
  const file = useRef<HTMLInputElement>(null);
  const [err, setErr] = useState("");
  const [picked, setPicked] = useState(0);
  const running = imp?.state === "running";

  // poll while running; announce completion exactly once so every page reloads its data
  const prev = useRef<string>("idle");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(onChange, 1000);
    return () => clearInterval(t);
  }, [running, onChange]);
  useEffect(() => {
    if (prev.current === "running" && imp?.state === "done") window.dispatchEvent(new Event("data-changed"));
    prev.current = imp?.state ?? "idle";
  }, [imp?.state]);

  const upload = async () => {
    const files = Array.from(file.current?.files ?? []);
    if (!files.length) return;
    setErr("");
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    try {
      const r = await fetch("/api/import", { method: "POST", body: fd });
      if (!r.ok) setErr((await r.json().catch(() => ({}))).detail ?? "Upload failed");
    } catch (e: any) { setErr(e.message); }
    onChange();
  };

  const pct = imp && imp.total > 0 ? Math.round((100 * imp.done) / imp.total) : null;
  return (
    <div className="card">
      <h3>1 · Import your Garmin export (history)<Info id="import_export" /></h3>
      <p className="note">Request it at garmin.com → Account → Data Management → Export Your Data. Upload the zip(s) they email you, without unzipping. Large exports come as several zips: select them all at once.</p>
      <div className="row">
        <input type="file" accept=".zip" multiple ref={file} disabled={running} onChange={() => setPicked(file.current?.files?.length ?? 0)} />
        <button className="primary" disabled={running || picked === 0} onClick={upload}>{running ? "Importing…" : "Import"}</button>
      </div>
      {err && <p className="err" style={{ marginTop: 8 }}>{err}</p>}
      {running && (
        <div style={{ marginTop: 10 }}>
          <div className="note">{imp?.message} {STAGE[imp?.stage ?? ""] ?? ""}{imp && imp.total > 0 ? ` (${imp.done} of ${imp.total})` : "…"}</div>
          <div className="bar" style={{ marginTop: 6, height: 8 }}><div style={{ flex: pct ?? 5, background: "var(--s1)" }} /><div style={{ flex: 100 - (pct ?? 5), background: "var(--surface-2)" }} /></div>
        </div>
      )}
      {imp?.state === "error" && <p className="err" style={{ marginTop: 10 }}>{imp.message}</p>}
    </div>
  );
}

/** "What I found": coverage of each metric, what's missing and why it matters, and any warnings. */
export function ImportReport({ imp }: { imp: Imp | undefined }) {
  const rep = imp?.result?.report;
  if (imp?.state !== "done" || !rep) return null;
  return (
    <div className="card" style={{ gridColumn: "1 / -1" }}>
      <h3>What I found in your export</h3>
      <p>
        <b>{rep.days}</b> days of data{rep.first ? ` (${rep.first} → ${rep.last})` : ""} · <b>{rep.workouts}</b> workouts
        {imp.result.demo_data_removed ? " · demo data was removed first" : ""}.{" "}
        {rep.days > 0 && <Link to="/">See your Today page →</Link>}
      </p>
      {rep.warnings.length > 0 && <ul className="factors">{rep.warnings.map((w: string) => <li key={w}>⚠ {w}</li>)}</ul>}
      <div className="evgrid" style={{ marginTop: 8 }}>
        {rep.coverage.map((c: any) => (
          <div key={c.metric}>
            <div className="k">{c.metric}</div>
            <div className="v">{c.missing ? <span style={{ color: "var(--warn-text)" }}>not found</span> : `${c.days} days`}</div>
            {c.missing && <div className="note">{c.consequence}</div>}
          </div>
        ))}
      </div>
    </div>
  );
}
