import type { Task } from "./types";

export type SeriesFrequency = "daily" | "weekly" | "monthly";

export type SeriesRule = {
  frequency: SeriesFrequency;
  weekdays: number[] | null;
  month_day: number | null;
  start_date: string;
  end_date: string | null;
  timezone: string;
};

export type SeriesTemplate = {
  title: string;
  description_md: string | null;
  project_id: string | null;
  section_id: string | null;
  priority: string;
  links: { url: string; label?: string }[];
};

export type Series = {
  id: string;
  version: number;
  template: SeriesTemplate;
  rule: SeriesRule;
  skip_dates: string[];
  materialized_until: string;
  state: "active" | "stopped";
};

export type SeriesPanelProps = {
  task: Task;
  csrf: string;
  zone: string;
  onChanged: () => Promise<void>;
};

export const FREQUENCIES: [string, string][] = [
  ["", "Не повторять"],
  ["daily", "Ежедневно"],
  ["weekly", "Еженедельно"],
  ["monthly", "Ежемесячно"],
];

export const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

export function isoWeekday(day: string) {
  const parsed = new Date(`${day}T12:00:00Z`);
  const value = parsed.getUTCDay();
  return value === 0 ? 7 : value;
}

export function nextDay(day: string) {
  const parsed = new Date(`${day}T12:00:00Z`);
  parsed.setUTCDate(parsed.getUTCDate() + 1);
  return parsed.toISOString().slice(0, 10);
}

export function todayIn(zone: string) {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: zone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

export function frequencyLabel(frequency: string) {
  return FREQUENCIES.find(([key]) => key === frequency && key)?.[1] ?? "";
}

export function firstDate(input: {
  frequency: SeriesFrequency;
  weekdays: number[];
  monthDay: number;
  start: string;
  end: string;
}) {
  if (!input.start) return "";
  const end = input.end || "";
  const cursor = new Date(`${input.start}T12:00:00Z`);
  for (let step = 0; step < 366 * 8; step += 1) {
    const day = cursor.toISOString().slice(0, 10);
    if (cursor.getUTCFullYear() > 9999 || (end && day > end)) return "";
    const matched =
      input.frequency === "daily" ||
      (input.frequency === "weekly" &&
        input.weekdays.includes(isoWeekday(day))) ||
      (input.frequency === "monthly" && cursor.getUTCDate() === input.monthDay);
    if (matched) return day;
    cursor.setUTCDate(cursor.getUTCDate() + 1);
  }
  return "";
}

export function seriesBlocked(task: Task) {
  if (task.series_id) return "";
  if (task.archived_at || task.trashed_at)
    return "Архивную задачу нельзя превратить в серию.";
  if (task.active_attempt_id)
    return "Сначала завершите поручение. Серия не переносит попытку.";
  if (task.plan_interval)
    return "Начать серию можно без точного времени. Снимите интервал.";
  if (task.status !== "planned")
    return "Серия начинается с запланированной личной задачи.";
  return "";
}
