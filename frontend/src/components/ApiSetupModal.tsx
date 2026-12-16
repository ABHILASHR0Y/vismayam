import React, { useEffect, useState } from 'react';
import {
  CheckCircle2,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  Trash2,
  X,
} from 'lucide-react';
import {
  deleteSetupKey,
  fetchSetupStatus,
  saveSetupKeys,
  testProviderKey,
} from '../api/client';
import type { ProviderSetupItem, SetupStatusValue } from '../types';

interface ApiSetupModalProps {
  open: boolean;
  onClose: () => void;
  onConfigUpdated: () => void;
}

function statusBadgeClass(status: SetupStatusValue): string {
  if (status === 'Connected') return 'setup-status-ok';
  if (status === 'Missing key' || status === 'Not tested') return 'setup-status-neutral';
  if (status === 'Rate limited' || status === 'Temporarily unavailable') {
    return 'setup-status-warn';
  }
  return 'setup-status-err';
}

export const ApiSetupModal: React.FC<ApiSetupModalProps> = ({
  open,
  onClose,
  onConfigUpdated,
}) => {
  const [items, setItems] = useState<ProviderSetupItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [draftKeys, setDraftKeys] = useState<Record<string, string>>({});
  const [revealed, setRevealed] = useState<Record<string, boolean>>({});
  const [testingId, setTestingId] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [groqModels, setGroqModels] = useState<string[]>([]);
  const [selectedGroqModel, setSelectedGroqModel] = useState<string>('');
  const [mapTilerStyleInput, setMapTilerStyleInput] = useState<string>('');

  async function loadStatus() {
    setLoading(true);
    setError(null);
    try {
      const list = await fetchSetupStatus();
      setItems(list);
      const groq = list.find((i) => i.id === 'groq');
      if (groq?.extra_config?.groq_model_id) {
        setSelectedGroqModel(groq.extra_config.groq_model_id);
      }
      if (groq?.extra_config?.available_models?.length) {
        setGroqModels(groq.extra_config.available_models);
      }
      const maptiler = list.find((i) => i.id === 'maptiler');
      if (maptiler?.extra_config?.maptiler_style_url) {
        setMapTilerStyleInput(maptiler.extra_config.maptiler_style_url);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load API setup status.');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (open) {
      void loadStatus();
    }
  }, [open]);

  if (!open) return null;

  async function handleSave(item: ProviderSetupItem) {
    if (!item.key_name) return;
    setSavingId(item.id);
    setError(null);
    try {
      const payload: Record<string, string> = {};
      const typed = (draftKeys[item.id] ?? '').trim();
      if (typed) {
        payload[item.key_name] = typed;
      }
      if (item.id === 'groq' && selectedGroqModel.trim()) {
        payload.groq_model_id = selectedGroqModel.trim();
      }
      if (item.id === 'maptiler' && mapTilerStyleInput.trim()) {
        payload.maptiler_style_url = mapTilerStyleInput.trim();
      }
      if (Object.keys(payload).length === 0) {
        setError(`Enter a ${item.name} key before saving.`);
        return;
      }
      const updated = await saveSetupKeys(payload);
      setItems(updated);
      setDraftKeys((prev) => ({ ...prev, [item.id]: '' }));
      onConfigUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save API configuration.');
    } finally {
      setSavingId(null);
    }
  }

  async function handleTest(item: ProviderSetupItem) {
    setTestingId(item.id);
    setError(null);
    try {
      const typed = (draftKeys[item.id] ?? '').trim();
      const res = await testProviderKey(item.id, typed || undefined);
      setItems((prev) =>
        prev.map((it) =>
          it.id === item.id
            ? { ...it, status: res.status, status_message: res.message }
            : it
        )
      );
      if (item.id === 'groq' && res.models.length > 0) {
        setGroqModels(res.models);
        if (!selectedGroqModel) {
          setSelectedGroqModel(res.models[0]);
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Connection test failed.');
    } finally {
      setTestingId(null);
    }
  }

  async function handleRemove(item: ProviderSetupItem) {
    if (!item.key_name) return;
    setSavingId(item.id);
    setError(null);
    try {
      const updated = await deleteSetupKey(item.key_name);
      if (item.id === 'groq') {
        await deleteSetupKey('groq_model_id').catch(() => {});
        setGroqModels([]);
        setSelectedGroqModel('');
      }
      setItems(updated);
      setDraftKeys((prev) => ({ ...prev, [item.id]: '' }));
      onConfigUpdated();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove key.');
    } finally {
      setSavingId(null);
    }
  }

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="API Setup">
      <div className="modal-card">
        <div className="modal-header dotted-surface">
          <div>
            <div className="hero-badge">Backend Secret Store</div>
            <h2 className="modal-title">API Setup &amp; Provider Health</h2>
            <p className="modal-sub">
              Keys stay on the FastAPI backend (<code>.saferoute_secrets.json</code>, git-ignored) and are never exposed in full. Missing optional keys never block SafeRoute.
            </p>
          </div>
          <button type="button" className="icon-close-btn" onClick={onClose} aria-label="Close API setup">
            <X size={18} />
          </button>
        </div>

        <div className="modal-body">
          {error && <div className="notice-banner notice-error">{error}</div>}
          {loading && items.length === 0 && (
            <div className="empty-state">Checking provider configuration…</div>
          )}

          {items.map((item) => {
            const isGroq = item.id === 'groq';
            const isMapTiler = item.id === 'maptiler';
            const draft = draftKeys[item.id] ?? '';
            const isRevealed = Boolean(revealed[item.id]);

            return (
              <div key={item.id} className="setup-card">
                <div className="setup-card-top">
                  <div>
                    <div className="setup-title-row">
                      <strong>{item.name}</strong>
                      <a
                        href={item.docs_url}
                        target="_blank"
                        rel="noreferrer"
                        className="docs-link"
                        title="Open provider documentation"
                      >
                        Docs <ExternalLink size={11} />
                      </a>
                    </div>
                    <p className="setup-purpose">{item.purpose}</p>
                  </div>
                  <span className={`setup-status-pill ${statusBadgeClass(item.status)}`}>
                    {item.status}
                  </span>
                </div>

                <div className="setup-msg">{item.status_message}</div>

                {isGroq && (
                  <div className="notice-banner notice-warning">
                    <ShieldAlert size={14} />
                    <span>
                      Optional: Groq only summarizes already-computed route facts and never calculates or changes Night Scores.
                    </span>
                  </div>
                )}

                {item.key_name && (
                  <div className="setup-controls">
                    <div className="setup-key-row">
                      <KeyRound size={14} color="#675f52" />
                      <input
                        type={isRevealed ? 'text' : 'password'}
                        className="setup-input"
                        placeholder={
                          item.masked_key
                            ? `Saved: ${item.masked_key} (enter new key to replace)`
                            : isGroq
                            ? 'Groq API Key (gsk_...)'
                            : `Enter ${item.name} API key…`
                        }
                        value={draft}
                        onChange={(e) =>
                          setDraftKeys((prev) => ({ ...prev, [item.id]: e.target.value }))
                        }
                        aria-label={isGroq ? 'Groq API Key' : `${item.name} API Key`}
                      />
                      <button
                        type="button"
                        className="chip-btn"
                        onClick={() =>
                          setRevealed((prev) => ({ ...prev, [item.id]: !prev[item.id] }))
                        }
                        aria-label={isRevealed ? 'Hide key' : 'Show key'}
                      >
                        {isRevealed ? <EyeOff size={13} /> : <Eye size={13} />}
                      </button>
                    </div>

                    {isMapTiler && (
                      <input
                        type="text"
                        className="setup-input setup-input-full"
                        placeholder="Optional style URL (default: MapTiler streets-v2 or OpenFreeMap)"
                        value={mapTilerStyleInput}
                        onChange={(e) => setMapTilerStyleInput(e.target.value)}
                        aria-label="MapTiler style URL"
                      />
                    )}

                    {isGroq && (
                      <div className="setup-model-row">
                        <label className="pref-label">Groq model ID (populated on Test key):</label>
                        {groqModels.length > 0 ? (
                          <select
                            className="setup-input"
                            value={selectedGroqModel}
                            onChange={(e) => setSelectedGroqModel(e.target.value)}
                            aria-label="Groq model selector"
                          >
                            {groqModels.map((m) => (
                              <option key={m} value={m}>
                                {m}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            type="text"
                            className="setup-input"
                            placeholder="Optional model ID (auto-selected on first call if blank)"
                            value={selectedGroqModel}
                            onChange={(e) => setSelectedGroqModel(e.target.value)}
                            aria-label="Groq model ID"
                          />
                        )}
                      </div>
                    )}

                    <div className="setup-btn-row">
                      <button
                        type="button"
                        className="chip-btn"
                        onClick={() => void handleTest(item)}
                        disabled={testingId === item.id}
                      >
                        <RefreshCw size={12} />
                        {testingId === item.id
                          ? 'Testing…'
                          : isGroq
                          ? 'Test key'
                          : 'Test connection'}
                      </button>
                      <button
                        type="button"
                        className="chip-btn chip-btn-active"
                        onClick={() => void handleSave(item)}
                        disabled={savingId === item.id}
                      >
                        <CheckCircle2 size={12} />
                        {item.configured ? 'Replace key' : 'Save key'}
                      </button>
                      {item.configured && (
                        <button
                          type="button"
                          className="chip-btn"
                          onClick={() => void handleRemove(item)}
                          disabled={savingId === item.id}
                        >
                          <Trash2 size={12} /> Remove key
                        </button>
                      )}
                    </div>
                  </div>
                )}

                {!item.key_name && (
                  <div className="setup-btn-row">
                    <button
                      type="button"
                      className="chip-btn"
                      onClick={() => void handleTest(item)}
                      disabled={testingId === item.id}
                    >
                      <RefreshCw size={12} />
                      {testingId === item.id ? 'Testing…' : 'Test connection'}
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <div className="modal-footer">
          <button type="button" className="primary-cta" onClick={onClose}>
            Continue with available services
          </button>
        </div>
      </div>
    </div>
  );
};
