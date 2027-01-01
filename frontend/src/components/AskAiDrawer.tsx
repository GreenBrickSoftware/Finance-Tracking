import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  AlertCircle,
  Loader2,
  Maximize2,
  Minimize2,
  RotateCcw,
  Send,
  ShieldCheck,
  Sparkles,
  X,
} from "lucide-react";
import { ApiError, api } from "../api/client";
import type { AssistantChatMessage } from "../types/api";
import { formatDateTime } from "../utils/format";
import { SafeMarkdown } from "./SafeMarkdown";

interface AskAiDrawerProps {
  open: boolean;
  onClose: () => void;
  providerName: string;
  model: string;
}

interface DrawerMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  providerName?: string;
  model?: string;
  generatedAt?: string;
}

const MAX_HISTORY_TURNS = 6;
const MAX_QUESTION_LENGTH = 2000;

const SUGGESTED_PROMPTS = [
  "Which debt should I prioritize extra payments toward first?",
  "What bills and scheduled cashflows are coming up in the next 30 days?",
  "Summarize my total debt, liquid cash, and net worth.",
  "How much estimated monthly interest am I paying across my active debts?",
];

function renderPlainTextParagraphs(content: string) {
  const paragraphs = content
    .replace(/\r\n/g, "\n")
    .split(/\n{2,}/)
    .filter((block) => block.length > 0);

  if (paragraphs.length === 0) {
    return <p className="whitespace-pre-wrap break-words">{content}</p>;
  }

  return (
    <div className="space-y-2.5">
      {paragraphs.map((paragraph, index) => (
        <p key={index} className="whitespace-pre-wrap break-words leading-relaxed">
          {paragraph}
        </p>
      ))}
    </div>
  );
}

