import { useMemo, useState } from "react";
import { css, useApi } from "../api";
import Chart from "../components/Chart";
import { NoData } from "../components/Common";
import Info from "../components/Info";
import { METRIC_INFO } from "../infoIds";

const ALL: [string, string][] = [["hrv_overnight_avg", "HRV"], ["rhr", "Resting HR"], ["sleep_h", "Sleep (h)"], ["sleep_score", "Sleep score"],
  ["stress_avg", "Stress"], ["body_battery_high", "Body Battery"], ["spo2_avg", "SpO2"], ["skin_temp_dev", "Skin temp"], ["steps", "Steps"], ["vo2max", "VO2 max"]];

function option(m: any): any {
  const line = css("--s1"), grid = css("--grid"), tx = css("--text-2"), band = css("--band"), warn = css("--s2");
  const lo = m.lo, span = m.hi.map((h: number | null, i: number) => (h == null || lo[i] == null ? null : h - lo[i]));
  return {
    animation: false, grid: { left: 44, right: 16, top: 14, bottom: 28 },
    tooltip: { trigger: "axis", valueFormatter: (v: number) => (v == null ? "–" : v.toFixed(2)) },
    xAxis: { type: "category", data: m.dates, axisLabel: { color: tx }, axisLine: { lineStyle: { color: grid } } },
    yAxis: { type: "value", scale: true, axisLabel: { color: tx }, splitLine: { lineStyle: { color: grid } } },
    series: [
      { name: "range lo", type: "line", data: lo, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, tooltip: { show: false } },
      { name: "your usual range", type: "line", data: span, stack: "band", symbol: "none", lineStyle: { opacity: 0 }, areaStyle: { color: band }, tooltip: { show: false } },
      { name: "baseline", type: "line", data: m.base, symbol: "none", lineStyle: { color: tx, type: "dashed", width: 1 } },
      { name: m.label, type: "line", data: m.values, symbol: "circle", symbolSize: 3, lineStyle: { color: line, width: 2 }, itemStyle: { color: line }, connectNulls: false,
        markLine: m.change_points.length ? { symbol: "none", silent: true, lineStyle: { color: warn, type: "solid", width: 1.5 },
          label: { formatter: "shift", color: tx }, data: m.change_points.map((c: any) => ({ xAxis: c.date })) } : undefined },
    ],
  };
}

export default function Trends() {
  const [sel, setSel] = useState<string[]>(["hrv_overnight_avg", "rhr", "sleep_h"]);
  const [days, setDays] = useState(120);
  const { data, error, loading } = useApi(`/series?metrics=${sel.join(",")}&days=${days}`);
  const charts = useMemo(() => (data ? Object.entries<any>(data).map(([k, m]) => ({ k, m, o: option(m) })) : []), [data]);
  if (error) return <NoData error={error} />;
  const toggle = (k: string) => setSel((s) => (s.includes(k) ? s.filter((x) => x !== k) : [...s, k].slice(-6)));
  return (
    <>
      <h2>Trends <Info id="trends_legend" /></h2><p className="sub">Line = daily value · dashed = your 60-day median · shaded = your usual range (±1 robust SD) · orange line = detected level shift.</p>
      <div className="tabs">{ALL.map(([k, l]) => <span key={k} className={`tab ${sel.includes(k) ? "on" : ""}`} onClick={() => toggle(k)}>{l}</span>)}
        <span style={{ flex: 1 }} />{[30, 60, 120, 240].map((d) => <span key={d} className={`tab ${days === d ? "on" : ""}`} onClick={() => setDays(d)}>{d}d</span>)}</div>
      {loading && !data && <p className="sub">Loading…</p>}
      <div className="grid">{charts.map(({ k, m, o }) => <div className="card" key={k}><h3>{m.label} {m.unit && <span className="note">({m.unit})</span>}{METRIC_INFO[k] && <Info id={METRIC_INFO[k]} />}{m.change_points.length > 0 && <Info id="level_shift" />}</h3><Chart option={o} height={220} /></div>)}</div>
    </>
  );
}
