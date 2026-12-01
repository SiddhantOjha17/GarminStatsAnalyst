import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api";

type Entry = { title: string; meaning: string; read: string; method: string; watch: string };

// The glossary is served by the backend (single source of truth, numbers come from the same constants the analysis uses).
let cache: Record<string, Entry> | null = null;
let inflight = false;
const subs = new Set<() => void>();
function loadGlossary() {
  if (cache || inflight) return;
  inflight = true;
  api<Record<string, Entry>>("/glossary").then((g) => { cache = g; subs.forEach((f) => f()); }).catch(() => { inflight = false; });
}
function useGlossary() {
  const [, force] = useState(0);
  useEffect(() => {
    const f = () => force((x) => x + 1);
    subs.add(f);
    loadGlossary();
    return () => { subs.delete(f); };
  }, []);
  return cache;
}

let closeCurrent: (() => void) | null = null;   // only one popover open at a time
let autoOpened = false;                          // `?open=<id>` opens the first matching popover (handy for screenshots/links)

/** Small "i" button that opens a popover explaining a stat. `live` adds a "Your numbers" line. */
export default function Info({ id, live }: { id: string; live?: string }) {
  const g = useGlossary();
  const e = g?.[id];
  const [open, setOpen] = useState(false);
  const [more, setMore] = useState(false);
  const [pos, setPos] = useState({ top: -9999, left: -9999 });
  const btn = useRef<HTMLButtonElement>(null);
  const pop = useRef<HTMLDivElement>(null);
  const shut = useRef<() => void>(() => {});
  shut.current = () => setOpen(false);

  const reposition = useCallback(() => {
    const b = btn.current?.getBoundingClientRect(), p = pop.current?.getBoundingClientRect();
    if (!b || !p) return;
    const M = 8;
    const left = Math.min(Math.max(M, b.left + b.width / 2 - p.width / 2), window.innerWidth - p.width - M);
    let top = b.bottom + 8;
    if (top + p.height > window.innerHeight - M) {
      top = b.top - p.height - 8 > M ? b.top - p.height - 8 : Math.max(M, window.innerHeight - p.height - M);
    }
    setPos({ top, left });
  }, []);

  useLayoutEffect(() => { if (open) reposition(); }, [open, more, reposition]);

  useEffect(() => {
    if (!open) return;
    pop.current?.focus({ preventScroll: true });
    const onKey = (ev: KeyboardEvent) => { if (ev.key === "Escape") { setOpen(false); btn.current?.focus(); } };
    const onDown = (ev: PointerEvent) => {
      const t = ev.target as Node;
      if (!pop.current?.contains(t) && !btn.current?.contains(t)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("pointerdown", onDown);
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("pointerdown", onDown);
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
    };
  }, [open, reposition]);

  useEffect(() => {
    if (!e || autoOpened) return;
    const q = new URLSearchParams(window.location.search);
    if (q.get("open") === id) {
      autoOpened = true; setMore(q.get("more") === "1");
      btn.current?.scrollIntoView({ block: "center" });
      setOpen(true); closeCurrent = () => shut.current();
    }
  }, [e, id]);

  if (g && !e) { console.warn(`Info: unknown glossary id "${id}"`); return null; }
  if (!e) return null;

  const toggle = () => {
    if (open) { setOpen(false); return; }
    closeCurrent?.();
    closeCurrent = () => shut.current();
    setOpen(true);
  };

  return (
    <>
      <button ref={btn} type="button" className="info" aria-label={`About ${e.title}`} aria-expanded={open} aria-haspopup="dialog" onClick={toggle}>i</button>
      {open && createPortal(
        <div ref={pop} role="dialog" aria-label={e.title} tabIndex={-1} className="pop" style={{ top: pos.top, left: pos.left }}
          onBlur={(ev) => { const n = ev.relatedTarget as Node | null; if (n && !pop.current?.contains(n) && !btn.current?.contains(n)) setOpen(false); }}>
          <h4>{e.title}</h4>
          <p>{e.meaning}</p>
          <p>{e.read}</p>
          {live && <div className="live"><b>Your numbers:</b> {live}</div>}
          {(e.method || e.watch) && (
            <details open={more} onToggle={(ev) => setMore((ev.currentTarget as HTMLDetailsElement).open)}>
              <summary>More</summary>
              {e.method && <p><b>How it works here:</b> {e.method}</p>}
              {e.watch && <p><b>Watch out:</b> {e.watch}</p>}
            </details>
          )}
        </div>, document.body)}
    </>
  );
}
