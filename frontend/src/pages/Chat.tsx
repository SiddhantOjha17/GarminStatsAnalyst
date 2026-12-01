import { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import { api, useApi } from "../api";
import Info from "../components/Info";

type Msg = { role: "user" | "assistant"; content: string; tools?: string[]; error?: string; cost?: number; spent?: number; budget?: number };
const SUGGEST = ["How did I recover this week and what should I do today?", "What actually affects my HRV?", "Am I training too hard?",
  "Compare the last 4 weeks with the 4 weeks before.", "What should my week look like given my goals?"];

export default function Chat() {
  const [tick, setTick] = useState(0);
  const { data: sessions } = useApi<any[]>("/chat/sessions", [tick]);
  const { data: st } = useApi("/status");
  const [sid, setSid] = useState<number | null>(null);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [msgs]);

  const open = async (id: number | null) => {
    setSid(id);
    setMsgs(id ? (await api<any[]>(`/chat/sessions/${id}`)).map((m) => ({ role: m.role, content: m.content, cost: m.cost_usd ?? undefined })) : []);
  };

  const send = async (text: string) => {
    if (!text.trim() || busy) return;
    setInput(""); setBusy(true);
    setMsgs((m) => [...m, { role: "user", content: text }, { role: "assistant", content: "", tools: [] }]);
    const patch = (fn: (m: Msg) => Msg) => setMsgs((all) => all.map((m, i) => (i === all.length - 1 ? fn(m) : m)));
    try {
      const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, session_id: sid }) });
      if (!r.ok || !r.body) throw new Error((await r.json().catch(() => ({}))).detail ?? r.statusText);
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, idx); buf = buf.slice(idx + 2);
          const ev = /event: (.*)/.exec(block)?.[1]; const d = JSON.parse(/data: (.*)/s.exec(block)?.[1] ?? "{}");
          if (ev === "session") setSid(d.session_id);
          else if (ev === "text") patch((m) => ({ ...m, content: m.content + d.delta }));
          else if (ev === "tool") patch((m) => ({ ...m, tools: [...(m.tools ?? []), d.name] }));
          else if (ev === "error") patch((m) => ({ ...m, error: d.message }));
          else if (ev === "done") patch((m) => ({ ...m, cost: d.usage?.cost_usd, spent: d.usage?.spent_today, budget: d.usage?.budget }));
        }
      }
    } catch (e: any) { patch((m) => ({ ...m, error: e.message })); }
    setBusy(false); setTick((t) => t + 1);
  };

  return (
    <>
      <h2>Coach chat <Info id="chat_how" /></h2>
      <p className="sub">Answers are grounded in your computed data (the model calls analysis tools; it doesn’t do the maths). Not medical advice.</p>
      {st && !st.chat_configured && <div className="banner err">Add <code>ANTHROPIC_API_KEY</code> to <code>.env</code> and restart the backend to enable chat.</div>}
      <div className="chat">
        <div className="card side"><button className="primary" onClick={() => open(null)}>+ New chat</button><div className="spacer" />
          {(sessions ?? []).map((s) => <button key={s.id} onClick={() => open(s.id)} style={s.id === sid ? { borderColor: "var(--s1)" } : undefined}>{s.title}</button>)}</div>
        <div className="card pane">
          <div className="msgs">
            {msgs.length === 0 && <div><p className="sub">Try:</p><div className="tabs">{SUGGEST.map((s) => <span key={s} className="tab" onClick={() => send(s)}>{s}</span>)}</div></div>}
            {msgs.map((m, i) => <div key={i} className={`msg ${m.role}`}>
              {m.tools && m.tools.length > 0 && <div className="tool">looked at: {[...new Set(m.tools)].join(", ")}<Info id="chat_tools" /></div>}
              {m.role === "assistant" ? <Markdown>{m.content || (busy && i === msgs.length - 1 && !m.error ? "…" : "")}</Markdown> : m.content}
              {m.error && <div className="err">{m.error}</div>}
              {m.role === "assistant" && m.cost != null && <div className="note">≈ ${m.cost.toFixed(3)} for this answer{m.spent != null && m.budget != null ? ` · AI spend today $${m.spent.toFixed(2)} of $${m.budget.toFixed(2)}` : ""}</div>}</div>)}
            <div ref={end} />
          </div>
          <div className="row"><textarea rows={2} value={input} placeholder="Ask about your recovery, training, sleep…" onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(input); } }} style={{ flex: 1 }} />
            <button className="primary" disabled={busy} onClick={() => send(input)}>Send</button></div>
        </div>
      </div>
    </>
  );
}
