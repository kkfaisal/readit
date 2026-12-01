import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Provider, type TaskModel, type TaskName, type TestResult, type TryResult } from "../lib/api";

const TASK_INFO: Record<TaskName, { label: string; help: string }> = {
  popover: { label: "Quick popovers", help: "Short definitions when you click a term. A small, fast model works well." },
  explain: { label: "Explanations / go deeper", help: "Explain this, go deeper, simpler or more technical." },
  chat: { label: "Ask the paper", help: "Answers to your questions, with citations." },
  paper_card: { label: "Paper Card", help: "The one-page summary, made in the background at import." },
  vision: { label: "Questions about figures", help: "When you select an area of a page. Needs a model that can see images (not DeepSeek)." },
  embed: { label: "Embeddings", help: "Search inside papers. Ollama or OpenAI only." },
};

export default function SettingsPage() {
  return (
    <section>
      <h1>Settings</h1>
      <p className="muted">
        Choose which AI reads your papers. Local models (Ollama) keep everything on this computer. Cloud providers send
        the text needed for each request to that provider.
      </p>
      <Providers />
      <Tasks />
      <UsagePanel />
    </section>
  );
}

// ------------------------------------------------------------------ providers

function Providers() {
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.providers });
  if (providers.isLoading) return <p>Loading providers…</p>;
  if (providers.isError) return <p className="error">{(providers.error as Error).message}</p>;
  return (
    <>
      <h2>AI providers</h2>
      <div className="cards">
        {providers.data!.map((p) => (
          <ProviderCard key={p.name} provider={p} />
        ))}
      </div>
    </>
  );
}

function ProviderCard({ provider: p }: { provider: Provider }) {
  const qc = useQueryClient();
  const [key, setKey] = useState("");
  const [baseUrl, setBaseUrl] = useState(p.base_url);
  const [test, setTest] = useState<TestResult | null>(null);

  const save = useMutation({
    mutationFn: (body: Parameters<typeof api.updateProvider>[1]) => api.updateProvider(p.name, body),
    onSuccess: () => {
      setKey("");
      setTest(null);
      qc.invalidateQueries({ queryKey: ["providers"] });
    },
  });
  const runTest = useMutation({ mutationFn: () => api.testProvider(p.name), onSuccess: setTest });

  return (
    <article className="card">
      <header className="card-head">
        <h3>{p.label}</h3>
        <span className={`badge ${p.is_local ? "local" : "cloud"}`}>{p.is_local ? "Local" : "Cloud"}</span>
        <label className="switch">
          <input
            type="checkbox"
            checked={p.enabled}
            disabled={p.needs_key && !p.has_key}
            onChange={(e) => save.mutate({ enabled: e.target.checked })}
          />
          Enabled
        </label>
      </header>

      {p.needs_key ? (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (key.trim()) save.mutate({ api_key: key.trim() });
          }}
        >
          <label className="grow">
            API key{" "}
            {p.has_key && (
              <span className="muted">
                (saved: {p.key_masked}
                {p.key_source === "env" && ", from .env"})
              </span>
            )}
            <input
              type="password"
              autoComplete="off"
              placeholder={p.has_key ? "Enter a new key to replace it" : "Paste your API key"}
              value={key}
              onChange={(e) => setKey(e.target.value)}
            />
          </label>
          <button type="submit" disabled={!key.trim() || save.isPending}>
            Save
          </button>
          {p.has_key && p.key_source === "settings" && (
            <button type="button" className="secondary" onClick={() => save.mutate({ clear_key: true })}>
              Remove
            </button>
          )}
        </form>
      ) : (
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate({ base_url: baseUrl });
          }}
        >
          <label className="grow">
            Server address
            <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <button type="submit" disabled={baseUrl === p.base_url || save.isPending}>
            Save
          </button>
        </form>
      )}

      <div className="row">
        <button
          type="button"
          className="secondary"
          onClick={() => runTest.mutate()}
          disabled={runTest.isPending || (p.needs_key && !p.has_key)}
        >
          {runTest.isPending ? "Testing…" : "Test connection"}
        </button>
        {p.docs_url && (
          <a href={p.docs_url} target="_blank" rel="noreferrer noopener" className="muted">
            {p.needs_key ? "Get an API key" : "Browse models"} ↗
          </a>
        )}
      </div>
      {test && <p className={test.ok ? "ok" : "error"}>{test.message}</p>}
      {save.isError && <p className="error">{(save.error as Error).message}</p>}
      {!p.is_local && p.enabled && (
        <p className="hint">Paper text and your questions are sent to {p.label} when a task uses it.</p>
      )}
    </article>
  );
}

// ------------------------------------------------------------------ tasks

function Tasks() {
  const tasks = useQuery({ queryKey: ["tasks"], queryFn: api.tasks });
  const providers = useQuery({ queryKey: ["providers"], queryFn: api.providers });
  if (!tasks.data || !providers.data) return null;
  return (
    <>
      <h2>Model for each task</h2>
      <p className="muted">
        Model names look like <code>qwen2.5:7b</code> (Ollama) or the provider's model ID. Pick from the list or type
        any ID.
      </p>
      <div className="tasks">
        {tasks.data.map((t) => (
          <TaskRow key={t.task} task={t} providers={providers.data} />
        ))}
      </div>
    </>
  );
}

