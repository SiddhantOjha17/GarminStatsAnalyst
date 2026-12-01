import { useState } from "react";
import { css, post, useApi } from "../api";
import Chart from "../components/Chart";
import { InsightCard, NoData } from "../components/Common";
import Info from "../components/Info";

const KINDS = ["all", "lag_correlation", "weekday", "change_point", "trend", "load", "baseline", "hrv", "illness", "quality"];

export default function Patterns() {
  const [kind, setKind] = useState("all");
  const [tick, setTick] = useState(0);
  const { data: ins, error, loading } = useApi("/insights", [tick]);
  const { data: p } = useApi("/patterns");
  if (loading) return <p className="sub">Analysing…</p>;
  if (error || !ins) return <NoData error={error} />;
  if (ins.meta.status === "insufficient") return <div className="empty"><h3>Not enough data yet</h3><p>{ins.meta.message}</p></div>;
  const list = ins.insights.filter((i: any) => kind === "all" || i.kind === kind);
  const tx = css("--text-2"), blue = css("--s1"), red = css("--s8"), neutral = css("--neutral"), grid = css("--grid");

  let heat: any = null;
  if (p && p.grid.length) {
    const cols: string[] = []; const rows: string[] = p.drivers.map((d: string) => p.labels[d]);
    for (const o of p.outcomes) for (const lag of [0, 1, 2, 3]) cols.push(`${p.labels[o]} · ${lag === 0 ? "same" : "+" + lag + "d"}`);
    const data = p.grid.map((g: any) => [p.outcomes.indexOf(g.outcome) * 4 + g.lag, p.drivers.indexOf(g.driver), g.rho,
      g.significant]);
    heat = {
      animation: false, grid: { left: 130, right: 16, top: 8, bottom: 110 },
      tooltip: { formatter: (x: any) => `${rows[x.value[1]]} → ${cols[x.value[0]]}<br/>ρ = ${x.value[2]}${x.value[3] ? " (significant after FDR)" : " (not significant)"}` },
      xAxis: { type: "category", data: cols, axisLabel: { color: tx, rotate: 60, fontSize: 10, interval: 0 }, splitArea: { show: false } },
      yAxis: { type: "category", data: rows, axisLabel: { color: tx }, inverse: true },
      visualMap: { min: -0.6, max: 0.6, calculable: false, orient: "horizontal", left: "center", bottom: 0, inRange: { color: [red, neutral, blue] }, textStyle: { color: tx }, text: ["positive", "negative"] },
      series: [{ type: "heatmap", data, itemStyle: { borderColor: css("--surface"), borderWidth: 2, borderRadius: 3 },
        label: { show: true, formatter: (x: any) => (x.value[3] ? "●" : ""), color: "#111", fontSize: 10 } }],
    };
  }
  const wk = p?.weekday ?? [];
  return (
    <>
      <h2>Patterns &amp; insights</h2>
      <p className="sub">{ins.meta.days} days analysed · {ins.meta.tests_run ?? 0} driver→outcome tests run with false-discovery control <Info id="fdr" />. These are associations in your own data, not proof of cause.</p>
      <div className="tabs">{KINDS.map((k) => <span key={k} className={`tab ${kind === k ? "on" : ""}`} onClick={() => setKind(k)}>{k.replace("_", " ")}</span>)}</div>
      <p className="note" style={{ margin: "0 0 8px" }}>How to read these: insight types <Info id="kinds" /> · severity, confidence and n <Info id="chips" /></p>
      <div className="card">{list.length === 0 && <p className="sub">Nothing in this category.</p>}
        {list.map((i: any) => <InsightCard key={i.id} i={i} onDismiss={async (id) => { await post(`/insights/${id}/dismiss`); setTick((t) => t + 1); }} />)}</div>
      {heat && <><div className="spacer" /><div className="card"><h3>What relates to what (lagged correlations) <Info id="heatmap" /></h3>
        <p className="note">Rows: things you do / experience. Columns: outcomes, same day or N days later. Blue = higher driver goes with higher outcome; red = opposite. ● = survives multiple-comparison correction. Trend and weekday effects removed.</p>
        <Chart option={heat} height={Math.max(260, p.drivers.length * 38 + 150)} /></div></>}
      {wk.length > 0 && <><div className="spacer" /><div className="grid g2">{wk.map((w: any) => {
        const o = { animation: false, grid: { left: 44, right: 10, top: 8, bottom: 24 }, tooltip: { trigger: "axis" },
          xAxis: { type: "category", data: w.days.map((d: any) => d.day), axisLabel: { color: tx } }, yAxis: { type: "value", axisLabel: { color: tx }, splitLine: { lineStyle: { color: grid } } },
          series: [{ type: "bar", barMaxWidth: 26, data: w.days.map((d: any) => ({ value: d.dev, itemStyle: { color: d.lo > 0 || d.hi < 0 ? blue : neutral, borderRadius: d.dev >= 0 ? [4, 4, 0, 0] : [0, 0, 4, 4] } })) }] };
        return <div className="card" key={w.metric}><h3>{p.labels[w.metric] ?? w.metric} by weekday <span className="note">(deviation from your trend; blue = reliable)</span><Info id="weekday_chart" /></h3><Chart option={o as any} height={180} /></div>;
      })}</div></>}
    </>
  );
}
