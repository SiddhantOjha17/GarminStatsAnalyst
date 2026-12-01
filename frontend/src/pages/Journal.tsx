import { useState } from "react";
import { put, useApi } from "../api";
import Info from "../components/Info";
import { JOURNAL_INFO } from "../infoIds";

const today = () => new Date().toLocaleDateString("en-CA");
const FIELDS: [string, string, string][] = [["weight_kg", "Weight (kg)", "0.1"], ["body_fat", "Body fat %", "0.1"], ["soreness", "Soreness 1–5", "1"], ["mood", "Mood 1–5", "1"],
  ["rpe", "Session effort (RPE 1–10)", "1"], ["alcohol", "Alcoholic drinks", "1"], ["caffeine", "Caffeine (cups)", "1"], ["illness", "Feeling ill? (1 = yes)", "1"]];

export default function Journal() {
  const [tick, setTick] = useState(0);
  const { data: rows } = useApi<any[]>("/journal", [tick]);
  const [form, setForm] = useState<Record<string, string>>({ date: today() });
  const [msg, setMsg] = useState("");
  const save = async () => {
    const body: any = { date: form.date };
    for (const [k] of FIELDS) if (form[k] !== undefined && form[k] !== "") body[k] = Number(form[k]);
    if (form.notes) body.notes = form.notes;
    try { await put("/journal", body); setMsg("Saved"); setTick((t) => t + 1); } catch (e: any) { setMsg(e.message); }
  };
  return (
    <>
      <h2>Journal <Info id="journal_why" /></h2>
      <p className="sub">Your band can’t see alcohol, caffeine, soreness or weight. Logging them (10 seconds a day) is what lets pattern detection find what really moves your HRV and sleep. Pattern tests need ~30 days of entries per factor.</p>
      <div className="card">
        <div className="grid g4">
          <div><label className="f">Date</label><input type="date" value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} /></div>
          {FIELDS.map(([k, l, step]) => <div key={k}><label className="f">{l}{JOURNAL_INFO[k] && <Info id={JOURNAL_INFO[k]} />}</label><input type="number" step={step} style={{ width: "100%" }} value={form[k] ?? ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></div>)}
        </div>
        <div className="spacer" /><label className="f">Notes</label><textarea rows={2} value={form.notes ?? ""} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
        <div className="row" style={{ marginTop: 10 }}><button className="primary" onClick={save}>Save entry</button><span className="note">{msg}</span></div>
      </div>
      <div className="spacer" />
      <div className="card"><h3>Recent entries</h3>
        <table><thead><tr><th>Date</th>{FIELDS.map(([k, l]) => <th key={k}>{l.split(" ")[0]}</th>)}<th>Notes</th></tr></thead><tbody>
          {(rows ?? []).map((r) => <tr key={r.date}><td>{r.date}</td>{FIELDS.map(([k]) => <td key={k}>{r[k] ?? ""}</td>)}<td>{r.notes ?? ""}</td></tr>)}</tbody></table></div>
    </>
  );
}
