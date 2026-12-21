import { dueFromDraft, rfc3339ToLocal } from "./time";
import type {
  Due,
  DueDraft,
  Priority,
  Task,
  TaskDraft,
  TaskFilters,
  TaskSummary,
} from "./types";

export const STATUS_LABEL: Record<string, string> = {
  planned: "Запланирована",
  working: "В работе",
  paused: "На паузе",
  blocked: "Заблокирована",
  review: "На проверке",
  done: "Выполнена",
  cancelled: "Отменена",
};

export const PRIORITY_LABEL: Record<string, string> = {
  P1: "P1 · Срочно",
  P2: "P2 · Высокий",
  P3: "P3 · Обычный",
  P4: "P4 · Низкий",
};

export function isClosed(task: { status: string }) {
  return task.status === "done" || task.status === "cancelled";
}

export function isOpen(task: { status: string }) {
  return !isClosed(task);
}

export function emptyDue(zone: string): DueDraft {
  return {
    dueKind: "none",
    dueDate: "",
    dueTime: "",
    dueZone: zone,
  };
}

export function dueDraftFrom(due: Due | null, zone: string): DueDraft {
  if (!due) return emptyDue(zone);
  if (due.kind === "date")
    return {
      dueKind: "date",
      dueDate: due.date,
      dueTime: "",
      dueZone: due.timezone,
    };
  const local = rfc3339ToLocal(due.at, zone);
  return {
    dueKind: "datetime",
    dueDate: local.date,
    dueTime: local.time,
    dueZone: zone,
  };
}

export function draftFromTask(task: Task | null, zone: string): TaskDraft {
  if (!task)
    return {
      title: "",
      description_md: "",
      priority: "P3",
      plan_date: "",
      due: emptyDue(zone),
      available: emptyDue(zone),
      links: [],
      project_id: "",
      section_id: "",
      parent_id: "",
    };
  return {
    baseVersion: task.version,
    title: task.title,
    description_md: task.description_md ?? "",
    priority: (["P1", "P2", "P3", "P4"].includes(task.priority)
      ? task.priority
      : "P3") as Priority,
    plan_date: task.plan_date ?? "",
    due: dueDraftFrom(task.due, zone),
    available: dueDraftFrom(task.available_from, zone),
    links: (task.links ?? []).map((link) => ({
      url: link.url,
      label: link.label ?? "",
    })),
    project_id: task.project_id ?? "",
    section_id: task.section_id ?? "",
    parent_id: task.parent_id ?? "",
  };
}

export function dueValue(draft: DueDraft): Due | null {
  return dueFromDraft(draft);
}

export function sameDueDraft(left: DueDraft, right: DueDraft) {
  return (
    left.dueKind === right.dueKind &&
    left.dueDate === right.dueDate &&
    left.dueTime === right.dueTime &&
    left.dueZone === right.dueZone
  );
}

export function dueForSave(
  original: Due | null,
  draft: DueDraft,
  zone: string,
): Due | null {
  if (sameDueDraft(dueDraftFrom(original, zone), draft)) return original;
  return dueValue(draft);
}

export function dueDay(due: Due | null, zone: string) {
  if (!due) return "";
  if (due.kind === "date") return due.date;
  return rfc3339ToLocal(due.at, zone).date;
}

