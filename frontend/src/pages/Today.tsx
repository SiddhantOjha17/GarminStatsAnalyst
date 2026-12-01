import { fmt, useApi } from "../api";
import { InsightCard, NoData } from "../components/Common";
import Info from "../components/Info";
import ReviewCard from "../components/ReviewCard";
import { METRIC_INFO } from "../infoIds";

const READY: Record<string, [string, string]> = { green: ["✓", "Ready"], amber: ["!", "Take it easier"], red: ["▲", "Recover"], unknown: ["–", "Unknown"] };

export default function Today() {
  const { data: s, error, loading } = useApi("/summary");
  if (loading) return <p className="sub">Loading…</p>;
  if (error || !s) return <NoData error={error} />;
  const r = s.readiness, [icon, word] = READY[r.state] ?? READY.unknown;
  const keys = ["rhr", "hrv_overnight_avg", "sleep_h", "stress_avg", "body_battery_high", "spo2_avg", "skin_temp_dev", "steps"].filter((k) => s.baselines[k]);
  return (
    <>
      <h2>Today</h2><p className="sub">Latest data: {s.last_date}. Everything is compared with <i>your own</i> 60-day baseline.</p>
      <div className="grid g2">
        <div className="card">
          <h3>Readiness <Info id="readiness" live={`${r.state}, score ${r.score ?? "–"}`} /></h3>
          <div className="ready">
            <span className={`big ${r.state}`}>{icon} {word}</span>
            <ul className="factors">{r.factors.filter((f: any) => f.points !== 0).map((f: any) => <li key={f.factor}><b>{f.factor}</b> ({f.points}): {f.detail}</li>)}
              {r.factors.every((f: any) => f.points === 0) && <li>No recovery markers are flagged.</li>}</ul>
          </div>
          {r.message && <p className="note">{r.message}</p>}
          {s.phase && <p className="note" style={{ marginTop: 10 }}>Phase: <b>{s.phase.phase}</b> · {s.phase.days_to_race} days to {s.phase.race ?? "race"} <Info id="phase" live={`${s.phase.days_to_race} days to go`} /></p>}
        </div>
        <div className="card">
          <h3>Recommendations <Info id="recommendations" /></h3>
          {s.recommendations.length === 0 && <p className="sub">Nothing to flag.</p>}
          {s.recommendations.map((x: any) => <div key={x.title} className={`rec ${x.category}`}><h4>{x.title}</h4><p>{x.detail}</p></div>)}
        </div>
      </div>
      <div className="spacer" />
      <ReviewCard />
      <div className="spacer" />
      <p className="note" style={{ margin: "0 0 8px" }}>Latest value · your usual · 7-day trend against your usual <Info id="usual_chip" /></p>
      <div className="grid g4">
        {keys.map((k) => { const b = s.baselines[k]; const z = b.z7; const bad = z != null && ((b.direction === "up_bad" && z >= 1.5) || (b.direction === "down_bad" && z <= -1.5));
          const good = z != null && ((b.direction === "up_bad" && z <= -1.5) || (b.direction === "down_bad" && z >= 1.5));
          return (
            <div className="card tile" key={k}>
              <div className="label">{b.label}{b.stale_days > 0 ? ` (${b.stale_days}d old)` : ""}{METRIC_INFO[k] && <Info id={METRIC_INFO[k]} live={b.baseline == null ? undefined : `usual ${fmt(b.baseline, b.decimals)} ${b.unit} · typical swing ±${fmt(b.spread, b.decimals)} · based on ${b.n_obs} days`} />}</div>
              <div className="value">{fmt(b.value, b.decimals)}<span className="note"> {b.unit}</span></div>
              <div className="meta">usual {fmt(b.baseline, b.decimals)} · 7d <span className={`chip ${bad ? "warn" : good ? "good" : ""}`}>{bad ? "! " : good ? "✓ " : ""}{z == null ? "–" : (z > 0 ? "+" : "") + z.toFixed(1)} SD</span></div>
            </div>);
        })}
      </div>
      <div className="spacer" />
      <div className="grid g3">
        <div className="card tile"><div className="label">HRV trend (7-night vs 60-night band) <Info id="hrv_trend" live={s.hrv && s.hrv.band_ms ? `your band ${s.hrv.band_ms[0]}–${s.hrv.band_ms[1]} ms, baseline ${s.hrv.baseline_ms} ms` : undefined} /></div>
          {s.hrv && s.hrv.status !== "insufficient" ? <><div className="value">{s.hrv.current_ms}<span className="note"> ms</span></div>
            <div className="meta"><span className={`chip ${s.hrv.status === "below" ? "warn" : s.hrv.status === "above" ? "good" : ""}`}>{s.hrv.status === "below" ? "! " : s.hrv.status === "above" ? "✓ " : ""}{s.hrv.status} band</span> {s.hrv.band_ms[0]}–{s.hrv.band_ms[1]} ms</div></>
            : <div className="meta">{s.hrv?.reason ?? "Not enough HRV data"}</div>}</div>
        <div className="card tile"><div className="label">Training load (acute : chronic) <Info id="acwr" live={s.load ? `ratio ${s.load.acwr}` : "hidden until there is enough regular training"} /></div>
          {s.load ? <><div className="value">{s.load.acwr}</div><div className="meta">sweet spot 0.8–1.3 · week load {fmt(s.load.week_load, 0)}</div></> : <div className="meta">Need ≥4 weeks of activities</div>}</div>
        <div className="card tile"><div className="label">Illness / overreach check <Info id="illness" /></div>
          <div className="value" style={{ fontSize: 18 }}>{s.illness.status === "normal" ? "✓ Nothing unusual" : s.illness.status === "insufficient" ? "–" : s.illness.status === "alert" ? "▲ Alert" : "! Watch"}</div>
          <div className="meta">{s.illness.status === "insufficient" ? s.illness.reason : `peak ${s.illness.peak_signals_last3d} of 5 signals off in the last 3 days (${s.illness.signals_flagged_today} today)`}</div></div>
      </div>
      {s.alerts.length > 0 && <><div className="spacer" /><div className="card"><h3>Needs attention</h3>{s.alerts.map((i: any) => <InsightCard key={i.id} i={i} />)}</div></>}
    </>
  );
}
