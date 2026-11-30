import * as echarts from "echarts";
import { useEffect, useRef, useState } from "react";

/** Thin ECharts wrapper: resizes with its container and re-renders when the OS theme flips. */
export default function Chart({ option, height = 260 }: { option: echarts.EChartsOption; height?: number }) {
  const el = useRef<HTMLDivElement>(null);
  const inst = useRef<echarts.ECharts | null>(null);
  const [scheme, setScheme] = useState(0);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const h = () => setScheme((s) => s + 1);
    mq.addEventListener("change", h);
    return () => mq.removeEventListener("change", h);
  }, []);
  useEffect(() => {
    if (!el.current) return;
    inst.current = echarts.init(el.current);
    const ro = new ResizeObserver(() => inst.current?.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); inst.current?.dispose(); };
  }, []);
  useEffect(() => { inst.current?.setOption(option, true); }, [option, scheme]);
  return <div ref={el} style={{ height, width: "100%" }} role="img" />;
}