export function todayIso(zone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const read = (type: string) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${read("year")}-${read("month")}-${read("day")}`;
}

export function matchesDue(
  task: TaskSummary,
  due: string,
  zone: string,
  today: string,
) {
  if (!due) return true;
  const day = dueDay(task.due, zone);
  if (due === "none") return !task.due;
  if (due === "late") return Boolean(day && day < today && isOpen(task));
  if (due === "today") return day === today;
  if (due === "future") return Boolean(day && day > today);
  return true;
}

export function sortTasks(tasks: TaskSummary[], sort: string) {
  const copy = [...tasks];
  copy.sort((a, b) => {
    if (sort === "title")
      return a.title.localeCompare(b.title, "ru") || a.id.localeCompare(b.id);
    if (sort === "due") {
      const left = a.due
        ? a.due.kind === "date"
          ? a.due.date
          : a.due.at
        : "9999";
      const right = b.due
        ? b.due.kind === "date"
          ? b.due.date
          : b.due.at
        : "9999";
      return left.localeCompare(right) || a.id.localeCompare(b.id);
    }
    if (sort === "updated")
      return (
        b.updated_at.localeCompare(a.updated_at) || a.id.localeCompare(b.id)
      );
    const rank = (value: string) =>
      ({ P1: 1, P2: 2, P3: 3, P4: 4 })[value] ?? 9;
    return rank(a.priority) - rank(b.priority) || a.id.localeCompare(b.id);
  });
  return copy;
}

export function applyLocalFilters(
  tasks: TaskSummary[],
  filters: TaskFilters,
  zone: string,
) {
  const today = todayIso(zone);
  return tasks.filter((task) => {
    if (filters.status === "open" && !isOpen(task)) return false;
    if (
      filters.status &&
      filters.status !== "open" &&
      task.status !== filters.status
    )
      return false;
    if (filters.priority && task.priority !== filters.priority) return false;
    if (filters.assignee_id && task.assignee_id !== filters.assignee_id)
      return false;
    if (filters.project_id === "inbox" && task.project_id) return false;
    if (
      filters.project_id &&
      filters.project_id !== "inbox" &&
      task.project_id !== filters.project_id
    )
      return false;
    if (!matchesDue(task, filters.due, zone, today)) return false;
    return true;
  });
}

export type TreeNode = {
  task: TaskSummary;
  children: TreeNode[];
  depth: number;
};

export function buildTree(tasks: TaskSummary[], sort: string): TreeNode[] {
  const ids = new Set(tasks.map((task) => task.id));
  const grouped = new Map<string | null, TaskSummary[]>();
  for (const task of tasks) {
    const parent =
      task.parent_id && ids.has(task.parent_id) ? task.parent_id : null;
    const list = grouped.get(parent) ?? [];
    list.push(task);
    grouped.set(parent, list);
  }
  function branch(parent: string | null, depth: number): TreeNode[] {
    return sortTasks(grouped.get(parent) ?? [], sort).map((task) => ({
      task,
      depth,
      children: branch(task.id, depth + 1),
    }));
  }
  return branch(null, 0);
}

export function flattenTree(
  nodes: TreeNode[],
  collapsed: Set<string>,
): TreeNode[] {
  const rows: TreeNode[] = [];
  function walk(list: TreeNode[]) {
    for (const node of list) {
      rows.push(node);
      if (!collapsed.has(node.task.id)) walk(node.children);
    }
  }
  walk(nodes);
  return rows;
}

export function childProgress(node: TreeNode) {
  let done = 0;
  let total = 0;
  function walk(list: TreeNode[]) {
    for (const child of list) {
      total += 1;
      if (child.task.status === "done") done += 1;
      walk(child.children);
    }
  }
  walk(node.children);
  return { done, total };
}

export function warningText(warnings: unknown) {
  if (!warnings) return [];
  if (typeof warnings === "string") return [warnings];
  if (Array.isArray(warnings))
    return warnings.map((item) =>
      typeof item === "string"
        ? item
        : item && typeof item === "object" && "message" in item
          ? String((item as { message: unknown }).message)
          : JSON.stringify(item),
    );
  if (typeof warnings === "object")
    return Object.values(warnings as Record<string, unknown>).map(String);
  return [String(warnings)];
}

export function dependentsFrom(details?: Record<string, unknown>) {
  if (!details) return [] as TaskSummary[];
  for (const key of [
    "open_children",
    "children",
    "dependents",
    "active_children",
    "tasks",
  ]) {
    const value = details[key];
    if (Array.isArray(value))
      return value.filter((item): item is TaskSummary =>
        Boolean(item && typeof item === "object" && "id" in item),
      );
  }
  return [];
}

export function emptyFilters(): TaskFilters {
  return {
    q: "",
    project_id: "",
    status: "",
    priority: "",
    assignee_id: "",
    due: "",
    sort: "priority",
  };
}

const PROJECT_COLORS = [
  "#7664d9",
  "#28988b",
  "#de8850",
  "#4d8acb",
  "#c367a2",
  "#83a144",
];

export function projectColor(id: string | null) {
  if (!id) return "#8592aa";
  let n = 0;
  for (let i = 0; i < id.length; i++)
    n = (n + id.charCodeAt(i)) % PROJECT_COLORS.length;
  return PROJECT_COLORS[n];
}

export type DayBucket = "overdue" | "planned" | "due" | "carried" | "done";

export function dayBucket(
  task: TaskSummary,
  day: string,
  zone: string,
  today: string,
): DayBucket | null {
  const due = dueDay(task.due, zone);
  const plan = task.plan_date ?? "";
  const onDay = plan === day || due === day;
  if (isClosed(task)) return onDay ? "done" : null;
  if (day === today && due && due < today) return "overdue";
  if (plan === day) return "planned";
  if (due === day) return "due";
  if (day === today && plan && plan < today) return "carried";
  return null;
}
