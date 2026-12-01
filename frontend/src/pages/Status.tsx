import { useQuery } from "@tanstack/react-query";
import { api } from "../lib/api";

const LABELS: Record<string, string> = {
  database: "Database",
  redis: "Job queue (Redis)",
  grobid: "Paper structure reader (GROBID)",
  ollama: "Local models (Ollama)",
};

export default function StatusPage() {
  const health = useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 10_000 });

  if (health.isLoading) return <p>Checking services…</p>;
  if (health.isError) return <p className="error">The readIT API is not reachable. Is the api container running?</p>;
  const h = health.data!;

  return (
    <section>
      <h1>Status</h1>
      <p className="muted">
        readIT {h.version} · {h.mode === "single" ? "single-user mode" : "profiles mode"}
        {h.offline_mode && " · offline mode (cloud providers blocked)"}
      </p>
      <ul className="checks">
        {Object.entries(h.checks).map(([name, c]) => (
          <li key={name}>
            <span className={`dot ${c.status}`} aria-hidden />
            <strong>{LABELS[name] ?? name}</strong>
            <span className="muted">{c.detail ?? (c.status === "ok" ? "Running" : "Not running")}</span>
          </li>
        ))}
      </ul>
      {h.checks.ollama?.status === "down" && (
        <p className="hint">
          Ollama is optional if you use OpenAI, Anthropic or DeepSeek. On a Mac, install Ollama natively and set{" "}
          <code>OLLAMA_BASE_URL=http://host.docker.internal:11434</code>.
        </p>
      )}
    </section>
  );
}
