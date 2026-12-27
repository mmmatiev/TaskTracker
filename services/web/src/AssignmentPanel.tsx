import { useEffect, useState, type FormEvent } from "react";
import {
  api,
  assignPath,
  assignmentPath,
  attemptsPath,
  cancelAttemptPath,
  command,
  loadPages,
} from "./api";
import "./assignment.css";
import { isHttpUrl, MarkdownView } from "./markdown";
import { formatStamp, utf8Bytes } from "./time";
import {
  TASK_PERMISSIONS,
  type Agent,
  type ApiError,
  type Grant,
  type Source,
  type Task,
} from "./types";

type Terms = {
  author_id?: string;
  expected_result_md: string;
  acceptance_criteria: string[];
  restrictions_md: string;
  materials: Source[];
  reviewer_id?: string;
  review_duration_minutes: number | null;
  update_interval_minutes: number | null;
};

type Attempt = {
  id: string;
  assignment_id: string;
  task_id: string;
  agent_id: string;
  state: string;
  sequence_no: number;
  terms: Terms;
  used_project_id: string | null;
  project_context_version: number | null;
  assigned_at: string;
  accepted_at: string | null;
  started_at: string | null;
  last_progress_at: string | null;
  ended_at: string | null;
  progress_percent: number | null;
  progress_md: string | null;
  stop_reason: string | null;
  current_result_version_id: string | null;
};

type Assignment = {
  id: string;
  task_id: string;
  terms: Terms;
  active_attempt_id: string | null;
  active_attempt?: Attempt | null;
  created_at: string;
  updated_at: string;
};

type TransitionResult = {
  task?: Task;
  attempt?: Attempt | null;
};

const ATTEMPT_LABEL: Record<string, string> = {
  assigned: "Назначено",
  accepted: "Принято",
  working: "В работе",
  waiting: "Ждёт ответа",
  paused: "На паузе",
  review: "На проверке",
  rework: "Доработка",
  done: "Выполнено",
  closed: "Закрыта",
};

const LIVE = new Set([
  "assigned",
  "accepted",
  "working",
  "waiting",
  "paused",
  "review",
  "rework",
]);

const PERMISSION_LABEL = Object.fromEntries(TASK_PERMISSIONS);

function asAssignment(value: unknown): Assignment | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Assignment;
  if (typeof row.id !== "string" || typeof row.task_id !== "string")
    return null;
  return row;
}

function liveAttempt(assignment: Assignment | null, attempts: Attempt[]) {
  if (assignment?.active_attempt) return assignment.active_attempt;
  if (assignment) {
    const id = assignment.active_attempt_id;
    return id ? (attempts.find((item) => item.id === id) ?? null) : null;
  }
  return attempts.find((item) => LIVE.has(item.state)) ?? null;
}

function grantHits(grant: Grant, task: Task, permission: string) {
  const personal = !task.project_id;
  if (personal && grant.permission === "read_task") return false;
  if (grant.permission !== permission && grant.permission !== "read_task")
    return false;
  if (grant.scope.type === "task" && grant.scope.id === task.id)
    return grant.permission === permission || grant.permission === "read_task";
  if (
    !personal &&
    grant.scope.type === "project" &&
    grant.scope.id === task.project_id
  )
    return grant.permission === "read_task" || grant.permission === permission;
  return false;
}

function canReadTerms(agent: Agent, task: Task) {
  const relevant = agent.grants.filter((grant) =>
    grantHits(grant, task, "read_terms"),
  );
  if (
    relevant.some(
      (grant) => grant.effect === "deny" && grant.permission === "read_terms",
    )
  )
    return false;
  if (
    relevant.some(
      (grant) => grant.effect === "allow" && grant.permission === "read_terms",
    )
  )
    return true;
  if (
    !relevant.some(
      (grant) => grant.effect === "deny" && grant.permission === "read_task",
    ) &&
    relevant.some(
      (grant) => grant.effect === "allow" && grant.permission === "read_task",
    )
  )
    return true;
  return false;
}

function visibleGrants(agent: Agent, task: Task) {
  return agent.grants.filter(
    (grant) =>
      (grant.scope.type === "task" && grant.scope.id === task.id) ||
      (Boolean(task.project_id) &&
        grant.scope.type === "project" &&
        grant.scope.id === task.project_id),
  );
}

