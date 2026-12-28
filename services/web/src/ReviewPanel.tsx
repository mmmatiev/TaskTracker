import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, assignmentPath, command } from "./api";
import { DecisionActions } from "./AttentionPanel";
import { MarkdownView } from "./markdown";
import {
  clearDraft,
  conflictToken,
  emptyDraft,
  errorText,
  isStale,
  loadDraft,
  loadResults,
  loadTaskDecisions,
  localBounds,
  rangeText,
  resolvePath,
  saveDraft,
  type AttemptLite,
  type Decision,
  type DecisionDraft,
  type ResultVersion,
  type ReviewInterval,
} from "./review";
import "./review.css";
import { rfc3339ToLocal } from "./time";
import type { ApiError, Session, Task } from "./types";

type AssignmentRead = {
  review_reservations: ReviewInterval[];
  active_attempt_id: string | null;
  attempt?: AttemptLite | null;
  terms?: { review_duration_minutes: number | null };
};

export function ReviewPanel({
  task,
  session,
  timezone,
  onChanged,
  locked,
}: {
  task: Task;
  locked: boolean;
  session: Session;
  timezone: string;
  onChanged: () => Promise<void>;
}) {
  const dirty = useRef(false);
  const [attempt, setAttempt] = useState<AttemptLite | null>(null);
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [results, setResults] = useState<ResultVersion[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const [interval, setInterval] = useState<ReviewInterval | null>(null);
  const [otherSlots, setOtherSlots] = useState<ReviewInterval[]>([]);
  const [day, setDay] = useState("");
  const [start, setStart] = useState("10:00");
  const [end, setEnd] = useState("10:30");
  const [drafts, setDrafts] = useState<Record<string, DecisionDraft>>({});
  const [kids, setKids] = useState<Record<string, boolean>>({});
  const [token, setToken] = useState("");
  const [error, setError] = useState("");
  const [saving, setBusy] = useState(false);
  const busy = saving || locked;
  const seq = useRef(0);

  function draftOf(id: string) {
    return drafts[id] ?? loadDraft(id) ?? emptyDraft();
  }

  function fillTimes(next: ReviewInterval | null, minutes: number) {
    if (dirty.current) return;
    if (next) {
      const a = rfc3339ToLocal(next.start_at, timezone);
      const b = rfc3339ToLocal(next.end_at, timezone);
      setDay(a.date);
      setStart(a.time);
      setEnd(b.time);
      return;
    }
    const today = rfc3339ToLocal(new Date().toISOString(), timezone);
    setDay(today.date);
    setStart("10:00");
    const total = 10 * 60 + (minutes || 30);
    setEnd(
      String(Math.floor(total / 60)).padStart(2, "0") +
        ":" +
        String(total % 60).padStart(2, "0"),
    );
  }

  async function load() {
    const n = ++seq.current;
    let assignment: AssignmentRead;
    try {
      assignment = await api<AssignmentRead>(assignmentPath(task.id));
    } catch (caught) {
      if ((caught as ApiError).status === 404) return;
      throw caught;
    }
    const live = assignment.attempt ?? null;
    const minutes = live?.terms?.review_duration_minutes ?? 30;
    const nextDecisions = await loadTaskDecisions(task.id);
    const attemptId =
      live?.id ?? nextDecisions.find((d) => d.kind === "review")?.attempt_id;
    const nextResults = attemptId ? await loadResults(task.id, attemptId) : [];
    if (n !== seq.current) return;
    const nextInterval =
      assignment.review_reservations.find(
        (i) =>
          i.attempt_id === live?.id && i.review_binding_state !== "finished",
      ) ??
      assignment.review_reservations.find(
        (i) => i.review_binding_state === "needs_confirmation",
      ) ??
      null;
    nextResults.sort((a, b) => b.number - a.number || a.id.localeCompare(b.id));
    setAttempt(live);
    setDecisions(nextDecisions);
    setResults(nextResults);
    setInterval(nextInterval);
    setOtherSlots(
      assignment.review_reservations.filter((i) => i.id !== nextInterval?.id),
    );
    setPicked((current) => {
      if (current && nextResults.some((item) => item.id === current))
        return current;
      return (
        nextInterval?.result_version_id ??
        live?.current_result_version_id ??
        nextResults[0]?.id ??
        null
      );
    });
    fillTimes(nextInterval, minutes);
    setDrafts((current) => {
      const merged = { ...current };
      for (const decision of nextDecisions) {
        if (!merged[decision.id]) {
          const stored = loadDraft(decision.id) ?? emptyDraft();
          if (!stored.pinStatus) {
            stored.pinStatus = decision.status;
            stored.pinResult = decision.result_version_id ?? "";
          }
          merged[decision.id] = stored;
        }
      }
      return merged;
    });
  }

  useEffect(() => {
    if (!dirty.current) setError("");
    void load().catch((caught: Error) => {
      setError(caught.message || "Не удалось открыть проверку.");
    });
  }, [task.id, task.version, timezone]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      const next = conflictToken(caught);
      if (next) setToken(next);
      setError(errorText(caught));
      if ((caught as ApiError).status === 409 && !locked && !next) {
        try {
          await onChanged();
        } catch {
          /* keep the command error */
        }
      }
    } finally {
      setBusy(false);
    }
  }

  async function resolve(decision: Decision, body: Record<string, unknown>) {
    await run(async () => {
      try {
        await command(
          resolvePath(decision.id),
          "POST",
          body,
          session.csrf_token,
        );
      } catch (caught) {
        if ((caught as ApiError).code === "DEPENDENTS_OPEN")
          setKids((current) => ({ ...current, [decision.id]: true }));
        throw caught;
      }
      clearDraft(decision.id);
      setKids((current) => ({ ...current, [decision.id]: false }));
      await onChanged();
    });
  }

  async function saveSlot(event: FormEvent, overlap = false) {
    event.preventDefault();
    await run(async () => {
      if (!attempt) throw new Error("Нет активной попытки.");
      if (!day || !start || !end) throw new Error("Укажите дату и время.");
      const bounds = localBounds(day, start, end, timezone);

      const extra = overlap
        ? { allow_overlap: true, conflict_token: token }
        : {};
      if (interval) {
        await command(
          "/calendar/intervals/" + interval.id,
          "PATCH",
          {
            expected_version: task.version,
            expected_interval_version: interval.version,
            patch: { ...bounds, timezone },
            ...extra,
          },
          session.csrf_token,
        );
      } else {
        await command(
          "/calendar/intervals",
          "POST",
          {
            participant_id: session.user_id,
            kind: "review",
            task_id: task.id,
            attempt_id: attempt.id,
            expected_version: task.version,
            timezone,
            ...bounds,
            ...(attempt.state === "review" && attempt.current_result_version_id
              ? { result_version_id: attempt.current_result_version_id }
              : {}),
            ...extra,
          },
          session.csrf_token,
        );
      }
      dirty.current = false;
      setToken("");
      await onChanged();
    });
  }

  async function releaseSlot(slot = interval) {
    if (!slot) return;
    await run(async () => {
      await command(
        "/calendar/intervals/" + slot.id + "/release",
        "POST",
        {
          expected_version: task.version,
          expected_interval_version: slot.version,
        },
        session.csrf_token,
      );
      dirty.current = false;
      await onChanged();
    });
  }

  async function bindSlot() {
    if (!interval || !attempt) return;
    await run(async () => {
      await command(
        "/calendar/intervals/" + interval.id + "/bind_review",
        "POST",
        {
          expected_version: task.version,
          expected_interval_version: interval.version,
          attempt_id: attempt.id,
          result_version_id:
            attempt.state === "review"
              ? attempt.current_result_version_id
              : null,
        },
        session.csrf_token,
      );
      await onChanged();
    });
  }

  const shown = results.find((item) => item.id === picked) ?? null;
  const review = decisions.find(
    (item) => item.kind === "review" && item.status === "open",
  );
  const questions = decisions.filter(
    (item) => item.kind === "question" && item.status === "open",
  );
  const moves = decisions.filter((item) => item.kind === "reschedule");
  const currentId = attempt?.current_result_version_id ?? null;
  const stalePick = Boolean(picked && currentId && picked !== currentId);

  if (
    !attempt &&
    !decisions.length &&
    !interval &&
    !otherSlots.length &&
    !error
  )
    return null;
  const previous = decisions.filter((d) => d.response);
  return (
    <section className="rv-panel project-block" aria-labelledby="review-title">
      <h3 id="review-title">Проверка и вопросы</h3>
      {!attempt && <p className="muted">Активной попытки нет.</p>}
      {results.length > 0 && (
        <div className="rv-versions">
          <strong>Версии результата</strong>
          {results.map((item) => (
            <button
              type="button"
              key={item.id}
              className={item.id === picked ? "" : "secondary"}
              aria-pressed={item.id === picked}
              onClick={() => setPicked(item.id)}
            >
              Версия {item.number}
              {item.id === currentId ? " · текущая" : ""}
            </button>
          ))}
          {stalePick && (
            <p className="notice" role="status">
              Открыта прежняя версия. Актуальная сдача уже другая.
              <button
                type="button"
                className="secondary"
                onClick={() => setPicked(currentId)}
              >
                Показать актуальную версию
              </button>
            </p>
          )}
          {shown && shown.id !== review?.result_version_id && (
            <MarkdownView source={shown.body_md} />
          )}
        </div>
      )}
      {review && shown && shown.id === review.result_version_id && (
        <DecisionActions
          decision={review}
          result={shown}
          taskVersion={task.version}
          draft={draftOf(review.id)}
          stale={isStale(review, draftOf(review.id)) || stalePick}
          busy={busy}
          zone={timezone}
          kids={Boolean(kids[review.id])}
          onDraft={(next) =>
            setDrafts((current) => ({ ...current, [review.id]: next }))
          }
          onShowCurrent={() => {
            const stored = draftOf(review.id);
            stored.pinStatus = review.status;
            stored.pinResult = review.result_version_id ?? "";
            saveDraft(review.id, stored);
            setPicked(review.result_version_id);
            setDrafts((current) => ({ ...current, [review.id]: stored }));
          }}
          onResolve={(body) => resolve(review, body)}
        />
      )}
      {previous.length > 0 && (
        <details>
          <summary>Предыдущие решения · {previous.length}</summary>
          {previous.map((d) => (
            <div key={d.id} className="rv-body">
              <strong>
                {d.kind === "review"
                  ? "Проверка результата"
                  : d.kind === "question"
                    ? "Вопрос"
                    : "Перенос"}{" "}
                ·{" "}
                {
                  {
                    answered: "Ответ получен",
                    accepted: "Принято",
                    rejected: "Отклонено",
                    rework: "На доработку",
                    cancelled: "Отменено",
                    open: "Открыто",
                  }[d.status]
                }
              </strong>
              {d.text_md && <MarkdownView source={d.text_md} />}
              {d.response?.option_id && (
                <p>
                  {
                    d.options?.find((o) => o.id === d.response?.option_id)
                      ?.label
                  }
                </p>
              )}
              {d.response?.text_md && (
                <MarkdownView source={d.response.text_md} />
              )}
              {d.response?.reason && <p>{d.response.reason}</p>}
            </div>
          ))}
        </details>
      )}
      {questions.map((decision) => (
        <article className="rv-row" key={decision.id}>
          <p className="rv-body">
            {decision.blocking ? "Блокирующий вопрос" : "Уточнение"} · Открыт
          </p>
          <DecisionActions
            decision={decision}
            result={null}
            taskVersion={task.version}
            draft={draftOf(decision.id)}
            stale={isStale(decision, draftOf(decision.id))}
            busy={busy}
            zone={timezone}
            kids={false}
            onDraft={(next) =>
              setDrafts((current) => ({ ...current, [decision.id]: next }))
            }
            onShowCurrent={() => undefined}
            onResolve={(body) => resolve(decision, body)}
          />
        </article>
      ))}
      {moves
        .filter((item) => item.status === "open")
        .map((decision) => (
          <DecisionActions
            key={decision.id}
            decision={decision}
            result={null}
            taskVersion={task.version}
            draft={draftOf(decision.id)}
            stale={isStale(decision, draftOf(decision.id))}
            busy={busy}
            zone={timezone}
            kids={false}
            onDraft={(next) =>
              setDrafts((current) => ({ ...current, [decision.id]: next }))
            }
            onShowCurrent={() => undefined}
            onResolve={(body) => resolve(decision, body)}
          />
        ))}
      {otherSlots.map((slot) => (
        <div className="rv-body" key={slot.id}>
          <span>
            {slot.review_binding_state === "finished"
              ? "Проверка завершена"
              : "Предыдущий резерв"}{" "}
            · {rangeText(slot.start_at, slot.end_at, timezone)}
          </span>
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={() => void releaseSlot(slot)}
          >
            Освободить резерв
          </button>
        </div>
      ))}
      {!attempt && interval && (
        <button
          type="button"
          disabled={busy}
          onClick={() => void releaseSlot()}
        >
          Освободить резерв
        </button>
      )}
      {attempt && (
        <form className="rv-body" onSubmit={(event) => void saveSlot(event)}>
          <strong>Резерв проверки</strong>
          {interval ? (
            <p className="muted">
              {rangeText(interval.start_at, interval.end_at, timezone)}
              {interval.review_binding_state
                ? " · " +
                  (interval.review_binding_state === "bound"
                    ? "привязан к версии"
                    : interval.review_binding_state === "provisional"
                      ? "предварительный"
                      : "нужно подтверждение")
                : ""}
            </p>
          ) : (
            <p className="muted">
              {task.status === "review"
                ? "Результат на проверке, резерв не задан."
                : "Результат ещё не готов. Резерв можно задать заранее."}
            </p>
          )}
          {interval?.review_binding_state === "needs_confirmation" && (
            <p className="notice">
              Версия или попытка сменилась. Подтвердите привязку резерва.
            </p>
          )}
          <div className="rv-grid">
            <label>
              Дата
              <input
                type="date"
                required
                value={day}
                disabled={busy}
                onChange={(event) => {
                  dirty.current = true;
                  setDay(event.target.value);
                }}
              />
            </label>
            <label>
              Начало
              <input
                type="time"
                required
                value={start}
                disabled={busy}
                onChange={(event) => {
                  dirty.current = true;
                  setStart(event.target.value);
                }}
              />
            </label>
            <label>
              Конец
              <input
                type="time"
                required
                value={end}
                disabled={busy}
                onChange={(event) => {
                  dirty.current = true;
                  setEnd(event.target.value);
                }}
              />
            </label>
          </div>
          <div className="rv-actions">
            <button disabled={busy}>
              {interval ? "Перенести проверку" : "Зарезервировать проверку"}
            </button>
            {token && (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={(event) => void saveSlot(event, true)}
              >
                Занять несмотря на пересечение
              </button>
            )}
            {interval && (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => void releaseSlot()}
              >
                Освободить резерв
              </button>
            )}
            {interval?.review_binding_state === "needs_confirmation" && (
              <button
                type="button"
                disabled={busy}
                onClick={() => void bindSlot()}
              >
                Привязать резерв
              </button>
            )}
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="rv-error">
          {error}
        </p>
      )}
    </section>
  );
}
