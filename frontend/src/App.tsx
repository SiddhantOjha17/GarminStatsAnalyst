import { useCallback, useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { useApi } from "./api";
import SyncButton from "./components/SyncButton";
import Chat from "./pages/Chat";
import Journal from "./pages/Journal";
import Patterns from "./pages/Patterns";
import Profile from "./pages/Profile";
import Settings from "./pages/Settings";
import Today from "./pages/Today";
import Training from "./pages/Training";
import Trends from "./pages/Trends";

const links: [string, string][] = [["/", "Today"], ["/trends", "Trends"], ["/training", "Training"], ["/patterns", "Patterns"],
  ["/chat", "Coach chat"], ["/journal", "Journal"], ["/profile", "Profile & goals"], ["/settings", "Data & sync"]];

export default function App() {
  const [rk, setRk] = useState(0);                   // bumped after a sync so data pages reload
  const { data: st } = useApi("/status", [rk]);
  const refreshed = useCallback(() => setRk((k) => k + 1), []);
  useEffect(() => {                                     // an import elsewhere in the app announces it finished
    window.addEventListener("data-changed", refreshed);
    return () => window.removeEventListener("data-changed", refreshed);
  }, [refreshed]);
  return (
    <div className="app">
      <nav className="nav">
        <h1>Garmin insights</h1>
        <SyncButton onDone={refreshed} />
        {links.map(([to, l]) => <NavLink key={to} to={to} end={to === "/"} className={({ isActive }) => (isActive ? "active" : "")}>{l}</NavLink>)}
        <div className="foot">{st ? (st.days ? `${st.days} days · to ${st.last}${st.demo ? " · DEMO DATA" : ""}` : "No data yet") : ""}</div>
      </nav>
      <main className="main">
        {st?.demo && <div className="banner"><b>Demo data.</b> Everything here is synthetic. Import your Garmin export under “Data &amp; sync” (use a fresh database).</div>}
        <Routes>
          <Route path="/" element={<Today key={rk} />} />
          <Route path="/trends" element={<Trends key={rk} />} />
          <Route path="/training" element={<Training key={rk} />} />
          <Route path="/patterns" element={<Patterns key={rk} />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/journal" element={<Journal key={rk} />} />
          <Route path="/profile" element={<Profile key={rk} />} />
          <Route path="/settings" element={<Settings key={rk} />} />
        </Routes>
      </main>
    </div>
  );
}
