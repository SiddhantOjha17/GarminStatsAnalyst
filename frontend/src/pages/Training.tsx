import { css, fmt, useApi } from "../api";
import Chart from "../components/Chart";
import { NoData } from "../components/Common";
import Info from "../components/Info";

export default function Training() {
  const { data: t, error, loading } = useApi("/training");
  if (loading) return <p className="sub">Loading…</p>;
  if (error || !t) return <NoData error={error} />;
  const s1 = css("--s1"), s2 = css("--s2"), grid = css("--grid"), tx = css("--text-2"), good = css("--good"), s3 = css("--s3"), s4 = css("--s4");
  const weekly = {
    animation: false, grid: { left: 44, right: 16, top: 14, bottom: 28 }, tooltip: { trigger: "axis" },
    xAxis: { type: "category", data: t.weekly.map((w: any) => w.date.slice(5) + (w.date > new Date().toLocaleDateString("en-CA") ? " (so far)" : "")), axisLabel: { color: tx } },
    yAxis: { type: "value", axisLabel: { color: tx }, splitLine: { lineStyle: { color: grid } } },
    series: [{ name: "Weekly load", type: "bar", data: t.weekly.map((w: any) => ({ value: w.load, itemStyle: { color: s1, opacity: w.date > new Date().toLocaleDateString("en-CA") ? 0.4 : 1, borderRadius: [4, 4, 0, 0] } })), barMaxWidth: 28 }],
  };
  const a = t.acwr;
  const acwr = a && {
    animation: false, grid: { left: 44, right: 16, top: 14, bottom: 28 }, tooltip: { trigger: "axis", valueFormatter: (v: number) => (v == null ? "–" : v.toFixed(2)) },
    xAxis: { type: "category", data: a.dates, axisLabel: { color: tx } }, yAxis: { type: "value", scale: true, axisLabel: { color: tx }, splitLine: { lineStyle: { color: grid } } },
    series: [{ name: "Acute:chronic", type: "line", data: a.acwr, symbol: "none", lineStyle: { color: s1, width: 2 },
      markArea: { silent: true, itemStyle: { color: "rgba(10,172,35,.10)" }, data: [[{ yAxis: t.thresholds.acwr_low }, { yAxis: t.thresholds.acwr_high }]] },
      markLine: { symbol: "none", silent: true, lineStyle: { color: s2, type: "dashed" }, label: { color: tx }, data: [{ yAxis: t.thresholds.acwr_spike, label: { formatter: `${t.thresholds.acwr_spike} spike` } }] } }],
  };
  const d = t.intensity;
  return (
    <>
      <h2>Training</h2><p className="sub">Load comes from Garmin when available, otherwise estimated from heart rate (TRIMP).</p>
      <div className="grid g2">
        <div className="card"><h3>Weekly load <Info id="weekly_load" /></h3><Chart option={weekly as any} height={240} /></div>
        <div className="card"><h3>Acute : chronic load ratio <span className="note">(green band = {t.thresholds.acwr_low}–{t.thresholds.acwr_high})</span> <Info id="acwr" live={t.status ? `currently ${t.status.acwr}` : undefined} /></h3>{acwr ? <Chart option={acwr as any} height={240} /> : <p className="sub">Hidden until there is enough regular training behind it (at least {t.thresholds.min_active_days} active days in the last {t.thresholds.window_days}). A ratio built on a few sessions is mostly noise.</p>}</div>
      </div>
      <div className="spacer" />
      <div className="grid g2">
        <div className="card"><h3>Intensity split (last {d?.days ?? t.thresholds.window_days} days) <Info id="intensity_split" live={d ? `${d.easy_pct}% easy · ${d.moderate_pct}% moderate · ${d.hard_pct}% hard, from ${d.total_min} min` : undefined} /></h3>
          {d ? <><div className="bar"><div style={{ flex: d.easy_pct, background: s3 }} /><div style={{ flex: d.moderate_pct, background: s4 }} /><div style={{ flex: d.hard_pct, background: s2 }} /></div>
            <div className="legend"><span><i className="dot" style={{ background: s3 }} />Easy {d.easy_pct}%</span><span><i className="dot" style={{ background: s4 }} />Moderate {d.moderate_pct}%</span><span><i className="dot" style={{ background: s2 }} />Hard {d.hard_pct}%</span></div>
            <p className="note">Endurance guidance: roughly 75–80% easy. Inferred from average HR, which is unreliable for strength and intervals. ({d.total_min} min analysed)</p></>
            : <p className="sub">Hidden until there are at least {t.thresholds.min_active_days} active days in the last {t.thresholds.window_days}, otherwise the split says nothing useful.</p>}</div>
        <div className="card"><h3>Load status</h3>{t.status ? <table><tbody>
          <tr><td>Acute : chronic <Info id="acwr" /></td><td>{t.status.acwr}</td></tr><tr><td>Last full week vs 4-wk avg <Info id="ramp" /></td><td>{t.status.ramp_pct_last_full_week == null ? "–" : `${t.status.ramp_pct_last_full_week > 0 ? "+" : ""}${t.status.ramp_pct_last_full_week}%`}</td></tr>
          <tr><td>Monotony (&gt;{t.thresholds.monotony_high} = high) <Info id="monotony" /></td><td>{t.status.monotony ?? "–"}</td></tr><tr><td>Strain <Info id="strain" /></td><td>{t.status.strain ?? "–"}</td></tr></tbody></table> : <p className="sub">Not enough regular training yet (needs at least {t.thresholds.min_active_days} active days in the last {t.thresholds.window_days}).</p>}</div>
      </div>
      <div className="spacer" />
      <div className="card"><h3>Recent activities</h3>
        <table><thead><tr><th>Start</th><th>Type <Info id="timed_activity" /></th><th>Duration</th><th>Distance</th><th>Avg HR</th><th>Load <Info id="activity_load" /></th></tr></thead><tbody>
          {t.recent_activities.map((x: any, i: number) => <tr key={i}><td>{x.start}</td><td>{x.type ? x.type.replace(/_/g, " ") : "–"}{x.name && x.name.toLowerCase() !== x.type ? ` · ${x.name}` : ""}</td><td>{x.duration_s ? `${Math.round(x.duration_s / 60)} min` : "–"}</td>
            <td>{x.distance_m ? `${fmt(x.distance_m / 1000, 1)} km` : "–"}</td><td>{fmt(x.avg_hr, 0)}</td><td>{fmt(x.load, 0)}</td></tr>)}</tbody></table></div>
    </>
  );
}