export function AskAiDrawer({
  open,
  onClose,
  providerName,
  model,
}: AskAiDrawerProps) {
  const [messages, setMessages] = useState<DrawerMessage[]>([]);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [expanded, setExpanded] = useState(false);

  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;

    function handleKeyDown(event: globalThis.KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }

    window.addEventListener("keydown", handleKeyDown);
    const focusTimer = window.setTimeout(() => {
      inputRef.current?.focus();
    }, 50);

    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.clearTimeout(focusTimer);
    };
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [open, messages, sending]);

  if (!open) {
    return null;
  }

  async function submitQuestion(rawText: string) {
    const trimmed = rawText.trim();
    if (!trimmed || sending) return;

    if (trimmed.length > MAX_QUESTION_LENGTH) {
      setErrorMsg(`Questions must be ${MAX_QUESTION_LENGTH} characters or fewer.`);
      return;
    }

    const history: AssistantChatMessage[] = messages
      .slice(-MAX_HISTORY_TURNS)
      .map((msg) => ({ role: msg.role, content: msg.content }));

    const optimisticUserMsg: DrawerMessage = {
      id: `user-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      role: "user",
      content: trimmed,
    };

    setErrorMsg(null);
    setQuestion("");
    setMessages((prev) => [...prev, optimisticUserMsg]);
    setSending(true);

    try {
      const response = await api.askAssistant({
        question: trimmed,
        history,
      });
      const assistantMsg: DrawerMessage = {
        id: `assistant-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        role: "assistant",
        content: response.answer,
        providerName: response.provider_name,
        model: response.model,
        generatedAt: response.generated_at,
      };
      setMessages((prev) => [...prev, assistantMsg]);
    } catch (err) {
      setMessages((prev) => prev.filter((msg) => msg.id !== optimisticUserMsg.id));
      setQuestion(trimmed);
      setErrorMsg(
        err instanceof ApiError
          ? err.message
          : "Failed to get a response from the AI assistant."
      );
    } finally {
      setSending(false);
    }
  }

  function handleFormSubmit(event: FormEvent) {
    event.preventDefault();
    void submitQuestion(question);
  }

  function handleTextareaKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void submitQuestion(question);
    }
  }

  function handleClearConversation() {
    if (sending) return;
    setMessages([]);
    setErrorMsg(null);
    inputRef.current?.focus();
  }

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      role="dialog"
      aria-modal="true"
      aria-label="Ask AI Assistant"
    >
      {/* Backdrop */}
      <div
        className="fixed inset-0 bg-slate-950/50 backdrop-blur-[2px] transition-opacity"
        onClick={onClose}
        aria-hidden="true"
      />

      {/* Slide-over / Full-screen panel */}
      <div
        className={`z-10 flex flex-col bg-white shadow-2xl dark:bg-slate-950 ${
          expanded
            ? "fixed inset-0 max-w-none overflow-hidden rounded-none border border-slate-200 sm:inset-4 sm:rounded-2xl dark:border-slate-800"
            : "relative h-full w-full max-w-lg border-l border-slate-200 dark:border-slate-800"
        }`}
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-4 dark:border-slate-800">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-500/15 text-indigo-600 dark:text-indigo-400">
              <Sparkles className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <h2 className="truncate text-base font-semibold text-slate-900 dark:text-white">
                  Ask AI
                </h2>
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[10px] font-semibold text-emerald-700 dark:text-emerald-300">
                  <ShieldCheck className="h-3 w-3" />
                  Read-only
                </span>
              </div>
              <p className="truncate text-xs text-slate-500 dark:text-slate-400">
                {providerName || "AI Assistant"}
                {model ? ` • ${model}` : ""}
              </p>
            </div>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {messages.length > 0 && (
              <button
                type="button"
                onClick={handleClearConversation}
                disabled={sending}
                title="Clear conversation"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-medium text-slate-600 transition hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                Clear
              </button>
            )}
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              title={expanded ? "Collapse side drawer" : "Expand to full screen"}
              aria-label={expanded ? "Collapse side drawer" : "Expand to full screen"}
              aria-pressed={expanded}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              {expanded ? (
                <Minimize2 className="h-4 w-4" />
              ) : (
                <Maximize2 className="h-4 w-4" />
              )}
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close Ask AI drawer"
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-slate-200 bg-slate-50 text-slate-600 transition hover:bg-slate-100 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-300 dark:hover:bg-slate-800"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Conversation Body */}
        <div className="flex-1 overflow-y-auto px-5 py-4" aria-live="polite">
          {messages.length === 0 ? (
            <div
              className={`flex h-full flex-col justify-center space-y-5 ${
                expanded ? "mx-auto w-full max-w-2xl" : ""
              }`}
            >
              <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 dark:border-slate-800 dark:bg-slate-900/70">
                <p className="text-sm font-semibold text-slate-900 dark:text-white">
                  Financial Q&amp;A using your live workspace snapshot
                </p>
                <p className="mt-1 text-xs leading-relaxed text-slate-600 dark:text-slate-400">
                  Ask about your debt balances, interest costs, payoff strategy, upcoming 30-day
                  cashflows, or net worth. The assistant is strictly read-only and cannot alter any
                  records.
                </p>
              </div>

              <div>
                <p className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
                  Suggested questions
                </p>
                <div className="space-y-2">
                  {SUGGESTED_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      disabled={sending}
                      onClick={() => void submitQuestion(prompt)}
                      className="w-full rounded-xl border border-slate-200 bg-white px-3.5 py-2.5 text-left text-xs font-medium text-slate-700 transition hover:border-indigo-400 hover:bg-indigo-50/50 hover:text-indigo-700 disabled:opacity-50 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200 dark:hover:border-indigo-500/50 dark:hover:bg-indigo-950/30 dark:hover:text-indigo-300"
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              {messages.map((msg) => {
                const isUser = msg.role === "user";
                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${isUser ? "items-end" : "items-start"}`}
                  >
                    <div
                      className={`min-w-0 rounded-2xl px-4 py-3 text-sm ${
                        isUser
                          ? "max-w-[90%] bg-emerald-600 text-white dark:bg-emerald-500 dark:text-slate-950"
                          : `${
                              expanded ? "max-w-[96%]" : "max-w-[90%]"
                            } border border-slate-200 bg-slate-50 text-slate-800 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-100`
                      }`}
                    >
                      {isUser ? (
                        renderPlainTextParagraphs(msg.content)
                      ) : (
                        <SafeMarkdown content={msg.content} />
                      )}
                    </div>
                    {!isUser && (msg.providerName || msg.generatedAt) && (
                      <span className="mt-1 px-1 text-[11px] text-slate-400 dark:text-slate-500">
                        {msg.providerName}
                        {msg.model ? ` • ${msg.model}` : ""}
                        {msg.generatedAt ? ` • ${formatDateTime(msg.generatedAt)}` : ""}
                      </span>
                    )}
                  </div>
                );
              })}

              {sending && (
                <div className="flex items-start">
                  <div className="inline-flex items-center gap-2 rounded-2xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-300">
                    <Loader2 className="h-4 w-4 animate-spin text-indigo-500" />
                    <span>Analyzing your financial snapshot...</span>
                  </div>
                </div>
              )}

              <div ref={endRef} />
            </div>
          )}
        </div>

        {/* Error Banner */}
        {errorMsg && (
          <div
            role="alert"
            aria-live="assertive"
            className="border-t border-rose-200 bg-rose-50 px-5 py-2.5 text-xs text-rose-700 dark:border-rose-500/30 dark:bg-rose-950/60 dark:text-rose-200"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2">
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>{errorMsg}</span>
              </div>
              <button
                type="button"
                onClick={() => setErrorMsg(null)}
                aria-label="Dismiss error"
                className="rounded p-0.5 hover:bg-rose-200/60 dark:hover:bg-rose-900/50"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* Composer */}
        <form
          onSubmit={handleFormSubmit}
          className="border-t border-slate-200 bg-slate-50/70 p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] sm:pb-4 dark:border-slate-800 dark:bg-slate-900/70"
        >
          <div className="flex items-end gap-2">
            <textarea
              ref={inputRef}
              rows={2}
              maxLength={MAX_QUESTION_LENGTH}
              disabled={sending}
              placeholder="Ask about your debts, cashflows, or net worth..."
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={handleTextareaKeyDown}
              className="max-h-36 min-h-[44px] flex-1 resize-y rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 outline-none focus:border-indigo-500 focus:ring-2 focus:ring-indigo-500/20 disabled:opacity-60 dark:border-slate-700 dark:bg-slate-950 dark:text-white"
            />
            <button
              type="submit"
              disabled={sending || !question.trim()}
              aria-label="Send question"
              className="inline-flex h-11 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-indigo-600 px-4 text-sm font-semibold text-white transition hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-indigo-500 dark:hover:bg-indigo-400"
            >
              {sending ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Send className="h-4 w-4" />
              )}
              <span className="hidden sm:inline">Ask</span>
            </button>
          </div>
          <div className="mt-1.5 flex items-center justify-between text-[11px] text-slate-400 dark:text-slate-500">
            <span>Enter to send • Shift+Enter for new line (up to {MAX_HISTORY_TURNS} turns kept)</span>
            {question.length > MAX_QUESTION_LENGTH - 300 && (
              <span>
                {question.length}/{MAX_QUESTION_LENGTH}
              </span>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}
