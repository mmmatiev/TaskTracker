import type { ApiError, CommandResult, Page } from "./types";

const messages: Record<string, string> = {
  UNAUTHENTICATED: "Неверный логин или пароль либо срок сессии истёк.",
  SESSION_EXPIRED: "Срок сессии истёк. Войдите снова.",
  FORBIDDEN: "Недостаточно прав для этого действия.",
  CSRF_FAILED: "Сессия устарела. Обновите страницу и повторите.",
  ACCOUNT_SUSPENDED: "Доступ приостановлен.",
  NOT_FOUND: "Объект не найден. Обновите список.",
  RATE_LIMITED: "Слишком много попыток. Попробуйте позже.",
  VALIDATION_ERROR: "Проверьте введённые данные.",
  INVALID_REQUEST: "Проверьте введённые данные.",
  OPERATION_IN_PROGRESS: "Операция ещё выполняется. Обновите данные позже.",
  IDEMPOTENCY_MISMATCH: "Запрос конфликтует с предыдущей операцией.",
  IDEMPOTENCY_EXPIRED: "Срок повтора истёк. Сверьте текущее состояние.",
  VERSION_CONFLICT:
    "Данные изменились. Черновик сохранён, сверьте актуальную версию.",
  INVALID_TRANSITION: "Это действие сейчас недоступно.",
  SECTION_IN_USE: "Раздел ещё используется. Сначала измените связанные записи.",
  DEPENDENTS_OPEN: "Сначала решите, что делать с открытыми подзадачами.",
  CYCLE_DETECTED: "Нельзя создать цикл во вложенности задач.",
  PLAN_RELEASE_REQUIRED: "Сначала освободите связанный план.",
  MISSING_ACCESS: "У исполнителя недостаточно доступа.",
  PAYLOAD_TOO_LARGE: "Слишком большой запрос. Сократите текст.",
  TEMPORARILY_UNAVAILABLE: "Сервис временно недоступен. Попробуйте позже.",
};

function retryableWrite(path: string, method: string) {
  if (method === "GET") return false;
  return (
    path === "/settings" ||
    path.startsWith("/decisions/") ||
    path.startsWith("/calendar/") ||
    path.startsWith("/series/") ||
    path.startsWith("/agents") ||
    path.startsWith("/projects") ||
    path.startsWith("/tasks")
  );
}

export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  csrf?: string,
): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (csrf) headers["X-CSRF-Token"] = csrf;
  if (!["GET", "DELETE"].includes(method) || path.includes("/token"))
    headers["Idempotency-Key"] = crypto.randomUUID();
  if (
    method === "DELETE" &&
    (path.startsWith("/projects") || path.startsWith("/tasks"))
  )
    headers["Idempotency-Key"] = crypto.randomUUID();
  const persist = retryableWrite(path, method);
  const payload = body === undefined ? undefined : JSON.stringify(body);
  let retrySlot = "";
  if (persist) {
    const digest = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(JSON.stringify([csrf, method, path, payload])),
    );
    retrySlot =
      "axis.retry." + btoa(String.fromCharCode(...new Uint8Array(digest)));
    headers["Idempotency-Key"] =
      sessionStorage.getItem(retrySlot) ?? crypto.randomUUID();
    sessionStorage.setItem(retrySlot, headers["Idempotency-Key"]);
  }
  async function send() {
    const response = await fetch("/api/v1" + path, {
      method,
      headers,
      body: payload,
      credentials: "same-origin",
      cache: "no-store",
    });
    if (persist && response.status >= 500)
      throw new Error("Сервис временно недоступен.");
    // A truncated response leaves the command outcome unknown. Retain its key.
    const data: {
      error?: { code?: string; details?: Record<string, unknown> };
      detail?: string;
    } = await response.json();
    if (persist && data.error?.code === "OPERATION_IN_PROGRESS")
      throw new Error("Операция ещё выполняется.");
    if (persist) sessionStorage.removeItem(retrySlot);
    return { response, data: data as T & typeof data };
  }
  let outcome;
  try {
    outcome = await send();
  } catch (error) {
    if (!persist) throw error;
    try {
      outcome = await send();
    } catch {
      const pending: ApiError = new Error(
        "Ответ потерян. Повторите исходную операцию с тем же ключом.",
      );
      pending.retry = async () => {
        const { response, data } = await send();
        if (!response.ok) throw new Error("Проверьте состояние операции.");
        return data;
      };
      throw pending;
    }
  }
  const { response, data } = outcome;
  if (!response.ok) {
    const code =
      typeof data.detail === "string" ? data.detail : data.error?.code;
    const error: ApiError = new Error(
      messages[code ?? ""] ||
        (response.status === 401
          ? "Неверный логин или пароль либо срок сессии истёк."
          : response.status === 409
            ? "Данные изменились. Обновите список и повторите действие."
            : response.status === 422
              ? "Проверьте введённые данные."
              : response.status === 429
                ? "Слишком много попыток. Попробуйте позже."
                : response.status >= 500
                  ? "Сервис временно недоступен. Попробуйте позже."
                  : "Не удалось выполнить запрос. Попробуйте снова."),
    );
    error.status = response.status;
    error.code = code;
    error.details =
      data.error?.details && typeof data.error.details === "object"
        ? data.error.details
        : undefined;
    throw error;
  }
  return data as T;
}

