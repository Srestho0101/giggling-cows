"use client";

import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icon } from "@/components/icons";
import { apiUrl } from "@/lib/api";

type ChatMessage = { role: "user" | "assistant"; content: string };
type ChatApiResponse = { reply: string };

const openingMessage: ChatMessage = {
  role: "assistant",
  content: "Peace to you. I have tended cows for 404 years. What is weighing on your farm today?",
};

const suggestedQuestions = [
  "How do I help a cow that has stopped eating?",
  "What should I consider when planning a feeding routine?",
  "How can I make a new calf feel safe?",
];

export function FarmMentorChat() {
  const [messages, setMessages] = useState<ChatMessage[]>([openingMessage]);
  const [draft, setDraft] = useState("");
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const conversationRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    conversationRef.current?.scrollTo({
      top: conversationRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages, isSending]);

  async function sendMessage(text: string) {
    const content = text.trim();
    if (!content || isSending) return;

    const nextMessages: ChatMessage[] = [...messages, { role: "user", content }];
    setMessages(nextMessages);
    setDraft("");
    setError(null);
    setIsSending(true);
    if (textareaRef.current) textareaRef.current.style.height = "auto";

    try {
      const response = await fetch(apiUrl("/chat"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: nextMessages }),
        signal: AbortSignal.timeout(100_000),
      });
      const payload = (await response.json().catch(() => null)) as
        | ChatApiResponse
        | { detail?: string }
        | null;
      if (!response.ok || !payload || !("reply" in payload)) {
        throw new Error(
          payload && "detail" in payload && payload.detail
            ? payload.detail
            : "The mentor could not answer just now. Please try again.",
        );
      }
      setMessages([...nextMessages, { role: "assistant", content: payload.reply }]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not reach the mentor. Please try again.");
    } finally {
      setIsSending(false);
      textareaRef.current?.focus();
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void sendMessage(draft);
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void sendMessage(draft);
    }
  }

  function startNewChat() {
    setMessages([openingMessage]);
    setDraft("");
    setError(null);
    textareaRef.current?.focus();
  }

  return (
    <div className="mx-auto flex min-h-[calc(100dvh-58px)] max-w-5xl flex-col px-4 py-5 sm:px-6 sm:py-7">
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="grid size-11 place-items-center rounded-full bg-accent-soft text-accent">
            <span className="text-xl" role="img" aria-label="Monk">🧘</span>
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-[17px] font-semibold tracking-tight text-ink">The Farm Mentor</h2>
              <span className="rounded-full border border-line bg-surface px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">
                Workers AI
              </span>
            </div>
            <p className="mt-0.5 text-[12px] text-muted">A calm voice with 404 years in the cowshed</p>
          </div>
        </div>
        <button
          type="button"
          onClick={startNewChat}
          className="inline-flex h-9 items-center gap-2 rounded-[6px] border border-line bg-surface px-3 text-[12px] font-medium text-muted transition-colors hover:border-accent hover:text-ink"
        >
          <Icon name="plus" className="size-3.5" />
          New conversation
        </button>
      </div>

      <section className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-[10px] border border-line bg-surface shadow-sm">
        <div className="flex items-center gap-2 border-b border-line bg-subtle px-4 py-2.5 text-[11px] text-muted sm:px-5">
          <span className="size-1.5 rounded-full bg-accent" />
          Independent chat <span aria-hidden="true">·</span> No farm records are shared
        </div>

        <div ref={conversationRef} className="flex-1 space-y-5 overflow-y-auto px-4 py-5 sm:px-7 sm:py-7" aria-live="polite">
          {messages.map((message, index) => {
            const isAssistant = message.role === "assistant";
            return (
              <div key={`${index}-${message.role}`} className={`flex gap-3 ${isAssistant ? "justify-start" : "justify-end"}`}>
                {isAssistant && (
                  <div className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-sm" aria-hidden="true">
                    🧘
                  </div>
                )}
                <div
                  className={`max-w-[min(88%,42rem)] rounded-2xl px-4 py-3 text-[13.5px] leading-6 sm:px-5 ${
                    isAssistant
                      ? "rounded-tl-md border border-line bg-subtle text-ink"
                      : "rounded-tr-md bg-accent text-on-accent"
                  }`}
                >
                  <p className="whitespace-pre-wrap">{message.content}</p>
                </div>
                {!isAssistant && (
                  <div className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-hay/20 text-sm" aria-hidden="true">
                    🐄
                  </div>
                )}
              </div>
            );
          })}

          {isSending && (
            <div className="flex items-center gap-3 text-[12px] text-muted" role="status">
              <div className="grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-sm" aria-hidden="true">🧘</div>
              <span className="animate-pulse">The mentor is gathering his thoughts…</span>
            </div>
          )}
          {error && (
            <p role="alert" className="ml-11 rounded-[6px] border border-warn/30 bg-warn-soft px-3 py-2 text-[12px] text-warn">
              {error}
            </p>
          )}

          {messages.length === 1 && (
            <div className="ml-11 pt-2">
              <p className="mb-2.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">A few paths to begin</p>
              <div className="flex max-w-2xl flex-wrap gap-2">
                {suggestedQuestions.map((question) => (
                  <button
                    key={question}
                    type="button"
                    disabled={isSending}
                    onClick={() => void sendMessage(question)}
                    className="rounded-full border border-line bg-surface px-3 py-2 text-left text-[11.5px] text-muted transition-colors hover:border-accent hover:bg-accent-soft hover:text-ink disabled:opacity-50"
                  >
                    {question}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        <form onSubmit={handleSubmit} className="border-t border-line bg-subtle p-3 sm:p-4">
          <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-[9px] border border-line-strong bg-field p-2 transition-colors focus-within:border-accent">
            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={handleKeyDown}
              onInput={(event) => {
                event.currentTarget.style.height = "auto";
                event.currentTarget.style.height = `${Math.min(event.currentTarget.scrollHeight, 160)}px`;
              }}
              maxLength={4000}
              rows={1}
              aria-label="Message the farm mentor"
              placeholder="Ask about your cows or farm…"
              className="max-h-40 min-h-10 flex-1 resize-none border-0 bg-transparent px-2 py-2 text-[13px] leading-5 text-ink outline-none placeholder:text-muted/80 focus-visible:outline-none"
            />
            <button
              type="submit"
              disabled={!draft.trim() || isSending}
              aria-label="Send message"
              className="grid size-10 shrink-0 place-items-center rounded-[7px] bg-accent text-on-accent transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-45"
            >
              {isSending ? <span className="size-4 animate-spin rounded-full border-2 border-on-accent/30 border-t-on-accent" /> : <Icon name="arrow-left" className="size-4 rotate-180" />}
            </button>
          </div>
          <p className="mx-auto mt-2 max-w-3xl text-center text-[10px] text-muted">
            Replies come from an AI model. Start a new conversation to clear this chat. Enter to send, Shift+Enter for a new line.
          </p>
        </form>
      </section>
    </div>
  );
}
