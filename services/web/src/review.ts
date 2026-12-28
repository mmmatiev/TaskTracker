import { api, loadPages, query } from "./api";

import {
  formatDue,
  formatStamp,
  rfc3339ToLocal,
  zonedLocalToRfc3339,
} from "./time";
import type { ApiError, Due, Source } from "./types";

export type Decision = {
  id: string;
  task_id: string;
  attempt_id: string;
  kind: "question" | "review" | "reschedule";
  status: string;
  from_user_id: string;
  to_user_id: string;
  created_at: string;
  due: Due | null;
  blocking: boolean;
  text_md: string | null;
  options: { id: string; label: string }[];
  result_version_id: string | null;
  proposal: {
    interval_id: string;
    interval_version: number;
    original: { start_at: string; end_at: string };
    proposed: { start_at: string; end_at: string; timezone: string };
    task_version: number;
    reason: string;
  } | null;
  response: {
    actor_id: string;
    at: string;
    outcome: string;
    text_md: string | null;
    option_id: string | null;
    reason: string | null;
  } | null;
};

export type ResultVersion = {
  id: string;
  attempt_id: string;
  task_id: string;
  number: number;
  author_id: string;
  created_at: string;
  body_md: string;
  links: Source[];
};

export type AttentionItem = {
  kind: "question" | "result" | "problem" | "reschedule";
  subject_id: string;
  task_id: string | null;
  decision_id: string | null;
  attempt_id: string | null;
  project_id: string | null;
  agent_id: string | null;
  reason_code: string;
  waiting_since: string;
  due: Due | null;
  blocking: boolean;
  title: string;
  preview?: string | null;
  agent_name?: string;
  task_version: number;
};

export type ReviewInterval = {
  id: string;
  version: number;
  kind: string;
  state: string;
  start_at: string;
  end_at: string;
  timezone: string;
  task_id: string | null;
  attempt_id: string | null;
  result_version_id: string | null;
  review_binding_state: string | null;
  pending_attempt_id: string | null;
  pending_result_version_id: string | null;
};

export type AttemptLite = {
  id: string;
  state: string;
  sequence_no: number;
  current_result_version_id: string | null;
  terms?: { review_duration_minutes: number | null };
};

export type DecisionDraft = {
  text: string;
  option_id: string;
  reason: string;
  pinResult: string;
  pinStatus: string;
};

export const KIND_LABEL: Record<AttentionItem["kind"], string> = {
  question: "Вопрос",
  result: "Результат",
  problem: "Проблема",
  reschedule: "Перенос",
};

const REASON: Record<string, string> = {
  question: "",
  reschedule: "",
  result: "",
  cancelled: "Попытка отменена",
  unavailable: "Агент недоступен",
  overdue: "Срок сдачи прошёл",
  stale: "Нет свежих данных",
  stale_update: "Нет свежих данных",
  refused: "Исполнитель отказался",
  declined: "Исполнитель отказался",
  failed: "Исполнитель сообщил об ошибке",
  rejected: "Результат отклонён",
};

export function reasonText(code: string) {
  return REASON[code] ?? code;
}

export function emptyDraft(): DecisionDraft {
  return { text: "", option_id: "", reason: "", pinResult: "", pinStatus: "" };
}

function draftKey(id: string) {
  return "axis.draft.decision." + id;
}

export function loadDraft(id: string): DecisionDraft | null {
  try {
    const raw = sessionStorage.getItem(draftKey(id));
    return raw ? (JSON.parse(raw) as DecisionDraft) : null;
  } catch {
    return null;
  }
}

export function saveDraft(id: string, draft: DecisionDraft) {
  sessionStorage.setItem(draftKey(id), JSON.stringify(draft));
}

export function clearDraft(id: string) {
  sessionStorage.removeItem(draftKey(id));
}

export function resolvePath(id: string) {
  return "/decisions/" + id + "/resolve";
}

export function dueText(due: Due | null, zone: string) {
  return due ? formatDue(due, zone) : "";
}

export function waitText(since: string) {
  return since ? "ждёт с " + formatStamp(since) : "";
}

export function rangeText(start: string, end: string, zone: string) {
  const a = rfc3339ToLocal(start, zone);
  const b = rfc3339ToLocal(end, zone);
  return a.date.split("-").reverse().join(".") + " " + a.time + "–" + b.time;
}

export function errorText(caught: unknown) {
  const err = caught as ApiError;
  if (err.code === "STALE_RESULT")
    return "Версия результата устарела. Показана открытая сдача, черновик сохранён.";
  if (err.code === "DECISION_CLOSED")
    return "Запрос уже закрыт. Черновик сохранён.";
  if (err.code === "SCHEDULE_CONFLICT")
    return "Предложенное время занято. Предложение остаётся открытым.";
  if (err.code === "DEPENDENTS_OPEN")
    return "Есть открытые подзадачи. Выберите, как завершить родителя.";
  if (err.code === "ATTEMPT_CLOSED") return "Попытка уже закрыта.";
  return err.message || "Не удалось выполнить действие.";
}

export function conflictToken(caught: unknown) {
  const err = caught as ApiError;
  if (err.code !== "SCHEDULE_CONFLICT" || !err.details) return "";
  return typeof err.details.conflict_token === "string"
    ? err.details.conflict_token
    : "";
}

export async function loadAttention() {
  const path = "/today?section=attention&limit=100";
  try {
    return await loadPages<AttentionItem>(path);
  } catch (caught) {
    if ((caught as ApiError).code !== "RESET_REQUIRED") throw caught;
    return loadPages<AttentionItem>(path);
  }
}

export async function loadDecision(id: string) {
  return api<Decision>("/decisions/" + id);
}

export async function loadResult(
  taskId: string,
  attemptId: string,
  resultId: string,
) {
  return api<ResultVersion>(
    "/tasks/" + taskId + "/attempts/" + attemptId + "/results/" + resultId,
  );
}

export async function loadTaskDecisions(taskId: string) {
  return loadPages<Decision>(
    query("/decisions", { task_id: taskId, limit: "100" }),
  );
}

export async function loadResults(taskId: string, attemptId: string) {
  return loadPages<ResultVersion>(
    query("/tasks/" + taskId + "/attempts/" + attemptId + "/results", {
      limit: "100",
    }),
  );
}

export function localBounds(
  day: string,
  start: string,
  end: string,
  zone: string,
) {
  const start_at = zonedLocalToRfc3339(day + "T" + start, zone);
  const end_at = zonedLocalToRfc3339(day + "T" + end, zone);
  if (new Date(end_at) <= new Date(start_at))
    throw new Error("Окончание должно быть позже начала.");
  return { start_at, end_at };
}

export function isStale(decision: Decision, draft: DecisionDraft) {
  if (!draft.pinStatus) return false;
  return (
    decision.status !== draft.pinStatus ||
    (decision.result_version_id ?? "") !== draft.pinResult
  );
}