export function commandData<T>(result: CommandResult<T> | T): T {
  if (
    result &&
    typeof result === "object" &&
    "operation_id" in result &&
    "data" in result
  )
    return (result as CommandResult<T>).data;
  return result as T;
}

export async function command<T>(
  path: string,
  method: string,
  body: unknown,
  csrf?: string,
) {
  const result = await api<CommandResult<T> | T>(path, method, body, csrf);
  return commandData(result);
}

export async function loadPage<T>(path: string) {
  const page: Page<T> = await api(path);
  return {
    items: page.items ?? [],
    next_cursor: page.next_cursor ?? null,
    truncated: Boolean(page.truncated),
    as_of: page.as_of ?? "",
  };
}

export async function loadPages<T>(path: string) {
  const all: T[] = [];
  let cursor: string | null = null;
  const seen = new Set<string>();
  do {
    const join = path.includes("?") ? "&" : "?";
    const page: Page<T> = await loadPage<T>(
      cursor ? path + join + "cursor=" + encodeURIComponent(cursor) : path,
    );
    all.push(...page.items);
    cursor = page.next_cursor;
    if (cursor && seen.has(cursor))
      throw new Error("Не удалось загрузить список.");
    if (cursor) seen.add(cursor);
  } while (cursor);
  return all;
}

export function withCursor(path: string, cursor: string) {
  const join = path.includes("?") ? "&" : "?";
  return path + join + "cursor=" + encodeURIComponent(cursor);
}

export function query(
  path: string,
  params: Record<string, string | undefined>,
) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params))
    if (value) search.set(key, value);
  const text = search.toString();
  return text ? path + "?" + text : path;
}

export function assignmentPath(taskId: string) {
  return "/tasks/" + taskId + "/assignment";
}

export function attemptsPath(taskId: string) {
  return query("/tasks/" + taskId + "/attempts", { limit: "100" });
}

export function assignPath(taskId: string) {
  return "/tasks/" + taskId + "/assign";
}

export function cancelAttemptPath(taskId: string, attemptId: string) {
  return "/tasks/" + taskId + "/attempts/" + attemptId + "/cancel";
}

export function calendarQuery(
  participantId: string,
  fromAt: string,
  untilAt: string,
  timezone: string,
  cursor?: string | null,
) {
  return query("/calendar", {
    participant_id: participantId,
    from_at: fromAt,
    until_at: untilAt,
    timezone,
    limit: "100",
    cursor: cursor || undefined,
  });
}
