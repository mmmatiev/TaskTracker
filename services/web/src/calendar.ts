import { rfc3339ToLocal } from "./time";
import type { Task } from "./types";

export const HOUR = 72;

export type IntervalKind = "event" | "block" | "task_plan" | "review";

export type Interval = {
  id: string;
  version: number;
  participant_id: string;
  kind: IntervalKind;
  state: "active" | "released";
  title: string | null;
  description_md: string | null;
  start_at: string;
  end_at: string;
  timezone: string;
  task_id: string | null;
  task_status?: Task["status"];
  task_version?: number;
};

export type TimeRange = { start_at: string; end_at: string };

export type CalendarPage = {
  participant_id: string;
  timezone: string;
  intervals: Interval[];
  day_tasks: {
    id: string;
    title: string;
    status: string;
    priority: string;
    plan_date: string | null;
    version: number;
    assignee_id: string | null;
  }[];
  next_cursor: string | null;
  truncated: boolean;
  as_of: string;
};

export type SlotPage = {
  timezone: string;
  slots?: TimeRange[];
  busy?: TimeRange[];
  next_cursor: string | null;
  truncated: boolean;
  as_of: string;
};

export type Placed = {
  interval: Interval;
  startMin: number;
  endMin: number;
  top: number;
  height: number;
  left: string;
  width: string;
  conflict: boolean;
  short: boolean;
  mini: boolean;
};

export function shiftDay(day: string, delta: number) {
  const [year, month, date] = day.split("-").map(Number);
  const shifted = new Date(Date.UTC(year, month - 1, date + delta, 12));
  return shifted.toISOString().slice(0, 10);
}

export function weekStartDay(day: string, weekStart: number) {
  const [year, month, date] = day.split("-").map(Number);
  const anchor = new Date(Date.UTC(year, month - 1, date, 12));
  const iso = anchor.getUTCDay() || 7;
  return shiftDay(day, -((iso - weekStart + 7) % 7));
}

export function clock(minutes: number) {
  const day = ((minutes % 1440) + 1440) % 1440;
  return `${String(Math.floor(day / 60)).padStart(2, "0")}:${String(day % 60).padStart(2, "0")}`;
}

export function toMinutes(time: string) {
  const match = /^(\d{2}):(\d{2})$/.exec(time);
  if (!match) return 0;
  return Number(match[1]) * 60 + Number(match[2]);
}

export function elapsed(minutes: number) {
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return (
    [hours ? `${hours} ч` : "", rest ? `${rest} мин` : ""]
      .filter(Boolean)
      .join(" ") || "0 мин"
  );
}

export function formatDay(day: string, month: "long" | "short" = "long") {
  const [year, monthIndex, date] = day.split("-").map(Number);
  return new Intl.DateTimeFormat("ru-RU", {
    day: "numeric",
    month,
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, monthIndex - 1, date, 12)));
}

export function weekdayShort(day: string) {
  const [year, month, date] = day.split("-").map(Number);
  return new Intl.DateTimeFormat("ru-RU", {
    weekday: "short",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, date, 12)));
}

export function minutesOnDay(
  startAt: string,
  endAt: string,
  day: string,
  zone: string,
) {
  const start = rfc3339ToLocal(startAt, zone);
  const end = rfc3339ToLocal(endAt, zone);
  if (!start.date || !end.date || start.date > day || end.date < day)
    return null;
  if (end.date === day && end.time === "00:00" && start.date < day) return null;
  const startMin = start.date < day ? 0 : toMinutes(start.time);
  const endMin = end.date > day ? 1440 : toMinutes(end.time);
  if (endMin <= startMin) return null;
  return { startMin, endMin };
}

export function placeDay(
  intervals: Interval[],
  day: string,
  zone: string,
  hourPx = HOUR,
): Placed[] {
  const items = intervals
    .map((interval) => {
      const span = minutesOnDay(interval.start_at, interval.end_at, day, zone);
      return span ? { interval, ...span } : null;
    })
    .filter((item): item is NonNullable<typeof item> => item !== null)
    .sort(
      (left, right) =>
        left.startMin - right.startMin ||
        left.interval.id.localeCompare(right.interval.id),
    );
  const groups: {
    end: number;
    ends: number[];
    events: { item: (typeof items)[number]; index: number }[];
  }[] = [];
  for (const item of items) {
    let group = groups[groups.length - 1];
    if (!group || group.end <= item.startMin) {
      group = { end: 0, ends: [], events: [] };
      groups.push(group);
    }
    let index = group.ends.findIndex((end) => end <= item.startMin);
    if (index < 0) index = group.ends.length;
    group.ends[index] = item.endMin;
    group.end = Math.max(group.end, item.endMin);
    group.events.push({ item, index });
  }
  const placed: Placed[] = [];
  for (const group of groups) {
    const columns = Math.max(1, group.ends.length);
    for (const { item, index } of group.events) {
      const width = 100 / columns;
      const minutes = item.endMin - item.startMin;
      placed.push({
        interval: item.interval,
        startMin: item.startMin,
        endMin: item.endMin,
        top: (item.startMin * hourPx) / 60 + 1,
        height: Math.max(22, (minutes * hourPx) / 60 - 3),
        left: `calc(${index * width}% + 3px)`,
        width: `calc(${width}% - 6px)`,
        conflict: columns > 1,
        short: minutes < 45,
        mini: minutes < 30,
      });
    }
  }
  return placed;
}

export function readPlan(value: unknown): Interval | null {
  if (!value || typeof value !== "object") return null;
  const row = value as Partial<Interval>;
  if (
    row.kind !== "task_plan" ||
    row.state !== "active" ||
    typeof row.id !== "string" ||
    typeof row.version !== "number" ||
    typeof row.start_at !== "string" ||
    typeof row.end_at !== "string"
  )
    return null;
  return row as Interval;
}

export function kindLabel(kind: IntervalKind) {
  if (kind === "event") return "Событие";
  if (kind === "block") return "Блок";
  if (kind === "review") return "Резерв проверки";
  return "Задача";
}

export function rangeLabel(startMin: number, endMin: number) {
  return `${clock(startMin)}–${clock(endMin)}`;
}

export function slotMinutes(slot: TimeRange) {
  const start = new Date(slot.start_at).getTime();
  const end = new Date(slot.end_at).getTime();
  if (Number.isNaN(start) || Number.isNaN(end) || end <= start) return 0;
  return Math.round((end - start) / 60000);
}

export function isOwnTask(
  task: { assignee_id: string | null },
  userId: string,
) {
  return !task.assignee_id || task.assignee_id === userId;
}

export function planOf(task: Task) {
  return readPlan(task.plan_interval);
}
