import type { Settings } from "./types";

export type WorkInterval = {
  weekday: number;
  start_local: string;
  end_local: string;
};

export type PlanningDraft = {
  timezone: string;
  week_start: number;
  work_hours: WorkInterval[];
};

export const WEEKDAYS: [number, string][] = [
  [1, "Понедельник"],
  [2, "Вторник"],
  [3, "Среда"],
  [4, "Четверг"],
  [5, "Пятница"],
  [6, "Суббота"],
  [7, "Воскресенье"],
];

const START = /^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/;
const END = /^(?:(?:[01][0-9]|2[0-3]):[0-5][0-9]|24:00)$/;

type PlanningFields = Settings & {
  week_start?: number;
  work_hours?: WorkInterval[];
};

export function planningDraft(settings: Settings): PlanningDraft {
  const fields = settings as PlanningFields;
  const hours = Array.isArray(fields.work_hours) ? fields.work_hours : [];
  return {
    timezone: settings.timezone || "UTC",
    week_start:
      typeof fields.week_start === "number" &&
      fields.week_start >= 1 &&
      fields.week_start <= 7
        ? fields.week_start
        : 1,
    work_hours: hours.map((item) => ({
      weekday: item.weekday,
      start_local: item.start_local,
      end_local: item.end_local,
    })),
  };
}

export function intervalsForDay(hours: WorkInterval[], weekday: number) {
  return hours
    .map((item, index) => ({ item, index }))
    .filter(({ item }) => item.weekday === weekday);
}

export function validatePlanningDraft(draft: PlanningDraft): string {
  if (!draft.timezone.trim()) return "Укажите часовой пояс IANA.";
  try {
    Intl.DateTimeFormat("en-US", { timeZone: draft.timezone }).format(
      new Date(),
    );
  } catch {
    return "Укажите часовой пояс IANA, например Europe/Moscow.";
  }
  if (
    !Number.isInteger(draft.week_start) ||
    draft.week_start < 1 ||
    draft.week_start > 7
  )
    return "Начало недели — день от понедельника до воскресенья.";
  const byDay = new Map<number, WorkInterval[]>();
  for (const item of draft.work_hours) {
    if (
      !Number.isInteger(item.weekday) ||
      item.weekday < 1 ||
      item.weekday > 7 ||
      !START.test(item.start_local) ||
      !END.test(item.end_local) ||
      item.start_local >= item.end_local
    )
      return "Проверьте интервалы: время в формате ЧЧ:ММ, окончание позже начала, 24:00 только для окончания.";
    const day = byDay.get(item.weekday) ?? [];
    if (
      day.some(
        (prev) =>
          item.start_local < prev.end_local &&
          item.end_local > prev.start_local,
      )
    )
      return "Интервалы одного дня не должны пересекаться.";
    day.push(item);
    byDay.set(item.weekday, day);
  }
  return "";
}

export function settingsPatch(draft: PlanningDraft) {
  return {
    timezone: draft.timezone,
    week_start: draft.week_start,
    work_hours: draft.work_hours.map((item) => ({
      weekday: item.weekday,
      start_local: item.start_local,
      end_local: item.end_local,
    })),
  };
}
