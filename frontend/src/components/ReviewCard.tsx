import { useEffect, useState } from "react";
import Markdown from "react-markdown";
import { api, post } from "../api";
import Info from "./Info";

/** On-demand weekly AI review. One cached call on computed results; never runs unless you click. */
export default function ReviewCard() {
  const [r, setR] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [usage, setUsage] = useState<any>(null);
  const load = () => { api("/review").then(setR).catch(() => {}); api("/usage").then(setUsage).catch(() => {}); };
  useEffect(load, []);
  const run = async (force: boolean) => {
    setBusy(true); setErr("");
    try { setR(await post(`/review?force=${force}`)); api("/usage").then(setUsage); } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  const has = r && r.text;
  return (
    <div className="card">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>Weekly AI review <Info id="weekly_review" /></h3>
        <div className="row">
          {has && <button disabled={busy} onClick={() => run(true)}>Regenerate</button>}
          <button className="primary" disabled={busy} onClick={() => run(false)}>{busy ? "Writing…" : has ? "Update" : "Write this week’s review"}</button>
        </div>
      </div>
      {err && <p className="err">{err}</p>}
      {has ? <div className="msg" style={{ maxWidth: "none" }}><Markdown>{r.text}</Markdown></div>
        : <p className="sub" style={{ margin: 0 }}>Reads the results above (not your raw data), weighs them against your goals and writes a short plan. About 3–6 cents per review; nothing runs until you click.</p>}
      <p className="note" style={{ marginTop: 8 }}>
        {has && `Written ${String(r.created_at).replace("T", " ")} · ${r.model} · $${(r.cost_usd ?? 0).toFixed(3)}${r.cached ? " · unchanged data, served from cache (free)" : ""}`}
        {usage && ` ${has ? "· " : ""}AI spend today $${usage.today_usd.toFixed(3)} of $${usage.budget_usd.toFixed(2)} cap`}
      </p>
    </div>
  );
}
