// "Receber atualizações" on the client's page: one box, by email (A32, 20 Oct
// 2026) or, where the office has it, by WhatsApp (A47), WhatsApp first (Fabio,
// 29 Nov 2026: it's what clients use most). Each is signed up at once: the
// address gets a welcome email with a link to stop them, the number a welcome
// message saying how (SAIR). The WhatsApp intro says it is WhatsApp, not
// who sends it: clients know the office, not Unio (Fabio, 29 Nov 2026); the
// welcome that follows names the project and the office. Both forms
// stay mounted while the switch hides one, so what was typed in either survives
// a change of mind. On a phone the box starts folded, every visit (Fabio, 29 Nov
// 2026): it sits between the meeting and the files there.
import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";

import { ApiError, api, call } from "../api/client";
import { LIMITS } from "../api/limits";
import { ChipGroup } from "../ui/ChipGroup";
import { emailSuggestion, isEmail, tidyEmail } from "../ui/email";
import { PendingContent } from "../ui/PendingContent";
import { formatPhone, loadPhoneFormatting, parsePhone, typingPhone } from "../ui/phone";
import { useNarrow } from "./narrow";

type Channel = "whatsapp" | "email";

export function Subscribe({
  slug,
  whatsapp = false,
}: {
  slug: string;
  whatsapp?: boolean;
}) {
  const { t } = useTranslation();
  const id = useId();
  const [channel, setChannel] = useState<Channel>(
    whatsapp ? "whatsapp" : "email",
  );
  const narrow = useNarrow();
  const [opened, setOpened] = useState(false);
  const open = !narrow || opened;
  return (
    <section className="client-subscribe" aria-labelledby={`${id}-title`}>
      <h2 id={`${id}-title`}>
        {narrow ? (
          <button
            type="button"
            className="client-subscribe__toggle"
            aria-expanded={open}
            aria-controls={`${id}-body`}
            onClick={() => setOpened(!opened)}
          >
            {t("subscribe.title")}
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              aria-hidden="true"
            >
              <path d="m6 9 6 6 6-6" />
            </svg>
          </button>
        ) : (
          t("subscribe.title")
        )}
      </h2>
      <div id={`${id}-body`} hidden={!open}>
        {whatsapp && (
          <ChipGroup
            label={t("subscribe.channel")}
            segmented
            className="client-subscribe__channel"
            value={channel}
            onChange={(value) => setChannel(value as Channel)}
            chips={[
              { id: "whatsapp", label: t("subscribe.byWhatsApp") },
              { id: "email", label: t("subscribe.byEmail") },
            ]}
          />
        )}
        {whatsapp && (
          <WhatsAppForm slug={slug} hidden={channel !== "whatsapp"} />
        )}
        <EmailForm slug={slug} hidden={channel !== "email"} />
      </div>
    </section>
  );
}

function failed(t: TFunction, failure: unknown): string {
  const code = failure instanceof ApiError ? failure.code : "unexpected";
  return code === "project_archived"
    ? t("subscribe.archived")
    : t(`errors.${code}`, { defaultValue: t("errors.unexpected") });
}

function EmailForm({ slug, hidden }: { slug: string; hidden: boolean }) {
  const { t } = useTranslation();
  const id = useId();
  const [email, setEmail] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  // The address actually sent: the box may change while it's on its way.
  const [sent, setSent] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const tidy = tidyEmail(email);
  const suggestion = isEmail(tidy) ? emailSuggestion(tidy) : null;
  const send = async (event: FormEvent) => {
    event.preventDefault();
    if (!isEmail(tidy)) return setProblem(t("emailField.invalid"));
    setProblem(null);
    setState("sending");
    const address = tidy;
    try {
      await call(
        api.POST("/api/pages/{slug}/subscribe", {
          params: { path: { slug } },
          body: { email: address },
        }),
      );
      setSent(address);
      setState("sent");
    } catch (failure) {
      setProblem(failed(t, failure));
      setState("idle");
    }
  };
  if (state === "sent")
    return (
      <p role="status" hidden={hidden}>
        {t("subscribe.sent", { email: sent })}
      </p>
    );
  return (
    <div hidden={hidden}>
      <p>{t("subscribe.intro")}</p>
      <form onSubmit={send} noValidate>
        <label className="sr" htmlFor={id}>
          {t("subscribe.email")}
        </label>
        <input
          id={id}
          type="text"
          inputMode="email"
          autoComplete="email"
          maxLength={LIMITS.email}
          autoCapitalize="none"
          spellCheck={false}
          placeholder={t("subscribe.placeholder")}
          value={email}
          readOnly={state === "sending"}
          onChange={(event) => setEmail(event.target.value)}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? `${id}-problem` : undefined}
        />
        <button
          className="b b--small b--primary"
          type="submit"
          disabled={state === "sending" || !tidy}
          aria-busy={state === "sending" || undefined}
        >
          <PendingContent pending={state === "sending"}>
            {t("subscribe.submit")}
          </PendingContent>
        </button>
      </form>
      {suggestion && (
        <p className="client-subscribe__hint">
          {t("emailField.didYouMean")}{" "}
          <button type="button" onClick={() => setEmail(suggestion)}>
            {suggestion}
          </button>
          ?
        </p>
      )}
      {problem && (
        <p
          id={`${id}-problem`}
          className="client-subscribe__problem"
          role="alert"
        >
          {problem}
        </p>
      )}
    </div>
  );
}

// Sent with its +, so the server reads any country's number as this page did.
function WhatsAppForm({ slug, hidden }: { slug: string; hidden: boolean }) {
  const { t } = useTranslation();
  const id = useId();
  const [typed, setTyped] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [sent, setSent] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const send = async (event: FormEvent) => {
    event.preventDefault();
    const phone = parsePhone(typed);
    if (!phone) return setProblem(t("errors.invalid_phone"));
    setProblem(null);
    setState("sending");
    try {
      await call(
        api.POST("/api/pages/{slug}/whatsapp", {
          params: { path: { slug } },
          body: { phone: `+${phone}` },
        }),
      );
      setSent(phone);
      setState("sent");
    } catch (failure) {
      setProblem(failed(t, failure));
      setState("idle");
    }
  };
  if (state === "sent")
    return (
      <p role="status" hidden={hidden}>
        {t("subscribe.whatsappSent", { phone: formatPhone(sent) })}
      </p>
    );
  return (
    <div hidden={hidden}>
      <p>{t("subscribe.whatsappIntro")}</p>
      <form onSubmit={send} noValidate>
        <label className="sr" htmlFor={id}>
          {t("subscribe.whatsappPhone")}
        </label>
        <input
          id={id}
          type="tel"
          inputMode="tel"
          autoComplete="tel"
          maxLength={LIMITS.phone}
          placeholder={t("subscribe.whatsappPlaceholder")}
          value={typed}
          readOnly={state === "sending"}
          onChange={(event) => setTyped(typingPhone(event.target.value, typed))}
          onFocus={() => void loadPhoneFormatting()}
          aria-invalid={problem ? true : undefined}
          aria-describedby={problem ? `${id}-problem` : undefined}
        />
        <button
          className="b b--small b--primary"
          type="submit"
          disabled={state === "sending" || !typed.trim()}
          aria-busy={state === "sending" || undefined}
        >
          <PendingContent pending={state === "sending"}>
            {t("subscribe.submit")}
          </PendingContent>
        </button>
      </form>
      {problem && (
        <p
          id={`${id}-problem`}
          className="client-subscribe__problem"
          role="alert"
        >
          {problem}
        </p>
      )}
    </div>
  );
}
