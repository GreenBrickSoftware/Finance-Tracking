import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  Eye,
  EyeOff,
  Lock,
  Save,
  Sparkles,
  Users,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { AiAssistantSettingsResponse } from "../types/api";
import { formatDateTime } from "../utils/format";

interface AiAssistantSettingsSectionProps {
  onStatusChanged?: () => void;
}

interface ProviderPreset {
  label: string;
  provider_name: string;
  base_url: string;
  modelPlaceholder: string;
}

const PROVIDER_PRESETS: ProviderPreset[] = [
  {
    label: "OpenClaw",
    provider_name: "OpenClaw",
    base_url: "http://openclaw:18789/v1",
    modelPlaceholder: "openclaw/default",
  },
  {
    label: "OpenAI",
    provider_name: "OpenAI",
    base_url: "https://api.openai.com/v1",
    modelPlaceholder: "gpt-4o-mini",
  },
  {
    label: "Claude",
    provider_name: "Anthropic Claude",
    base_url: "https://api.anthropic.com/v1",
    modelPlaceholder: "claude-sonnet-4-20250514",
  },
  {
    label: "Gemini",
    provider_name: "Google Gemini",
    base_url: "https://generativelanguage.googleapis.com/v1beta/openai",
    modelPlaceholder: "gemini-2.5-flash",
  },
  {
    label: "Ollama (Local)",
    provider_name: "Ollama",
    base_url: "http://ollama:11434/v1",
    modelPlaceholder: "llama3.2",
  },
  {
    label: "OpenRouter",
    provider_name: "OpenRouter",
    base_url: "https://openrouter.ai/api/v1",
    modelPlaceholder: "openai/gpt-4o-mini",
  },
];

const HAS_CONTROL_CHARS = /[\r\n\0]/;
const MAX_SYSTEM_INSTRUCTIONS_LENGTH = 2000;

function canonicalizeBaseUrl(value: string): string {
  const cleaned = value.trim();
  if (!cleaned) return "";
  try {
    const parsed = new URL(cleaned);
    const scheme = parsed.protocol.toLowerCase();
    const host = parsed.host.toLowerCase();
    const path = parsed.pathname.replace(/\/+$/, "");
    return `${scheme}//${host}${path}`;
  } catch {
    return cleaned.replace(/\/+$/, "").toLowerCase();
  }
}

function validateBaseUrl(value: string): string | null {
  if (!value.trim()) return null;
  if (HAS_CONTROL_CHARS.test(value)) {
    return "Base URL cannot contain line breaks or control characters.";
  }
  const cleaned = value.trim();
  if (/\s/.test(cleaned)) {
    return "Base URL cannot contain spaces.";
  }
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    return "Base URL must be a valid http:// or https:// URL.";
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "Base URL must start with http:// or https://.";
  }
  if (!parsed.hostname) {
    return "Base URL must include a valid hostname.";
  }
  if (parsed.username || parsed.password) {
    return "Base URL must not embed credentials; enter the API key separately.";
  }
  if (parsed.search || parsed.hash) {
    return "Base URL must not include query parameters or URL fragments.";
  }
  return null;
}

