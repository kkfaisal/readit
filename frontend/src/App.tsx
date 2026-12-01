import { NavLink, Route, Routes, useLocation } from "react-router-dom";
import DiscoverPage from "./pages/Discover";
import LibraryPage from "./pages/Library";
import { lazy, Suspense } from "react";

const ReaderPage = lazy(() => import("./pages/Reader")); // PDF.js is large: load it only when reading
import SettingsPage from "./pages/Settings";
import StatusPage from "./pages/Status";

export default function App() {
  const reading = useLocation().pathname.startsWith("/paper/");
  return (
    <div className="app">
      <header className="topbar">
        <NavLink to="/" className="brand">
          read<span>IT</span>
        </NavLink>
        <nav aria-label="Main">
          <NavLink to="/" end>Library</NavLink>
          <NavLink to="/discover">Discover</NavLink>
          <NavLink to="/settings">Settings</NavLink>
          <NavLink to="/status">Status</NavLink>
        </nav>
      </header>
      <main className={reading ? "content full" : "content"}>
        <Routes>
          <Route path="/" element={<LibraryPage />} />
          <Route path="/paper/:id" element={<Suspense fallback={<p className="muted">Opening the reader…</p>}><ReaderPage /></Suspense>} />
          <Route path="/discover" element={<DiscoverPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/status" element={<StatusPage />} />
          <Route path="*" element={<p>Page not found.</p>} />
        </Routes>
      </main>
    </div>
  );
}
