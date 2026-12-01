import { useEffect, useState } from "react";
import { api, put } from "../api";
import Info from "../components/Info";

const GOALS = [["running", "Running / endurance event"], ["strength", "Strength / lifting"], ["general", "General fitness & health"], ["weight", "Weight / body composition"]];

export default function Profile() {
  const [p, setP] = useState<any>({ goals: [] });
  const [msg, setMsg] = useState("");
  useEffect(() => { api("/profile").then((d) => setP({ goals: [], ...d })); }, []);
  const set = (k: string, v: any) => setP({ ...p, [k]: v === "" ? null : v });
  const save = async () => { try { await put("/profile", p); setMsg("Saved. Recommendations and the coach now use this."); } catch (e: any) { setMsg(e.message); } };
  const num = (k: string) => (e: any) => set(k, e.target.value === "" ? "" : Number(e.target.value));
  return (
    <>
      <h2>Profile &amp; goals</h2><p className="sub">Used to tailor recommendations (training phase, sleep target) and given to the coach chat.</p>
      <div className="card">
        <label className="f">Goals<Info id="goals" /></label>
        <div className="tabs">{GOALS.map(([k, l]) => <span key={k} className={`tab ${p.goals.includes(k) ? "on" : ""}`}
          onClick={() => set("goals", p.goals.includes(k) ? p.goals.filter((x: string) => x !== k) : [...p.goals, k])}>{l}</span>)}</div>
        <div className="grid g3">
          <div><label className="f">Race / event name</label><input style={{ width: "100%" }} value={p.race_name ?? ""} onChange={(e) => set("race_name", e.target.value)} /></div>
          <div><label className="f">Race date<Info id="race_date" /></label><input type="date" value={p.race_date ?? ""} onChange={(e) => set("race_date", e.target.value)} /></div>
          <div><label className="f">Distance (km)<Info id="race_distance" /></label><input type="number" value={p.race_distance_km ?? ""} onChange={num("race_distance_km")} /></div>
          <div><label className="f">Target time<Info id="target_time" /></label><input placeholder="1:45:00" value={p.target_time ?? ""} onChange={(e) => set("target_time", e.target.value)} /></div>
          <div><label className="f">Training days available / week<Info id="days_available" /></label><input type="number" min={1} max={7} value={p.weekly_days_available ?? ""} onChange={num("weekly_days_available")} /></div>
          <div><label className="f">Max HR (leave blank to estimate)<Info id="max_hr" live={p.max_hr ? `currently ${p.max_hr} bpm` : "not set: estimated from your workouts"} /></label><input type="number" value={p.max_hr ?? ""} onChange={num("max_hr")} /></div>
          <div><label className="f">Sleep target (h)<Info id="sleep_target" live={p.sleep_target_h ? `currently ${p.sleep_target_h} h` : "not set: using the default"} /></label><input type="number" step="0.25" value={p.sleep_target_h ?? ""} onChange={num("sleep_target_h")} /></div>
        </div>
        <div className="spacer" /><label className="f">Injuries / limitations<Info id="injuries" /></label><textarea rows={2} value={p.injuries ?? ""} onChange={(e) => set("injuries", e.target.value)} />
        <div className="spacer" /><label className="f">Anything else the coach should know<Info id="profile_notes" /></label><textarea rows={2} value={p.notes ?? ""} onChange={(e) => set("notes", e.target.value)} />
        <div className="row" style={{ marginTop: 12 }}><button className="primary" onClick={save}>Save profile</button><span className="note">{msg}</span></div>
      </div>
    </>
  );
}
