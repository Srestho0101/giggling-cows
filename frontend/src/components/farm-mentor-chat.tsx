"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Icon } from "@/components/icons";
import { apiUrl } from "@/lib/api";
import { useI18n } from "@/lib/i18n";

type ChatMessage = { role: "user" | "assistant"; content: string };
type ChatApiResponse = { reply: string };

export function FarmMentorChat({ onClose }: { onClose: () => void }) {
  const { lang, tr } = useI18n();
  const openingMessage = useMemo<ChatMessage>(() => ({
    role: "assistant",
    content: tr(
      "Peace to you. I have tended cows for 404 years. What is weighing on your farm today?",
      "আসসালামু আলাইকুম। ৪০৪ বছর ধরে গরুর যত্ন করছি। আজ খামার নিয়ে কী ভাবছেন?",
    ),
  }), [tr]);
  const suggestedQuestions = lang === "bn"
    ? ["গরু খাওয়া বন্ধ করলে কীভাবে সাহায্য করব?", "গরুর খাবারের রুটিন ঠিক করতে কী কী ভাবা দরকার?", "নতুন বাছুরকে কীভাবে নিরাপদ বোধ করাব?"]
    : ["How do I help a cow that has stopped eating?", "What should I consider when planning a feeding routine?", "How can I make a new calf feel safe?"];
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

  useEffect(() => {
    if (messages.length === 1 && messages[0].role === "assistant") {
      setMessages([openingMessage]);
    }
  }, [openingMessage]);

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
            : tr("The mentor could not answer just now. Please try again.", "এখন উত্তর দেওয়া যাচ্ছে না। একটু পরে আবার চেষ্টা করুন।"),
        );
      }
      setMessages([...nextMessages, { role: "assistant", content: payload.reply }]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr("Could not reach the mentor. Please try again.", "খামার গুরুর সঙ্গে যোগাযোগ করা যাচ্ছে না। আবার চেষ্টা করুন।"));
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
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-3">
        <div className="flex items-center gap-3">
          <div className="grid size-9 place-items-center rounded-full bg-accent-soft text-accent">
            <span className="text-lg" role="img" aria-label="Monk">🧘</span>
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-[14px] font-semibold tracking-tight text-ink">{tr("The Farm Mentor", "খামার গুরু")}</h2>
              <span className="rounded-full border border-line bg-surface px-2 py-0.5 text-[10px] font-semibold uppercase tracking-[0.12em] text-muted">
                {tr("Workers AI", "এআই সহায়ক")}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] text-muted">{tr("A calm voice with 404 years in the cowshed", "গরুর যত্নে ৪০৪ বছরের অভিজ্ঞ এক শান্ত সঙ্গী")}</p>
          </div>
        </div>
        <button
          type="button"
          onClick={startNewChat}
          aria-label={tr("New conversation", "নতুন আলাপ")}
          className="inline-flex h-8 items-center gap-1.5 rounded-[6px] border border-line bg-surface px-2 text-[11px] font-medium text-muted transition-colors hover:border-accent hover:text-ink"
        >
          <Icon name="plus" className="size-3.5" />
          {tr("New conversation", "নতুন আলাপ")}
        </button>
        <button type="button" aria-label={tr("Close AI chat", "এআই আলাপ বন্ধ করুন")} onClick={onClose} className="grid size-8 shrink-0 place-items-center rounded-[6px] text-muted hover:bg-wash hover:text-ink">
          <Icon name="close" className="size-4" />
        </button>
      </div>

      <section className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <div className="flex items-center gap-2 border-b border-line bg-subtle px-3 py-2 text-[10px] text-muted">
          <span className="size-1.5 rounded-full bg-accent" />
          {tr("Independent chat", "ব্যক্তিগত আলাপ")} <span aria-hidden="true">·</span> {tr("No farm records are shared", "খামারের কোনো তথ্য এখানে শেয়ার হয় না")}
        </div>

        <div ref={conversationRef} className="flex-1 space-y-4 overflow-y-auto px-3 py-4" aria-live="polite">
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
              <span className="animate-pulse">{tr("The mentor is gathering his thoughts…", "খামার গুরু একটু ভেবে নিচ্ছেন…")}</span>
            </div>
          )}
          {error && (
            <p role="alert" className="ml-11 rounded-[6px] border border-warn/30 bg-warn-soft px-3 py-2 text-[12px] text-warn">
              {error}
            </p>
          )}

          {messages.length === 1 && (
            <div className="ml-11 pt-2">
              <p className="mb-2.5 text-[11px] font-semibold uppercase tracking-[0.1em] text-muted">{tr("A few paths to begin", "কথা শুরু করতে পারেন এভাবে")}</p>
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
              aria-label={tr("Message the farm mentor", "খামার গুরুকে বার্তা লিখুন")}
              placeholder={tr("Ask about your cows or farm…", "গরু বা খামার নিয়ে জানতে লিখুন…")}
              className="max-h-40 min-h-10 flex-1 resize-none border-0 bg-transparent px-2 py-2 text-[13px] leading-5 text-ink outline-none placeholder:text-muted/80 focus-visible:outline-none"
            />
            <button
              type="submit"
              disabled={!draft.trim() || isSending}
              aria-label={tr("Send message", "বার্তা পাঠান")}
              className="grid size-10 shrink-0 place-items-center rounded-[7px] bg-accent text-on-accent transition-colors hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-45"
            >
              {isSending ? <span className="size-4 animate-spin rounded-full border-2 border-on-accent/30 border-t-on-accent" /> : <Icon name="arrow-left" className="size-4 rotate-180" />}
            </button>
          </div>
          <p className="mx-auto mt-2 max-w-3xl text-center text-[10px] text-muted">
            {tr("Replies come from an AI model. Start a new conversation to clear this chat. Enter to send, Shift+Enter for a new line.", "উত্তরগুলো এআই তৈরি করে। আলাপ মুছতে নতুন আলাপ শুরু করুন। পাঠাতে Enter, নতুন লাইন দিতে Shift+Enter চাপুন।")}
          </p>
        </form>
      </section>
    </div>
  );
}