function TaskRow({ task, providers }: { task: TaskModel; providers: Provider[] }) {
  const qc = useQueryClient();
  const [provider, setProvider] = useState(task.provider);
  const [model, setModel] = useState(task.model);
  const [fallback, setFallback] = useState(task.fallback_to_local);
  const [tryResult, setTryResult] = useState<TryResult | null>(null);

  useEffect(() => {
    setProvider(task.provider);
    setModel(task.model);
    setFallback(task.fallback_to_local);
  }, [task]);

  const choices = providers.filter((p) => task.task !== "embed" || p.supports_embeddings);
  const selected = providers.find((p) => p.name === provider);
  const models = useQuery({
    queryKey: ["models", provider],
    queryFn: () => api.models(provider),
    enabled: !!selected?.enabled,
    retry: false,
    staleTime: 60_000,
  });

  const onDone = (data: TaskModel[]) => qc.setQueryData(["tasks"], data);
  const save = useMutation({
    mutationFn: () => api.updateTasks([{ task: task.task, provider, model, fallback_to_local: fallback }]),
    onSuccess: onDone,
  });
  const reset = useMutation({ mutationFn: () => api.resetTask(task.task), onSuccess: onDone });
  const tryIt = useMutation({
    mutationFn: () => api.tryTask(task.task),
    onSuccess: (r) => {
      setTryResult(r);
      qc.invalidateQueries({ queryKey: ["usage"] });
    },
  });

  const dirty = provider !== task.provider || model !== task.model || fallback !== task.fallback_to_local;
  const listId = `models-${task.task}`;

  return (
    <div className="task">
      <div className="task-info">
        <strong>{TASK_INFO[task.task].label}</strong>
        <span className="muted">{TASK_INFO[task.task].help}</span>
      </div>
      <div className="row">
        <select aria-label="Provider" value={provider} onChange={(e) => setProvider(e.target.value)}>
          {choices.map((p) => (
            <option key={p.name} value={p.name}>
              {p.label}
              {!p.enabled ? " (not enabled)" : ""}
            </option>
          ))}
          {!choices.some((p) => p.name === provider) && <option value={provider}>{provider}</option>}
        </select>
        <input aria-label="Model" className="grow" list={listId} value={model} onChange={(e) => setModel(e.target.value)} />
        <datalist id={listId}>
          {(models.data ?? []).map((m) => (
            <option key={m} value={m} />
          ))}
        </datalist>
        {selected && !selected.is_local && (
          <label className="switch" title="If the cloud call fails, use the local model instead">
            <input type="checkbox" checked={fallback} onChange={(e) => setFallback(e.target.checked)} />
            Local fallback
          </label>
        )}
        <button type="button" disabled={!dirty || !model.trim() || save.isPending} onClick={() => save.mutate()}>
          Save
        </button>
        <button type="button" className="secondary" disabled={dirty || tryIt.isPending} onClick={() => tryIt.mutate()}>
          {tryIt.isPending ? "Trying…" : "Try it"}
        </button>
        {!task.is_default && (
          <button type="button" className="link" onClick={() => reset.mutate()}>
            Reset
          </button>
        )}
      </div>
      {save.isError && <p className="error">{(save.error as Error).message}</p>}
      {tryResult && (
        <p className={tryResult.ok ? "ok" : "error"}>
          {tryResult.ok
            ? `${tryResult.provider}/${tryResult.model}${tryResult.used_fallback ? " (local fallback)" : ""}: ${tryResult.reply}`
            : tryResult.message}
        </p>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ usage

function UsagePanel() {
  const qc = useQueryClient();
  const usage = useQuery({ queryKey: ["usage"], queryFn: api.usage });
  const [limit, setLimit] = useState("");
  useEffect(() => {
    if (usage.data) setLimit(usage.data.monthly_limit_usd?.toString() ?? "");
  }, [usage.data]);
  const save = useMutation({
    mutationFn: () => api.setBudget(limit.trim() === "" ? null : Number(limit)),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["usage"] }),
  });
  if (!usage.data) return null;
  const u = usage.data;

  return (
    <>
      <h2>Usage this month</h2>
      <p>
        Cloud spending: <strong>${u.total_cost_usd.toFixed(2)}</strong>
        {u.monthly_limit_usd != null && <> of ${u.monthly_limit_usd.toFixed(2)} limit</>}. Local models are free.
      </p>
      {u.rows.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Provider</th>
              <th>Model</th>
              <th className="num">Calls</th>
              <th className="num">Tokens in / out</th>
              <th className="num">Cost</th>
            </tr>
          </thead>
          <tbody>
            {u.rows.map((r) => (
              <tr key={`${r.provider}/${r.model}`}>
                <td>{r.provider}</td>
                <td>{r.model}</td>
                <td className="num">{r.calls}</td>
                <td className="num">
                  {r.input_tokens.toLocaleString()} / {r.output_tokens.toLocaleString()}
                </td>
                <td className="num">{r.cost_usd ? `$${r.cost_usd.toFixed(4)}` : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form
        className="row"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate();
        }}
      >
        <label>
          Monthly cloud limit (USD, empty = no limit)
          <input type="number" min="0" step="0.5" value={limit} onChange={(e) => setLimit(e.target.value)} />
        </label>
        <button type="submit" disabled={save.isPending}>
          Save limit
        </button>
      </form>
    </>
  );
}