function missingAccessText(details?: Record<string, unknown>) {
  if (!details) return "";
  const raw =
    details.missing ?? details.grants ?? details.permissions ?? details.access;
  const list = Array.isArray(raw) ? raw : Array.isArray(details) ? details : [];
  const labels = list
    .map((item) => {
      if (typeof item === "string")
        return PERMISSION_LABEL[item as keyof typeof PERMISSION_LABEL] ?? item;
      if (item && typeof item === "object" && "permission" in item) {
        const permission = String(
          (item as { permission?: string }).permission ?? "",
        );
        return (
          PERMISSION_LABEL[permission as keyof typeof PERMISSION_LABEL] ??
          permission
        );
      }
      return "";
    })
    .filter(Boolean);
  return labels.length ? " Не хватает: " + labels.join(", ") + "." : "";
}

function criteriaOf(text: string) {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function minutesOf(value: string) {
  const text = value.trim();
  if (!text) return null;
  const number = Number(text);
  if (!Number.isInteger(number) || number < 1) return undefined;
  return number;
}

function staleProgress(attempt: Attempt) {
  const interval = attempt.terms?.update_interval_minutes;
  if (!interval) return false;
  const stamp = attempt.last_progress_at || attempt.assigned_at;
  const at = Date.parse(stamp);
  if (Number.isNaN(at)) return false;
  return Date.now() - at > interval * 60_000;
}

function agentName(agents: Agent[], id: string | null | undefined) {
  if (!id) return "Участник";
  return agents.find((item) => item.id === id)?.name ?? "Участник";
}

export function AssignmentPanel({
  task,
  agents,
  csrf,
  busy,
  writable,
  locked,
  onRetry,
  onChanged,
}: {
  task: Task;
  agents: Agent[];
  csrf?: string;
  busy: boolean;
  writable: boolean;
  locked: boolean;
  onRetry: (retry: () => Promise<unknown>) => void;
  onChanged: () => Promise<void>;
}) {
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [attempts, setAttempts] = useState<Attempt[]>([]);
  const [agentId, setAgentId] = useState("");
  const [expected, setExpected] = useState("");
  const [criteria, setCriteria] = useState("");
  const [restrictions, setRestrictions] = useState("");
  const [materials, setMaterials] = useState<{ url: string; label: string }[]>(
    [],
  );
  const [reviewMinutes, setReviewMinutes] = useState("");
  const [updateMinutes, setUpdateMinutes] = useState("");
  const [reason, setReason] = useState("");
  const [cancelReason, setCancelReason] = useState("");
  const [error, setError] = useState("");
  const [localBusy, setLocalBusy] = useState(false);
  const disabled = busy || localBusy;
  const current = liveAttempt(assignment, attempts);
  const executors = agents.filter(
    (item) => item.role === "executor" && item.state === "active",
  );
  const selected = agents.find((item) => item.id === agentId);
  const canAct =
    writable && task.status !== "done" && task.status !== "cancelled";
  const replacing = Boolean(current);
  const reassigning = Boolean(assignment) || attempts.length > 0;

  function fillTerms(terms: Terms | undefined, links: Source[]) {
    setExpected(terms?.expected_result_md ?? "");
    setCriteria((terms?.acceptance_criteria ?? []).join("\n"));
    setRestrictions(terms?.restrictions_md ?? "");
    const source = terms?.materials?.length ? terms.materials : links;
    setMaterials(
      source.map((item) => ({ url: item.url, label: item.label ?? "" })),
    );
    setReviewMinutes(
      terms?.review_duration_minutes != null
        ? String(terms.review_duration_minutes)
        : "",
    );
    setUpdateMinutes(
      terms?.update_interval_minutes != null
        ? String(terms.update_interval_minutes)
        : "",
    );
  }

  async function fetchState() {
    let next: Assignment | null = null;
    try {
      next = asAssignment(await api<Assignment>(assignmentPath(task.id)));
    } catch (caught) {
      if ((caught as ApiError).status !== 404) throw caught;
    }
    let page: Attempt[] = [];
    try {
      page = await loadPages<Attempt>(attemptsPath(task.id));
    } catch (caught) {
      if ((caught as ApiError).status !== 404) throw caught;
    }
    page.sort(
      (a, b) => b.sequence_no - a.sequence_no || a.id.localeCompare(b.id),
    );
    return { next, page };
  }

  function applyState(
    next: Assignment | null,
    page: Attempt[],
    keepForm = false,
  ) {
    setAssignment(next);
    setAttempts(page);
    if (keepForm) return;
    const live = liveAttempt(next, page);
    setAgentId(live?.agent_id || page[0]?.agent_id || "");
    fillTerms(live?.terms ?? next?.terms, task.links ?? []);
    setReason("");
    setCancelReason("");
  }

  async function load(keepForm = false) {
    const { next, page } = await fetchState();
    applyState(next, page, keepForm);
  }

  useEffect(() => {
    setError("");
  }, [task.id]);

  useEffect(() => {
    let ignore = false;
    void fetchState()
      .then(({ next, page }) => {
        if (!ignore) applyState(next, page);
      })
      .catch((caught: Error) => {
        if (!ignore)
          setError(caught.message || "Не удалось открыть поручение.");
      });
    return () => {
      ignore = true;
    };
  }, [task.id, task.version]);

  async function run(action: () => Promise<void>) {
    setLocalBusy(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      const err = caught as ApiError;
      if (err.retry) onRetry(err.retry);
      if (err.status === 409) {
        try {
          await load(true);
          await onChanged();
        } catch {
          /* keep the command error */
        }
      }
      const extra =
        err.code === "MISSING_ACCESS" ? missingAccessText(err.details) : "";
      const closed =
        err.code === "ATTEMPT_CLOSED"
          ? "Попытка уже закрыта. Данные обновлены."
          : "";
      setError(
        closed || (err.message || "Не удалось выполнить действие.") + extra,
      );
    } finally {
      setLocalBusy(false);
    }
  }

  function termsBody() {
    const expected_result_md = expected.trim();
    const acceptance_criteria = criteriaOf(criteria);
    if (!expected_result_md) throw new Error("Укажите ожидаемый результат.");
    if (!acceptance_criteria.length)
      throw new Error("Укажите критерии готовности.");
    if (utf8Bytes(expected_result_md) > 65536)
      throw new Error("Лимит ожидаемого результата — 64 КиБ.");
    if (utf8Bytes(restrictions) > 65536)
      throw new Error("Лимит ограничений — 64 КиБ.");
    if (materials.length > 50)
      throw new Error("Можно указать не больше 50 материалов.");
    const nextMaterials = materials
      .map((item) => ({
        url: item.url.trim(),
        ...(item.label.trim() ? { label: item.label.trim() } : {}),
      }))
      .filter((item) => item.url);
    if (nextMaterials.some((item) => !isHttpUrl(item.url)))
      throw new Error("Укажите ссылку HTTP или HTTPS.");
    const review_duration_minutes = minutesOf(reviewMinutes);
    const update_interval_minutes = minutesOf(updateMinutes);
    if (review_duration_minutes === undefined)
      throw new Error("Длительность проверки — целое число минут.");
    if (update_interval_minutes === undefined)
      throw new Error("Интервал обновлений — целое число минут.");
    return {
      expected_result_md,
      acceptance_criteria,
      restrictions_md: restrictions.trim(),
      materials: nextMaterials,
      review_duration_minutes,
      update_interval_minutes,
    };
  }

  async function assign(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      if (locked)
        throw new Error("Сохраните изменения карточки перед назначением.");
      if (!agentId) throw new Error("Выберите исполнителя.");
      const agent = agents.find((item) => item.id === agentId);
      if (!agent || agent.role !== "executor")
        throw new Error("Для поручения нужна роль исполнителя.");
      if (agent.state !== "active")
        throw new Error("Исполнитель сейчас недоступен.");
      if (reassigning && !reason.trim())
        throw new Error("Укажите причину переназначения.");
      const body: Record<string, unknown> = {
        expected_version: task.version,
        agent_id: agentId,
        terms: termsBody(),
      };
      if (current) body.previous_attempt_id = current.id;
      if (reassigning) body.reason = reason.trim();
      await command<TransitionResult>(assignPath(task.id), "POST", body, csrf);
      await load();
      await onChanged();
    });
  }

  async function cancel(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      if (!current) throw new Error("Активной попытки нет.");
      if (!cancelReason.trim()) throw new Error("Укажите причину отмены.");
      await command<TransitionResult>(
        cancelAttemptPath(task.id, current.id),
        "POST",
        { expected_version: task.version, reason: cancelReason.trim() },
        csrf,
      );
      await load();
      await onChanged();
    });
  }

  const shownTerms = current?.terms ?? assignment?.terms;

  return (
    <section className="as-panel project-block">
      <h3>Поручение</h3>
      {!assignment && !current && (
        <p className="muted">Задача ещё не поручена исполнителю.</p>
      )}
      {current && (
        <div className="as-attempt">
          <div className="as-row">
            <span className="as-tag">
              {ATTEMPT_LABEL[current.state] ?? current.state}
            </span>
            <span className="as-meta">
              Попытка {current.sequence_no} ·{" "}
              {agentName(agents, current.agent_id)}
            </span>
          </div>
          <p className="as-progress">
            Прогресс ·{" "}
            {current.progress_percent != null
              ? current.progress_percent + " %"
              : "нет оценки"}
            {current.progress_md ? " · " + current.progress_md : ""}
          </p>
          <small>
            Назначена {formatStamp(current.assigned_at)}
            {current.accepted_at
              ? " · принята " + formatStamp(current.accepted_at)
              : ""}
            {current.started_at
              ? " · начало " + formatStamp(current.started_at)
              : ""}
            {current.last_progress_at
              ? " · обновление " + formatStamp(current.last_progress_at)
              : ""}
          </small>
          {staleProgress(current) && (
            <p className="notice">
              Нет свежих данных
              {current.last_progress_at
                ? " · " + formatStamp(current.last_progress_at)
                : ""}
            </p>
          )}
          {current.stop_reason && (
            <p className="muted">Причина · {current.stop_reason}</p>
          )}
        </div>
      )}
      {shownTerms && (
        <div className="as-terms">
          <strong>Условия</strong>
          <MarkdownView source={shownTerms.expected_result_md} />
          {shownTerms.acceptance_criteria?.length ? (
            <ul className="as-criteria">
              {shownTerms.acceptance_criteria.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : null}
          {shownTerms.restrictions_md ? (
            <MarkdownView source={shownTerms.restrictions_md} />
          ) : null}
          <div className="as-materials">
            {(shownTerms.materials ?? []).map((item) =>
              isHttpUrl(item.url) ? (
                <a
                  key={item.url}
                  href={item.url}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {item.label || item.url}
                </a>
              ) : (
                <span key={item.url}>{item.label || item.url}</span>
              ),
            )}
          </div>
          <small>Проверяете вы.</small>
        </div>
      )}
      {canAct && current && (
        <form className="pr-form" onSubmit={(event) => void cancel(event)}>
          <label>
            Причина отмены попытки
            <input
              required
              value={cancelReason}
              disabled={disabled || locked}
              onChange={(event) => setCancelReason(event.target.value)}
            />
          </label>
          <div className="as-actions">
            <button disabled={disabled || locked}>Отменить поручение</button>
          </div>
        </form>
      )}
      {canAct && (
        <form className="pr-form" onSubmit={(event) => void assign(event)}>
          <label>
            Исполнитель
            <select
              required
              value={agentId}
              disabled={disabled || locked}
              onChange={(event) => setAgentId(event.target.value)}
            >
              <option value="">Выберите исполнителя</option>
              {executors.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
              {agentId && !executors.some((item) => item.id === agentId) && (
                <option value={agentId}>{agentName(agents, agentId)}</option>
              )}
            </select>
          </label>
          {executors.length === 0 && (
            <p className="muted">
              Нет активного исполнителя. Создайте агента в разделе «Агенты».
            </p>
          )}
          {selected && (
            <div className="as-terms">
              <small>
                {selected.role === "executor" ? "Исполнитель" : "Наблюдатель"} ·{" "}
                {selected.state === "active" ? "доступ открыт" : selected.state}
              </small>
              {visibleGrants(selected, task).length === 0 ? (
                <p className="muted">Для этой задачи права не заданы.</p>
              ) : (
                visibleGrants(selected, task).map((grant) => (
                  <div
                    className="as-grant"
                    key={grant.permission + grant.scope.type + grant.scope.id}
                  >
                    <span>
                      {PERMISSION_LABEL[
                        grant.permission as keyof typeof PERMISSION_LABEL
                      ] ?? grant.permission}
                    </span>
                    <span>
                      {grant.effect === "allow" ? "Разрешить" : "Запретить"}
                    </span>
                  </div>
                ))
              )}
              {!canReadTerms(selected, task) && (
                <p className="notice">
                  У исполнителя нет права читать условия. Выдайте чтение условий
                  или карточки в разделе «Агенты».
                </p>
              )}
            </div>
          )}
          <label>
            Ожидаемый результат · Markdown
            <textarea
              required
              rows={3}
              value={expected}
              disabled={disabled || locked}
              onChange={(event) => setExpected(event.target.value)}
            />
          </label>
          <label>
            Критерии готовности · по одному в строке
            <textarea
              required
              rows={3}
              value={criteria}
              disabled={disabled || locked}
              onChange={(event) => setCriteria(event.target.value)}
            />
          </label>
          <label>
            Ограничения · Markdown
            <textarea
              rows={2}
              value={restrictions}
              disabled={disabled || locked}
              onChange={(event) => setRestrictions(event.target.value)}
            />
          </label>
          <strong>Материалы</strong>
          {materials.map((item, index) => (
            <div className="pr-line" key={index}>
              <input
                aria-label="Подпись материала"
                placeholder="Подпись"
                value={item.label}
                disabled={disabled || locked}
                onChange={(event) =>
                  setMaterials((currentItems) =>
                    currentItems.map((row, n) =>
                      n === index ? { ...row, label: event.target.value } : row,
                    ),
                  )
                }
              />
              <input
                aria-label="Адрес материала"
                type="url"
                placeholder="https://"
                value={item.url}
                disabled={disabled || locked}
                onChange={(event) =>
                  setMaterials((currentItems) =>
                    currentItems.map((row, n) =>
                      n === index ? { ...row, url: event.target.value } : row,
                    ),
                  )
                }
              />
              <button
                type="button"
                className="secondary as-secondary"
                disabled={disabled || locked}
                onClick={() =>
                  setMaterials((currentItems) =>
                    currentItems.filter((_, n) => n !== index),
                  )
                }
              >
                Убрать
              </button>
            </div>
          ))}
          <button
            type="button"
            className="secondary as-secondary"
            disabled={disabled || locked}
            onClick={() =>
              setMaterials((currentItems) => [
                ...currentItems,
                { url: "", label: "" },
              ])
            }
          >
            Добавить материал
          </button>
          <div className="as-grid">
            <label>
              Проверка, мин
              <input
                inputMode="numeric"
                value={reviewMinutes}
                disabled={disabled || locked}
                onChange={(event) => setReviewMinutes(event.target.value)}
              />
            </label>
            <label>
              Обновления, мин
              <input
                inputMode="numeric"
                value={updateMinutes}
                disabled={disabled || locked}
                onChange={(event) => setUpdateMinutes(event.target.value)}
              />
            </label>
          </div>
          {reassigning && (
            <label>
              Причина переназначения
              <input
                required
                value={reason}
                disabled={disabled || locked}
                onChange={(event) => setReason(event.target.value)}
              />
            </label>
          )}
          {locked && (
            <p className="muted">
              Сохраните изменения карточки перед назначением.
            </p>
          )}
          <div className="as-actions">
            <button disabled={disabled || locked}>
              {replacing || reassigning ? "Переназначить" : "Назначить"}
            </button>
          </div>
        </form>
      )}
      {attempts.length > 0 && (
        <div className="as-history">
          <strong>Попытки</strong>
          {attempts.map((item) => (
            <article key={item.id} className="history-row">
              <small>
                Попытка {item.sequence_no} · {agentName(agents, item.agent_id)}{" "}
                · {ATTEMPT_LABEL[item.state] ?? item.state} ·{" "}
                {formatStamp(item.assigned_at)}
                {item.ended_at
                  ? " · закрыта " + formatStamp(item.ended_at)
                  : ""}
              </small>
              {item.progress_percent != null && (
                <p className="as-progress">
                  Прогресс · {item.progress_percent} %
                  {item.progress_md ? " · " + item.progress_md : ""}
                </p>
              )}
              {item.stop_reason && (
                <p className="muted">Причина · {item.stop_reason}</p>
              )}
            </article>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="error as-error">
          {error}
        </p>
      )}
    </section>
  );
}
