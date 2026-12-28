import { useEffect, useRef, useState } from "react";
import { command } from "./api";
import { isHttpUrl, MarkdownView } from "./markdown";
import {
  KIND_LABEL,
  clearDraft,
  dueText,
  emptyDraft,
  errorText,
  loadDecision,
  loadResult,
  isStale,
  loadAttention,
  loadDraft,
  reasonText,
  resolvePath,
  saveDraft,
  waitText,
  rangeText,
  type Decision,
  type DecisionDraft,
  type AttentionItem,
  type ResultVersion,
} from "./review";
import "./review.css";
import { formatStamp } from "./time";
import type { ApiError, Project, Session } from "./types";

export function DecisionActions({
  decision,
  preview,
  result,
  taskVersion,
  draft,
  stale,
  busy,
  zone,
  kids,
  onDraft,
  onShowCurrent,
  onResolve,
}: {
  decision: Decision;
  preview?: string | null;
  result: ResultVersion | null;
  taskVersion: number;
  draft: DecisionDraft;
  stale: boolean;
  busy: boolean;
  zone: string;
  kids: boolean;
  onDraft: (draft: DecisionDraft) => void;
  onShowCurrent: () => void;
  onResolve: (body: Record<string, unknown>) => Promise<void>;
}) {
  const closed = decision.status !== "open";
  const options = decision.options ?? [];
  const locked =
    busy ||
    closed ||
    stale ||
    !taskVersion ||
    (decision.kind === "review" &&
      (!result || result.id !== decision.result_version_id));
  function patch(part: Partial<DecisionDraft>) {
    const next = { ...draft, ...part };
    onDraft(next);
    saveDraft(decision.id, next);
  }
  async function send(outcome: string, extra: Record<string, unknown> = {}) {
    if (locked) return;
    const body: Record<string, unknown> = {
      expected_version: taskVersion,
      attempt_id: decision.attempt_id,
      outcome,
      ...extra,
    };
    if (decision.kind === "review")
      body.result_version_id = draft.pinResult || decision.result_version_id;
    if (decision.kind === "reschedule" && outcome === "accept") {
      if (!decision.proposal) return;
      body.expected_interval_version = decision.proposal.interval_version;
    }
    await onResolve(body);
  }
  return (
    <div className="rv-body">
      {stale && (
        <p className="notice" role="status">
          Запрос изменился. Черновик сохранён.
          {decision.kind === "review" && (
            <button type="button" className="secondary" onClick={onShowCurrent}>
              Показать актуальную версию
            </button>
          )}
        </p>
      )}
      {closed && (
        <p className="notice">Этот запрос уже закрыт. Черновик сохранён.</p>
      )}
      {decision.kind === "question" && (
        <>
          {decision.text_md &&
            (decision.text_md !== preview ||
              /[`*_[#>]/.test(decision.text_md)) && (
              <MarkdownView source={decision.text_md} />
            )}
          {options.length > 0 && (
            <fieldset disabled={locked}>
              <legend>Вариант ответа</legend>
              {draft.option_id && (
                <button
                  type="button"
                  className="link"
                  onClick={() => patch({ option_id: "" })}
                >
                  Снять выбор
                </button>
              )}
              {options.map((option) => (
                <label className="inline rv-choice" key={option.id}>
                  <input
                    type="radio"
                    name={"opt-" + decision.id}
                    checked={draft.option_id === option.id}
                    onChange={() => patch({ option_id: option.id })}
                  />
                  {option.label}
                </label>
              ))}
            </fieldset>
          )}
          <label>
            Ответ
            <textarea
              rows={3}
              value={draft.text}
              disabled={locked}
              onChange={(event) => patch({ text: event.target.value })}
            />
          </label>
          <label>
            Причина отмены
            <input
              value={draft.reason}
              disabled={locked}
              onChange={(event) => patch({ reason: event.target.value })}
            />
          </label>
          <div className="rv-actions">
            <button
              type="button"
              disabled={locked || (!draft.text.trim() && !draft.option_id)}
              onClick={() =>
                void send("answer", {
                  ...(draft.text.trim() ? { text_md: draft.text.trim() } : {}),
                  ...(draft.option_id ? { option_id: draft.option_id } : {}),
                })
              }
            >
              Ответить
            </button>
            <button
              type="button"
              className="secondary"
              disabled={locked || !draft.reason.trim()}
              onClick={() =>
                void send("cancel", { reason: draft.reason.trim() })
              }
            >
              Отменить вопрос
            </button>
          </div>
        </>
      )}
      {decision.kind === "review" && (
        <>
          {result ? (
            <>
              <p>
                Версия {result.number}
                {result.created_at
                  ? " · " + formatStamp(result.created_at)
                  : ""}
              </p>
              <MarkdownView source={result.body_md} />
              <div className="rv-links">
                {(result.links ?? []).map((link) =>
                  isHttpUrl(link.url) ? (
                    <a
                      key={link.url}
                      href={link.url}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {link.label || link.url}
                    </a>
                  ) : (
                    <span key={link.url}>{link.label || link.url}</span>
                  ),
                )}
              </div>
            </>
          ) : (
            <p className="muted">Версия результата недоступна.</p>
          )}
          <label>
            Замечание или мотив
            <textarea
              rows={3}
              value={draft.text}
              disabled={locked}
              onChange={(event) => patch({ text: event.target.value })}
            />
          </label>
          {kids && (
            <div className="rv-actions">
              <button
                type="button"
                className="secondary"
                disabled={locked}
                onClick={() =>
                  void send("accept", { active_children_policy: "leave_open" })
                }
              >
                Оставить родителя открытым
              </button>
              <button
                type="button"
                disabled={locked}
                onClick={() =>
                  void send("accept", {
                    active_children_policy: "complete_parent_only",
                  })
                }
              >
                Завершить только родителя
              </button>
            </div>
          )}
          <div className="rv-actions">
            <button
              type="button"
              disabled={locked}
              onClick={() => void send("accept")}
            >
              Принять версию {result?.number ?? ""}
            </button>
            <button
              type="button"
              className="secondary"
              disabled={locked || !draft.text.trim()}
              onClick={() =>
                void send("rework", { text_md: draft.text.trim() })
              }
            >
              Вернуть на доработку
            </button>
            <button
              type="button"
              className="secondary"
              disabled={locked || !draft.text.trim()}
              onClick={() => void send("reject", { reason: draft.text.trim() })}
            >
              Отклонить
            </button>
          </div>
        </>
      )}
      {decision.kind === "reschedule" && decision.proposal && (
        <>
          <p>
            Сейчас{" "}
            {rangeText(
              decision.proposal.original.start_at,
              decision.proposal.original.end_at,
              zone,
            )}
          </p>
          <p>
            Предложено{" "}
            {rangeText(
              decision.proposal.proposed.start_at,
              decision.proposal.proposed.end_at,
              decision.proposal.proposed.timezone || zone,
            )}
          </p>
          <p className="muted">{decision.proposal.reason}</p>
          <label>
            Причина отклонения
            <input
              value={draft.reason}
              disabled={locked}
              onChange={(event) => patch({ reason: event.target.value })}
            />
          </label>
          <div className="rv-actions">
            <button
              type="button"
              disabled={locked}
              onClick={() => void send("accept")}
            >
              Принять перенос
            </button>
            <button
              type="button"
              className="secondary"
              disabled={locked}
              onClick={() =>
                void send(
                  "reject",
                  draft.reason.trim() ? { reason: draft.reason.trim() } : {},
                )
              }
            >
              Отклонить
            </button>
          </div>
        </>
      )}
    </div>
  );
}

type Props = {
  projects: Project[];
  session: Session;
  zone: string;
  revision: number;
  onOpen: (id: string) => void;
  onChanged: () => Promise<void>;
};

function InlineDecision({
  row,
  session,
  zone,
  onChanged,
}: { row: AttentionItem } & Pick<Props, "session" | "zone" | "onChanged">) {
  const id = row.decision_id!;
  const [detail, setDetail] = useState<{
    decision: Decision;
    result: ResultVersion | null;
  } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [kids, setKids] = useState(false);
  const [draft, setDraft] = useState(() => loadDraft(id) ?? emptyDraft());
  useEffect(() => {
    let cancelled = false;
    async function read() {
      const decision = await loadDecision(id);
      const result = decision.result_version_id
        ? await loadResult(
            decision.task_id,
            decision.attempt_id,
            decision.result_version_id,
          )
        : null;
      if (cancelled) return;
      setDetail({ decision, result });
      setDraft((old) =>
        old.pinStatus
          ? old
          : {
              ...old,
              pinStatus: decision.status,
              pinResult: decision.result_version_id ?? "",
            },
      );
      setError("");
    }
    void read().catch((e: Error) => {
      if (!cancelled) setError(e.message);
    });
    return () => {
      cancelled = true;
    };
  }, [id, row.task_version]);
  async function resolve(body: Record<string, unknown>) {
    setBusy(true);
    setError("");
    try {
      await command(resolvePath(id), "POST", body, session.csrf_token);
      clearDraft(id);
      setKids(false);
      await onChanged();
    } catch (caught) {
      const err = caught as ApiError;
      setError(errorText(err));
      if (err.code === "DEPENDENTS_OPEN") setKids(true);
      else if (err.status === 409) await onChanged().catch(() => {});
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      {detail && (
        <DecisionActions
          decision={detail.decision}
          preview={row.preview}
          result={detail.result}
          taskVersion={row.task_version}
          draft={draft}
          stale={isStale(detail.decision, draft)}
          busy={busy}
          zone={zone}
          kids={kids}
          onDraft={setDraft}
          onShowCurrent={() => void onChanged()}
          onResolve={resolve}
        />
      )}
      {error && (
        <p className="rv-body rv-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

export function AttentionPanel({
  session,
  projects,
  zone,
  revision,
  onOpen,
  onChanged,
}: Props) {
  const [full, setFull] = useState(false);
  const [rows, setRows] = useState<AttentionItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState("");
  const seq = useRef(0);
  useEffect(() => {
    let cancelled = false;
    async function reload() {
      const n = ++seq.current;
      try {
        const items = await loadAttention();
        if (cancelled || seq.current !== n) return;
        setRows(items);
        if (!items.length) setFull(false);
        setError("");
        setSelected((old) =>
          items.some((i) => i.subject_id === old) ? old : null,
        );
      } catch {
        if (!cancelled && seq.current === n)
          setError("Не удалось обновить список решений.");
      }
    }
    void reload();
    const timer = window.setInterval(reload, 60000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [revision]);
  if (!rows.length && !error) return null;
  return (
    <section
      className={
        "rv-panel attention" + (full ? " full" : selected ? " reading" : "")
      }
      aria-labelledby="attention-title"
    >
      <div className="rv-bar">
        <h2 id="attention-title">Требует моего внимания · {rows.length}</h2>
        <button
          type="button"
          className="link"
          aria-expanded={full}
          onClick={() => setFull(!full)}
        >
          {full ? "К расписанию" : "Весь список"}
        </button>
      </div>
      {error && <p role="status">{error}</p>}
      <div className="rv-list">
        {rows.map((row) => {
          const expanded = selected === row.subject_id;
          return (
            <article className="rv-row" key={row.subject_id}>
              <button
                type="button"
                className="rv-head"
                aria-expanded={expanded}
                onClick={() => setSelected(expanded ? null : row.subject_id)}
              >
                <span className={"rv-tag" + (row.blocking ? " block" : "")}>
                  {KIND_LABEL[row.kind]}
                  {row.blocking ? " · блокирует" : ""}
                </span>
                <span className="rv-title">{row.preview || row.title}</span>
                <span className="rv-meta">
                  {[
                    row.preview ? row.title : "",
                    row.project_id
                      ? projects.find((p) => p.id === row.project_id)?.name
                      : "Входящие",
                    row.agent_name,
                    reasonText(row.reason_code),
                    waitText(row.waiting_since),
                    dueText(row.due, zone),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </button>
              {expanded && (
                <>
                  {row.decision_id && (
                    <InlineDecision
                      row={row}
                      session={session}
                      zone={zone}
                      onChanged={onChanged}
                    />
                  )}
                  {row.task_id && (
                    <div className="rv-body">
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => onOpen(row.task_id!)}
                      >
                        Открыть задачу
                      </button>
                    </div>
                  )}
                </>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
