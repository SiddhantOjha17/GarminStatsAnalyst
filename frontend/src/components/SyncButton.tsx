import { useCallback, useEffect, useRef, useState } from "react";
import { api, post } from "../api";
import Info from "./Info";

type Sync = { state: "idle" | "running" | "done" | "error" | "auth_required"; message: string; result?: any };

/** Global "Refresh data" button: starts a Garmin sync, shows progress, and calls onDone() when it finishes. */
export default function SyncButton({ onDone }: { onDone: () => void }) {
  const [sync, setSync] = useState<Sync>({ state: "idle", message: "" });
  const [info, setInfo] = useState<{ last_synced: string | null; garmin_logged_in: boolean } | null>(null);
  const [err, setErr] = useState("");
  const prev = useRef<Sync["state"]>("idle");

  const load = useCallback(async () => {
    try {
      const st = await api("/status");
      setInfo({ last_synced: st.last_synced, garmin_logged_in: st.garmin_logged_in });
      setSync(st.sync);
    } catch { /* backend restarting; try again on next tick */ }
  }, []);

  useEffect(() => { load(); }, [load]);

  // poll while a sync is running (also picks up a sync started elsewhere, e.g. the daily schedule)
  useEffect(() => {
    if (sync.state !== "running") return;
    const t = setInterval(load, 1500);
    return () => clearInterval(t);
  }, [sync.state, load]);

  // fire onDone only on a running -> done transition, never on first load
  useEffect(() => {
    if (prev.current === "running" && sync.state === "done") onDone();
    prev.current = sync.state;
  }, [sync.state, onDone]);

  const click = async () => {
    setErr("");
    setSync({ state: "running", message: "Starting…" });
    try { await post("/sync"); } catch (e: any) {
      if (e.status !== 409) { setErr(e.message); setSync({ state: "idle", message: "" }); return; }
    }
    load();
  };

  const running = sync.state === "running";
  return (
    <div className="syncbox">
      <button className="primary" style={{ width: "100%" }} disabled={running} onClick={click}>
        <span className={running ? "spin" : ""}>↻</span> {running ? "Syncing…" : "Refresh data"}
      </button>
      <div className="note" style={{ marginTop: 6 }}>
        {err ? <span className="err">{err}</span>
          : running ? sync.message
          : sync.state === "auth_required" ? <span className="err">{sync.message}</span>
          : sync.state === "error" ? <span className="err">{sync.message}</span>
          : sync.state === "done" ? `Updated: ${sync.result?.days ?? 0} days, ${sync.result?.activities ?? 0} activities${sync.result?.errors ? `, ${sync.result.errors} endpoint errors` : ""}`
          : info?.garmin_logged_in === false ? "Not logged in to Garmin yet (see Data & sync)"
          : info?.last_synced ? `Last sync: ${info.last_synced}` : "Never synced"}{" "}<Info id="live_sync" />
      </div>
    </div>
  );
}