export function AiAssistantSettingsSection({
  onStatusChanged,
}: AiAssistantSettingsSectionProps) {
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [enabled, setEnabled] = useState(false);
  const [providerName, setProviderName] = useState("OpenClaw");
  const [baseUrl, setBaseUrl] = useState("");
  const [savedBaseUrl, setSavedBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [showApiKey, setShowApiKey] = useState(false);
  const [hasApiKey, setHasApiKey] = useState(false);
  const [clearApiKey, setClearApiKey] = useState(false);
  const [allowMemberAccess, setAllowMemberAccess] = useState(true);
  const [systemInstructions, setSystemInstructions] = useState("");
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);

  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);

  const hydrateFromResponse = useCallback((data: AiAssistantSettingsResponse) => {
    setEnabled(Boolean(data.enabled));
    setProviderName(data.provider_name || "OpenClaw");
    setBaseUrl(data.base_url || "");
    setSavedBaseUrl(canonicalizeBaseUrl(data.base_url || ""));
    setModel(data.model || "");
    setHasApiKey(Boolean(data.has_api_key));
    setApiKey("");
    setShowApiKey(false);
    setClearApiKey(false);
    setAllowMemberAccess(Boolean(data.allow_member_access));
    setSystemInstructions(data.system_instructions || "");
    setUpdatedAt(data.updated_at);
  }, []);

  const loadSettings = useCallback(async () => {
    setLoadError(null);
    try {
      const data = await api.getAssistantSettings();
      hydrateFromResponse(data);
    } catch (err) {
      setLoadError(
        err instanceof ApiError ? err.message : "Failed to load AI assistant settings."
      );
    } finally {
      setLoading(false);
    }
  }, [hydrateFromResponse]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  const baseUrlChanged = canonicalizeBaseUrl(baseUrl) !== savedBaseUrl;
  const willAutoClearSavedKey =
    hasApiKey && baseUrlChanged && !apiKey.trim() && !clearApiKey;

  function applyPreset(preset: ProviderPreset) {
    setProviderName(preset.provider_name);
    setBaseUrl(preset.base_url);
    if (!model.trim()) {
      setModel(preset.modelPlaceholder);
    }
    setSaveError(null);
    setSaveSuccess(null);
  }

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setSaveError(null);
    setSaveSuccess(null);

    if (
      HAS_CONTROL_CHARS.test(providerName) ||
      HAS_CONTROL_CHARS.test(model) ||
      HAS_CONTROL_CHARS.test(apiKey)
    ) {
      setSaveError("Fields cannot contain line breaks or control characters.");
      return;
    }

    if (/\0/.test(systemInstructions)) {
      setSaveError("Custom instructions cannot contain null characters.");
      return;
    }

    if (systemInstructions.length > MAX_SYSTEM_INSTRUCTIONS_LENGTH) {
      setSaveError(
        `Custom instructions must be ${MAX_SYSTEM_INSTRUCTIONS_LENGTH} characters or fewer.`
      );
      return;
    }

    const urlValidationError = validateBaseUrl(baseUrl);
    if (urlValidationError) {
      setSaveError(urlValidationError);
      return;
    }

    const trimmedBaseUrl = baseUrl.trim();
    const trimmedModel = model.trim();
    if (enabled) {
      if (!trimmedBaseUrl) {
        setSaveError("Base URL is required when the AI assistant is enabled.");
        return;
      }
      if (!trimmedModel) {
        setSaveError("Model name is required when the AI assistant is enabled.");
        return;
      }
    }

    setSaving(true);
    try {
      const trimmedApiKey = apiKey.trim();
      const updated = await api.saveAssistantSettings({
        enabled,
        provider_name: providerName.trim() || "OpenClaw",
        base_url: trimmedBaseUrl,
        model: trimmedModel,
        api_key: !clearApiKey && trimmedApiKey ? trimmedApiKey : null,
        clear_api_key: clearApiKey,
        allow_member_access: allowMemberAccess,
        system_instructions: systemInstructions.trim(),
      });
      hydrateFromResponse(updated);
      setSaveSuccess(
        updated.enabled
          ? `AI assistant enabled (${updated.provider_name} • ${updated.model}).`
          : "AI assistant settings saved (currently disabled)."
      );
      onStatusChanged?.();
    } catch (err) {
      setSaveError(
        err instanceof ApiError ? err.message : "Failed to save AI assistant settings."
      );
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-2.5">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-500/15 text-indigo-600 dark:text-indigo-400">
            <Sparkles className="h-5 w-5" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900 dark:text-white">
                In-App AI Assistant
              </h2>
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                  enabled
                    ? "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300"
                    : "bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400"
                }`}
              >
                {enabled ? "Enabled" : "Disabled"}
              </span>
            </div>
            <p className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
              Connect any OpenAI-compatible endpoint (OpenClaw, OpenAI, Claude, Gemini, Ollama,
              OpenRouter, or LiteLLM) to enable the read-only “Ask AI” drawer. Owner only.
            </p>
          </div>
        </div>

        {updatedAt && (
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Updated {formatDateTime(updatedAt)}
          </p>
        )}
      </div>

      {loadError && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{loadError}</span>
        </div>
      )}

      {saveError && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-50 px-3.5 py-2.5 text-sm text-rose-700 dark:bg-rose-950/60 dark:text-rose-200">
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{saveError}</span>
        </div>
      )}

      {saveSuccess && (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-50 px-3.5 py-2.5 text-sm text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-200">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{saveSuccess}</span>
        </div>
      )}

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-500 dark:border-slate-800 dark:bg-slate-950/40 dark:text-slate-400">
          Loading AI assistant settings...
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-5">
          {/* Enable & Access Toggles */}
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 transition hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/50 dark:hover:border-slate-700">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => {
                  setEnabled(e.target.checked);
                  setSaveError(null);
                }}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
              />
              <div>
                <span className="block text-sm font-semibold text-slate-900 dark:text-white">
                  Enable Ask AI Drawer
                </span>
                <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">
                  Shows the “Ask AI” button in the navigation bar when Base URL and Model are set.
                </span>
              </div>
            </label>

            <label className="flex cursor-pointer items-start gap-3 rounded-xl border border-slate-200 bg-slate-50 p-3.5 transition hover:border-slate-300 dark:border-slate-800 dark:bg-slate-950/50 dark:hover:border-slate-700">
              <input
                type="checkbox"
                checked={allowMemberAccess}
                onChange={(e) => setAllowMemberAccess(e.target.checked)}
                className="mt-0.5 h-4 w-4 rounded border-slate-300 text-emerald-600 focus:ring-emerald-500 dark:border-slate-600 dark:bg-slate-900"
              />
              <div>
                <span className="flex items-center gap-1.5 text-sm font-semibold text-slate-900 dark:text-white">
                  <Users className="h-3.5 w-3.5 text-sky-500" />
                  Allow Household Members
                </span>
                <span className="mt-0.5 block text-xs text-slate-500 dark:text-slate-400">
                  Let Full and Read-Only workspace members ask read-only questions too.
                </span>
              </div>
            </label>
          </div>

          {/* Quick Provider Presets */}
          <div>
            <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Quick Presets
            </p>
            <div className="flex flex-wrap gap-2">
              {PROVIDER_PRESETS.map((preset) => (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => applyPreset(preset)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:border-indigo-400 hover:bg-indigo-50/60 hover:text-indigo-700 dark:border-slate-700 dark:bg-slate-800 dark:text-slate-200 dark:hover:border-indigo-500/50 dark:hover:bg-indigo-950/40 dark:hover:text-indigo-300"
                >
                  {preset.label}
                </button>
              ))}
            </div>
          </div>

          {/* Endpoint Fields */}
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="ai-provider-name"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Provider Display Name
              </label>
              <input
                id="ai-provider-name"
                type="text"
                maxLength={64}
                placeholder="OpenClaw"
                value={providerName}
                onChange={(e) => setProviderName(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div>
              <label
                htmlFor="ai-model"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Model ID {enabled && <span className="text-rose-500">*</span>}
              </label>
              <input
                id="ai-model"
                type="text"
                maxLength={150}
                required={enabled}
                placeholder="gpt-4o-mini or openclaw/default"
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
            </div>

            <div className="sm:col-span-2">
              <label
                htmlFor="ai-base-url"
                className="mb-1 block text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                OpenAI-Compatible Base URL {enabled && <span className="text-rose-500">*</span>}
              </label>
              <input
                id="ai-base-url"
                type="url"
                maxLength={500}
                required={enabled}
                placeholder="https://api.openai.com/v1"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
              />
              <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
                The backend sends chat completion requests to{" "}
                <code className="font-mono">{(baseUrl.trim().replace(/\/+$/, "") || "<base_url>")}/chat/completions</code>.
              </p>
            </div>

            <div className="sm:col-span-2">
              <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                <label
                  htmlFor="ai-api-key"
                  className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
                >
                  API Key (Optional for Local Providers)
                </label>
                {hasApiKey && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-700 dark:text-emerald-300">
                    <Lock className="h-3 w-3" />
                    Encrypted key saved
                  </span>
                )}
              </div>

              <div className="relative">
                <input
                  id="ai-api-key"
                  type={showApiKey ? "text" : "password"}
                  maxLength={512}
                  autoComplete="new-password"
                  disabled={clearApiKey}
                  placeholder={
                    hasApiKey
                      ? "Leave blank to keep existing saved API key"
                      : "sk-... (optional for unauthenticated local endpoints)"
                  }
                  value={apiKey}
                  onChange={(e) => {
                    setApiKey(e.target.value);
                    if (e.target.value.trim()) {
                      setClearApiKey(false);
                    }
                  }}
                  className="w-full rounded-xl border border-slate-300 bg-white py-2 pl-3.5 pr-10 font-mono text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 disabled:cursor-not-allowed disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
                />
                <button
                  type="button"
                  onClick={() => setShowApiKey((prev) => !prev)}
                  disabled={clearApiKey}
                  aria-label={showApiKey ? "Hide API key" : "Show API key"}
                  className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-500 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-50 dark:text-slate-400 dark:hover:bg-slate-800 dark:hover:text-slate-200"
                >
                  {showApiKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>

              {hasApiKey && (
                <label className="mt-2 inline-flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
                  <input
                    type="checkbox"
                    checked={clearApiKey}
                    onChange={(e) => {
                      setClearApiKey(e.target.checked);
                      if (e.target.checked) {
                        setApiKey("");
                      }
                    }}
                    className="h-3.5 w-3.5 rounded border-slate-300 text-rose-600 focus:ring-rose-500 dark:border-slate-600 dark:bg-slate-900"
                  />
                  Remove saved API key on save
                </label>
              )}
            </div>
          </div>

          {/* Optional Custom Instructions */}
          <div>
            <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
              <label
                htmlFor="ai-system-instructions"
                className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400"
              >
                Custom Instructions (Optional)
              </label>
              <span
                className={`text-[11px] font-medium tabular-nums ${
                  systemInstructions.length > MAX_SYSTEM_INSTRUCTIONS_LENGTH - 150
                    ? "text-amber-600 dark:text-amber-400"
                    : "text-slate-400 dark:text-slate-500"
                }`}
              >
                {systemInstructions.length} / {MAX_SYSTEM_INSTRUCTIONS_LENGTH}
              </span>
            </div>
            <textarea
              id="ai-system-instructions"
              rows={4}
              maxLength={MAX_SYSTEM_INSTRUCTIONS_LENGTH}
              placeholder="e.g., Keep answers brief, prefer bullet points over tables, and always highlight debts above 15% APR."
              value={systemInstructions}
              onChange={(e) => setSystemInstructions(e.target.value)}
              className="w-full resize-y rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none focus:border-emerald-500 focus:ring-2 focus:ring-emerald-500/20 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
            <p className="mt-1 text-[11px] text-slate-500 dark:text-slate-400">
              Guides response tone, formatting, and focus areas. The assistant always remains
              strictly read-only and grounded in your workspace snapshot.
            </p>
          </div>

          {/* Warning when Base URL changes without entering a new API key */}
          {willAutoClearSavedKey && (
            <div className="flex items-start gap-2.5 rounded-xl border border-amber-400/70 bg-amber-50 px-3.5 py-3 text-xs text-amber-900 dark:border-amber-500/40 dark:bg-amber-950/40 dark:text-amber-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
              <div>
                <p className="font-semibold">Base URL changed — saved API key will be cleared</p>
                <p className="mt-0.5 text-amber-800/90 dark:text-amber-300/90">
                  For security, the saved API key is bound to your previous Base URL. Saving this
                  new URL without entering a new API key will automatically clear the stored key.
                </p>
              </div>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4 dark:border-slate-800">
            <p className="max-w-xl text-xs text-slate-500 dark:text-slate-400">
              When someone asks a question, the server sends a compact read-only financial summary
              (balances, debts, upcoming 30-day cashflows, and recent ledger entries) to your
              configured provider. The assistant cannot modify data.
            </p>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 dark:bg-emerald-500 dark:text-slate-950 dark:hover:bg-emerald-400"
            >
              <Save className="h-4 w-4" />
              {saving ? "Saving..." : "Save AI Settings"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
