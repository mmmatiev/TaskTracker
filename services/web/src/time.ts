import type { Due } from "./types";

export function utf8Bytes(text: string) {
  return new TextEncoder().encode(text).length;
}

export function defaultTimeZone(preferred?: string) {
  if (preferred && isTimeZone(preferred)) return preferred;
  const local = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return local && isTimeZone(local) ? local : "UTC";
}

export function isTimeZone(value: string) {
  try {
    Intl.DateTimeFormat("en-US", { timeZone: value }).format(new Date());
    return true;
  } catch {
    return false;
  }
}

export function timeZones(preferred?: string) {
  const zones =
    typeof Intl.supportedValuesOf === "function"
      ? Intl.supportedValuesOf("timeZone")
      : ["UTC", "Europe/Moscow", "Europe/Kaliningrad", "Asia/Yekaterinburg"];
  const extra = preferred && !zones.includes(preferred) ? [preferred] : [];
  return [...extra, ...zones];
}

function pad(value: number) {
  return String(value).padStart(2, "0");
}

function zonedParts(ms: number, timeZone: string) {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(ms));
  const read = (type: string) =>
    Number(parts.find((part) => part.type === type)?.value);
  return {
    year: read("year"),
    month: read("month"),
    day: read("day"),
    hour: read("hour"),
    minute: read("minute"),
    second: read("second"),
  };
}

export function zonedLocalToRfc3339(local: string, timeZone: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(local);
  if (!match || !isTimeZone(timeZone))
    throw new Error("Укажите дату, время и часовой пояс IANA.");
  const wall = Date.UTC(
    Number(match[1]),
    Number(match[2]) - 1,
    Number(match[3]),
    Number(match[4]),
    Number(match[5]),
    0,
  );
  let instant = wall;
  for (let i = 0; i < 4; i += 1) {
    const shown = zonedParts(instant, timeZone);
    const shownWall = Date.UTC(
      shown.year,
      shown.month - 1,
      shown.day,
      shown.hour,
      shown.minute,
      shown.second,
    );
    instant += wall - shownWall;
  }
  const shown = zonedParts(instant, timeZone);
  if (
    shown.year !== Number(match[1]) ||
    shown.month !== Number(match[2]) ||
    shown.day !== Number(match[3]) ||
    shown.hour !== Number(match[4]) ||
    shown.minute !== Number(match[5])
  )
    throw new Error("Это местное время недоступно в выбранном поясе.");
  const offsetMin = Math.round(
    (Date.UTC(
      shown.year,
      shown.month - 1,
      shown.day,
      shown.hour,
      shown.minute,
      shown.second,
    ) -
      instant) /
      60000,
  );
  const sign = offsetMin >= 0 ? "+" : "-";
  const abs = Math.abs(offsetMin);
  return `${match[1]}-${match[2]}-${match[3]}T${match[4]}:${match[5]}:00${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

export function rfc3339ToLocal(at: string, timeZone: string) {
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return { date: "", time: "" };
  const parts = zonedParts(date.getTime(), timeZone);
  return {
    date: `${parts.year}-${pad(parts.month)}-${pad(parts.day)}`,
    time: `${pad(parts.hour)}:${pad(parts.minute)}`,
  };
}

export function formatDay(iso: string, full = false) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  const date = new Date(iso + "T12:00:00");
  if (Number.isNaN(date.getTime())) return iso;
  return date
    .toLocaleDateString("ru-RU", {
      weekday: full ? "short" : undefined,
      day: "numeric",
      month: full ? "long" : "short",
    })
    .replace(".", "");
}

export function shiftIso(iso: string, delta: number) {
  const [year, month, day] = iso.split("-").map(Number);
  if (!year || !month || !day) return iso;
  const date = new Date(Date.UTC(year, month - 1, day + delta));
  return date.toISOString().slice(0, 10);
}

export function formatDue(due: Due | null, fallbackZone: string) {
  if (!due) return "";
  if (due.kind === "date")
    return `${due.date.split("-").reverse().join(".")} · ${due.timezone}`;
  return new Date(due.at).toLocaleString("ru-RU", {
    timeZone: fallbackZone,
    dateStyle: "short",
    timeStyle: "short",
  });
}

export function formatStamp(value: string) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("ru-RU");
}

export function dueFromDraft(draft: {
  dueKind: "none" | "date" | "datetime";
  dueDate: string;
  dueTime: string;
  dueZone: string;
}): Due | null {
  if (draft.dueKind === "none") return null;
  if (!isTimeZone(draft.dueZone))
    throw new Error("Укажите часовой пояс IANA, например Europe/Moscow.");
  if (draft.dueKind === "date") {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(draft.dueDate))
      throw new Error("Укажите дату срока.");
    return { kind: "date", date: draft.dueDate, timezone: draft.dueZone };
  }
  if (!draft.dueDate || !draft.dueTime)
    throw new Error("Укажите дату и точное время срока.");
  return {
    kind: "datetime",
    at: zonedLocalToRfc3339(`${draft.dueDate}T${draft.dueTime}`, draft.dueZone),
  };
}
