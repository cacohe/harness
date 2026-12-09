import { useCallback, useEffect, useRef, useState } from "react";
import { ApiClient, ApiError } from "../api/client";

type Preferences = {
  model: string;
  api_base: string;
  source: string;
  credential: string;
  needs_key: boolean;
  revision?: string;
};

export function ModelSettings({ client, onSaved, openRequest = 0 }: {
  client: ApiClient;
  onSaved?: () => void;
  openRequest?: number;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const handledOpenRequest = useRef(0);
  const [saved, setSaved] = useState<Preferences | null>(null);
  const [model, setModel] = useState("");
  const [base, setBase] = useState("");
  const [key, setKey] = useState("");
  const [remove, setRemove] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [loadError, setLoadError] = useState(false);
  const [unsupported, setUnsupported] = useState(false);

  const open = useCallback(() => {
    setModel(saved?.model ?? "");
    setBase(saved?.api_base ?? "");
    setKey("");
    setRemove(false);
    setMessage(loadError ? "Could not load preferences. Enter settings to replace them." : "");
    dialog.current?.showModal();
  }, [saved, loadError]);

  useEffect(() => {
    let active = true;
    client.request<Preferences>("GET", "/v1/model-settings").then(
      (value) => { if (active) setSaved(value); },
      (error) => {
        if (!active) return;
        if (error instanceof ApiError && error.status === 404) setUnsupported(true);
        else setLoadError(true);
      },
    );
    return () => { active = false; };
  }, [client]);

  useEffect(() => {
    if (!openRequest || openRequest === handledOpenRequest.current || (!saved && !loadError)) return;
    handledOpenRequest.current = openRequest;
    open();
  }, [openRequest, saved, loadError, open]);

  function changeModel(value: string) {
    if (value.split("/", 1)[0] !== model.split("/", 1)[0]) {
      setKey("");
      setRemove(false);
    }
    setModel(value);
    setMessage("");
  }

  function changeBase(value: string) {
    setBase(value);
    setKey("");
    setRemove(false);
    setMessage("");
  }

  async function apply(test: boolean) {
    setBusy(true);
    setMessage("");
    try {
      await client.request(test ? "POST" : "PUT", test ? "/v1/model-settings/test" : "/v1/model-settings", {
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model, api_base: base, api_key: key, remove_key: remove, revision: saved?.revision }),
      });
      if (test) {
        setMessage("Connection successful. The model replied.");
      } else {
        onSaved?.();
        setKey("");
        setRemove(false);
        const updated = await client.request<Preferences>("GET", "/v1/model-settings");
        setSaved(updated);
        setLoadError(false);
        setMessage("Settings saved for the next run.");
      }
    } catch (error) {
      setMessage(error instanceof ApiError ? error.message : "Could not contact Harness.");
    } finally {
      setBusy(false);
    }
  }

  if (unsupported) return null;
  return <>
    <button type="button" disabled={!saved && !loadError} onClick={open}>
      {saved?.needs_key ? "Configure model API key" : "Model settings"}
    </button>
    <dialog ref={dialog} className="model-settings" aria-labelledby="model-settings-title"
      onClose={() => setKey("")} onCancel={event => { if (busy) event.preventDefault(); }}>
      <form onSubmit={event => { event.preventDefault(); void apply(false); }}>
        <h2 id="model-settings-title">Model settings</h2>
        {saved && <p>Current configuration: {saved.source} · {saved.credential}</p>}
        <fieldset disabled={busy}>
          <label>Model<input required value={model} placeholder="openai/gpt-4o-mini" onChange={e => changeModel(e.target.value)} /></label>
          <label>API base URL (optional)<input type="url" value={base} placeholder="https://…/v1" onChange={e => changeBase(e.target.value)} /></label>
          <label>API key<input type="password" autoComplete="new-password" value={key} disabled={remove}
            placeholder="Leave blank to keep the key for this endpoint" onChange={e => { setKey(e.target.value); setMessage(""); }} /></label>
          <label><input type="checkbox" checked={remove} onChange={e => { setRemove(e.target.checked); setKey(""); setMessage(""); }} /> Remove stored key for this endpoint</label>
        </fieldset>
        <div role="status">{message}</div>
        <footer>
          <button type="button" disabled={busy} onClick={() => dialog.current?.close()}>Close</button>
          <button type="button" disabled={busy || !model.trim()} onClick={() => void apply(true)}>Test connection</button>
          <button type="submit" disabled={busy}>Save settings</button>
        </footer>
      </form>
    </dialog>
  </>;
}
