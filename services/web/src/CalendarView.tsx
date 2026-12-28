import { trapTab } from "./Modal";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
} from "react";
import { api, calendarQuery, command, query } from "./api";
import "./calendar.css";
import {
  HOUR,
  clock,
  elapsed,
  formatDay,
  kindLabel,
  minutesOnDay,
  placeDay,
  rangeLabel,
  readPlan,
  shiftDay,
  slotMinutes,
  toMinutes,
  weekStartDay,
  weekdayShort,
  type CalendarPage,
  type Interval,
  type SlotPage,
  type TimeRange,
} from "./calendar";
import { todayIso } from "./task";
import {
  defaultTimeZone,
  isTimeZone,
  rfc3339ToLocal,
  zonedLocalToRfc3339,
} from "./time";
import type { Agent, ApiError, Session, Settings, Task } from "./types";

export type CalendarViewProps = {
  onToggleTask: (
    task: Pick<Task, "id" | "version" | "status" | "title">,
  ) => void;
  agents: Agent[];
  session: Session;
  settings: Settings;
  day: string;
  onDay: (day: string) => void;
  onOpen: (id: string) => void;
  onChanged: () => Promise<void>;
  revision: number;
  planningTask?: Task | null;
  onPlanned: () => void;
};

type EditorState = {
  mode: "create" | "edit";
  kind: "event" | "block" | "task_plan";
  intervalId?: string;
  intervalVersion?: number;
  taskId?: string;
  taskVersion?: number;
  title: string;
  description: string;
  startDate: string;
  startTime: string;
  endDate: string;
  endTime: string;
  released: boolean;
};

type DayTask = CalendarPage["day_tasks"][number] & { due?: Task["due"] };
type LanePage = {
  intervals: Interval[];
  dayTasks: DayTask[];
  cursor: string | null;
};
type MenuState = {
  day: string;
  minutes: number;
  duration: number;
  participantId: string;
};
type ConfirmState = {
  token: string;
  conflicts: Interval[];
  warnings: { code?: string }[];
  retry: (token: string) => Promise<void>;
};

function zoneOf(settings: Settings) {
  const zone = (settings as Settings & { timezone?: string }).timezone;
  return zone && isTimeZone(zone) ? zone : defaultTimeZone();
}

function weekStartOf(settings: Settings) {
  const value = (settings as Settings & { week_start?: number }).week_start;
  return value && value >= 1 && value <= 7 ? value : 1;
}

function message(error: unknown) {
  return error instanceof Error
    ? error.message
    : "Не удалось выполнить запрос.";
}

function readConflict(error: unknown) {
  if (!(error instanceof Error)) return null;
  const apiError = error as ApiError;
  if (apiError.code !== "SCHEDULE_CONFLICT" || !apiError.details) return null;
  const token = apiError.details.conflict_token;
  if (typeof token !== "string") return null;
  const conflicts = Array.isArray(apiError.details.conflicts)
    ? (apiError.details.conflicts as Interval[])
    : [];
  const warnings = Array.isArray(apiError.details.warnings)
    ? (apiError.details.warnings as { code?: string }[])
    : [];
  return { token, conflicts, warnings };
}

function warningText(code?: string) {
  if (code === "after_due") return "Интервал позже срока задачи.";
  if (code === "before_available") return "Интервал раньше даты доступности.";
  return "";
}

function bounds(
  day: string,
  startTime: string,
  endDate: string,
  endTime: string,
  zone: string,
) {
  const start = zonedLocalToRfc3339(`${day}T${startTime}`, zone);
  const end = zonedLocalToRfc3339(`${endDate}T${endTime}`, zone);
  if (new Date(end) <= new Date(start))
    throw new Error("Окончание должно быть позже начала.");
  return { start, end };
}

function endFrom(day: string, minutes: number, duration: number) {
  const total = minutes + duration;
  return {
    day: shiftDay(day, Math.floor(total / 1440)),
    time: clock(total),
  };
}

export function CalendarView({
  agents: allAgents,
  session,
  settings,
  day,
  onDay,
  onOpen,
  onChanged,
  revision,
  planningTask,
  onPlanned,
  onToggleTask,
}: CalendarViewProps) {
  const zone = zoneOf(settings);
  const weekStart = weekStartOf(settings);
  const [week, setWeek] = useState(false);
  const [intervals, setIntervals] = useState<Interval[]>([]);
  const [dayTasks, setDayTasks] = useState<DayTask[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [slots, setSlots] = useState<TimeRange[]>([]);
  const [freeLabel, setFreeLabel] = useState("Свободно");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [menu, setMenu] = useState<MenuState | null>(null);
  const [freeOpen, setFreeOpen] = useState(false);
  const [editor, setEditor] = useState<EditorState | null>(null);
  const [confirm, setConfirm] = useState<ConfirmState | null>(null);
  const [preview, setPreview] = useState<{
    id: string;
    minutes: number;
  } | null>(null);
  const [tick, setTick] = useState(0);
  const [planTime, setPlanTime] = useState("09:00");
  const sheet = useRef<HTMLDivElement>(null);
  const editorOpen = Boolean(editor);
  const confirmOpen = Boolean(confirm);
  const agents = useMemo(
    () => allAgents.filter((item) => item.state === "active"),
    [allAgents],
  );
  const [lanes, setLanes] = useState<string[]>([]);
  const [laneData, setLaneData] = useState<Record<string, LanePage>>({});

  const days = useMemo(() => {
    const start = week ? weekStartDay(day, weekStart) : day;
    return Array.from({ length: week ? 7 : 1 }, (_, index) =>
      shiftDay(start, index),
    );
  }, [day, week, weekStart]);
  const today = todayIso(zone);
  const selectedTasks = dayTasks.filter((task) => taskOnDay(task, day, zone));
  const visibleAgents = useMemo(
    () => agents.filter((agent) => lanes.includes(agent.id)).slice(0, 10),
    [agents, lanes],
  );
  const laneCount = week ? days.length : 1 + visibleAgents.length;

  useEffect(() => {
    let cancel = false;
    async function load() {
      setLoading(true);
      setError("");
      const from = zonedLocalToRfc3339(`${days[0]}T00:00`, zone);
      const until = zonedLocalToRfc3339(
        `${shiftDay(days[days.length - 1], 1)}T00:00`,
        zone,
      );
      const page = await api<CalendarPage>(
        calendarQuery(session.user_id, from, until, zone),
      );
      if (cancel) return page;
      setIntervals(page.intervals);
      setDayTasks(page.day_tasks);
      setCursor(page.next_cursor);
      const nextLanes: Record<string, LanePage> = {};
      for (const agent of visibleAgents) {
        const lane = await api<CalendarPage>(
          calendarQuery(agent.id, from, until, zone),
        );
        if (cancel) return page;
        nextLanes[agent.id] = {
          intervals: lane.intervals,
          dayTasks: lane.day_tasks,
          cursor: lane.next_cursor,
        };
      }
      setLaneData(nextLanes);
      const dayStart = zonedLocalToRfc3339(`${day}T00:00`, zone);
      const dayEnd = zonedLocalToRfc3339(`${shiftDay(day, 1)}T00:00`, zone);
      const free = await api<SlotPage>(
        query("/calendar/free", {
          participant_id: session.user_id,
          from_at: dayStart,
          until_at: dayEnd,
          duration_minutes: "15",
          timezone: zone,
          limit: "100",
        }),
      );
      if (cancel) return page;
      const nextSlots = free.slots ?? [];
      setSlots(nextSlots);
      const total = nextSlots.reduce((sum, slot) => sum + slotMinutes(slot), 0);
      setFreeLabel(total ? `Свободно ${elapsed(total)}` : "Свободно 0 мин");
      return page;
    }
    load()
      .catch((reason) => {
        if (!cancel) setError(message(reason));
      })
      .finally(() => {
        if (!cancel) setLoading(false);
      });
    return () => {
      cancel = true;
    };
  }, [day, days, revision, session.user_id, tick, zone, visibleAgents]);

  async function refresh() {
    setTick((value) => value + 1);
    await onChanged();
  }

  async function more(agentId?: string) {
    const lane = agentId ? laneData[agentId] : undefined;
    const next = agentId ? lane?.cursor : cursor;
    if (!next) return;
    setLoading(true);
    try {
      const from = zonedLocalToRfc3339(`${days[0]}T00:00`, zone);
      const until = zonedLocalToRfc3339(
        `${shiftDay(days[days.length - 1], 1)}T00:00`,
        zone,
      );
      let page: CalendarPage;
      try {
        page = await api<CalendarPage>(
          calendarQuery(agentId ?? session.user_id, from, until, zone, next),
        );
        if (agentId && lane) {
          setLaneData((old) =>
            old[agentId] === lane
              ? {
                  ...old,
                  [agentId]: {
                    intervals: mergeById(lane.intervals, page.intervals),
                    dayTasks: mergeById(lane.dayTasks, page.day_tasks),
                    cursor: page.next_cursor,
                  },
                }
              : old,
          );
          return;
        }
      } catch (reason) {
        const apiError = reason as ApiError;
        if (apiError.status !== 410) throw reason;
        setTick((value) => value + 1);
        return;
      }
      setIntervals((current) => mergeById(current, page.intervals));
      setDayTasks((current) => mergeById(current, page.day_tasks));
      setCursor(page.next_cursor);
    } catch (reason) {
      setError(message(reason));
    } finally {
      setLoading(false);
    }
  }

  async function submit(
    path: string,
    method: string,
    body: Record<string, unknown>,
    done: () => Promise<void>,
  ) {
    try {
      await command(path, method, body, session.csrf_token);
    } catch (reason) {
      const conflict = readConflict(reason);
      if (!conflict) throw reason;
      setConfirm({
        ...conflict,
        retry: async (token) => {
          setConfirm(null);
          await submit(
            path,
            method,
            { ...body, allow_overlap: true, conflict_token: token },
            done,
          );
        },
      });
      return;
    }
    setConfirm(null);
    setNotice("Сохранено");
    await done();
  }

  async function placeTask(
    task: { id: string; assignee_id: string | null },
    targetDay: string,
    minutes: number,
    duration: number,
  ) {
    setMenu(null);
    setError("");
    try {
      const ending = endFrom(targetDay, minutes, duration);
      const { start, end } = bounds(
        targetDay,
        clock(minutes),
        ending.day,
        ending.time,
        zone,
      );
      const fresh = await api<Task>(`/tasks/${task.id}`);
      const participant = planParticipant(fresh, session.user_id);
      const existing = readPlan(fresh.plan_interval);
      const finish = async () => {
        if (planningTask?.id === task.id) onPlanned();
        await refresh();
      };
      if (existing) {
        await submit(
          `/calendar/intervals/${existing.id}`,
          "PATCH",
          {
            expected_version: fresh.version,
            expected_interval_version: existing.version,
            patch: { start_at: start, end_at: end, timezone: zone },
          },
          finish,
        );
        return;
      }
      try {
        await submit(
          "/calendar/intervals",
          "POST",
          {
            participant_id: participant,
            kind: "task_plan",
            task_id: fresh.id,
            expected_version: fresh.version,
            start_at: start,
            end_at: end,
            timezone: zone,
          },
          finish,
        );
      } catch (reason) {
        const apiError = reason as ApiError;
        const intervalId = apiError.details?.interval_id;
        if (
          apiError.code !== "INVALID_TRANSITION" ||
          typeof intervalId !== "string"
        )
          throw reason;
        const interval = await api<Interval>(
          `/calendar/intervals/${intervalId}`,
        );
        await submit(
          `/calendar/intervals/${interval.id}`,
          "PATCH",
          {
            expected_version: fresh.version,
            expected_interval_version: interval.version,
            patch: { start_at: start, end_at: end, timezone: zone },
          },
          finish,
        );
      }
    } catch (reason) {
      setError(message(reason));
    }
  }

  function openCreate(kind: "event" | "block", target = menu) {
    const when = target ?? { day, minutes: 9 * 60, duration: 60 };
    const ending = endFrom(when.day, when.minutes, when.duration);
    setMenu(null);
    setFreeOpen(false);
    setEditor({
      mode: "create",
      kind,
      title: "",
      description: "",
      startDate: when.day,
      startTime: clock(when.minutes),
      endDate: ending.day,
      endTime: ending.time,
      released: false,
    });
  }

  function openEditor(interval: Interval) {
    if (interval.kind === "review" && interval.task_id) {
      onOpen(interval.task_id);
      return;
    }
    const zoneName = isTimeZone(interval.timezone) ? interval.timezone : zone;
    const start = rfc3339ToLocal(interval.start_at, zoneName);
    const end = rfc3339ToLocal(interval.end_at, zoneName);
    setEditor({
      mode: "edit",
      kind:
        interval.kind === "block" || interval.kind === "event"
          ? interval.kind
          : "task_plan",
      intervalId: interval.id,
      intervalVersion: interval.version,
      taskId: interval.task_id ?? undefined,
      title: interval.title ?? "",
      description: interval.description_md ?? "",
      startDate: start.date,
      startTime: start.time,
      endDate: end.date,
      endTime:
        end.time === "00:00" && end.date !== start.date ? "00:00" : end.time,
      released: interval.state !== "active",
    });
  }

  async function saveEditor() {
    if (!editor) return;
    setError("");
    try {
      const { start, end } = bounds(
        editor.startDate,
        editor.startTime,
        editor.endDate,
        editor.endTime,
        zone,
      );
      const finish = async () => {
        setEditor(null);
        await refresh();
      };
      if (editor.mode === "create") {
        if (!editor.title.trim()) throw new Error("Укажите название.");
        await submit(
          "/calendar/intervals",
          "POST",
          {
            participant_id: session.user_id,
            kind: editor.kind,
            title: editor.title.trim(),
            description_md: editor.description.trim() || undefined,
            start_at: start,
            end_at: end,
            timezone: zone,
          },
          finish,
        );
        return;
      }
      if (!editor.intervalId || editor.intervalVersion == null)
        throw new Error("Интервал не найден.");
      let taskVersion = editor.taskVersion;
      if (editor.kind === "task_plan" && editor.taskId) {
        const fresh = await api<Task>(`/tasks/${editor.taskId}`);
        taskVersion = fresh.version;
      }
      await submit(
        `/calendar/intervals/${editor.intervalId}`,
        "PATCH",
        editor.kind === "task_plan"
          ? {
              expected_version: taskVersion,
              expected_interval_version: editor.intervalVersion,
              patch: {
                description_md: editor.description.trim() || null,
                start_at: start,
                end_at: end,
                timezone: zone,
              },
            }
          : {
              expected_version: editor.intervalVersion,
              patch: {
                title: editor.title.trim(),
                description_md: editor.description.trim() || null,
                start_at: start,
                end_at: end,
                timezone: zone,
              },
            },
        finish,
      );
    } catch (reason) {
      setError(message(reason));
    }
  }

  async function releaseEditor() {
    if (!editor?.intervalId || editor.intervalVersion == null) return;
    setError("");
    try {
      const finish = async () => {
        setEditor(null);
        setNotice(
          editor.kind === "task_plan" ? "Время освобождено" : "Событие удалено",
        );
        await refresh();
      };
      if (editor.kind === "task_plan" && editor.taskId) {
        const fresh = await api<Task>(`/tasks/${editor.taskId}`);
        await submit(
          `/calendar/intervals/${editor.intervalId}/release`,
          "POST",
          {
            expected_version: fresh.version,
            expected_interval_version: editor.intervalVersion,
            plan_date: editor.startDate,
          },
          finish,
        );
        return;
      }
      await submit(
        `/calendar/intervals/${editor.intervalId}/release`,
        "POST",
        { expected_version: editor.intervalVersion },
        finish,
      );
    } catch (reason) {
      setError(message(reason));
    }
  }

  function toggleTask(interval: Interval) {
    if (!interval.task_id || !interval.task_version || !interval.task_status)
      return;
    onToggleTask({
      id: interval.task_id,
      version: interval.task_version,
      status: interval.task_status,
      title: interval.title || "Задача",
    });
  }

  function openSlot(
    targetDay: string,
    minutes: number,
    participantId = session.user_id,
  ) {
    if (planningTask) {
      if (planParticipant(planningTask, session.user_id) !== participantId) {
        setError("Эта задача назначена другому участнику.");
        return;
      }
      void placeTask(planningTask, targetDay, minutes, 30);
      return;
    }
    setFreeOpen(false);
    setMenu({ day: targetDay, minutes, duration: 30, participantId });
  }

  function onColumnClick(
    targetDay: string,
    event: MouseEvent<HTMLDivElement>,
    participantId = session.user_id,
  ) {
    if ((event.target as HTMLElement).closest(".cal-event")) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const minutes = Math.max(
      0,
      Math.min(1410, Math.floor(((event.clientY - rect.top) / HOUR) * 2) * 30),
    );
    openSlot(targetDay, minutes, participantId);
  }

  function onColumnKey(
    targetDay: string,
    event: KeyboardEvent<HTMLDivElement>,
    participantId = session.user_id,
  ) {
    if (event.target !== event.currentTarget) return;
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    openSlot(targetDay, 9 * 60, participantId);
  }

  function beginResize(
    event: PointerEvent<HTMLButtonElement>,
    interval: Interval,
    startMin: number,
    endMin: number,
  ) {
    if (interval.state !== "active") return;
    event.preventDefault();
    event.stopPropagation();
    const origin = endMin - startMin;
    const startY = event.clientY;
    let next = origin;
    const handle = event.currentTarget;
    handle.setPointerCapture(event.pointerId);
    const move = (ev: Event) => {
      const point = ev as globalThis.PointerEvent;
      const steps = Math.round(((point.clientY - startY) * 4) / HOUR);
      next = Math.min(1440 - startMin, Math.max(15, origin + steps * 15));
      setPreview({ id: interval.id, minutes: next });
    };
    const clear = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", finish);
      handle.removeEventListener("pointercancel", clear);
      setPreview(null);
    };
    const finish = () => {
      const changed = next !== origin;
      clear();
      if (changed) void resize(interval, next);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", finish);
    handle.addEventListener("pointercancel", clear);
  }

  async function resize(interval: Interval, duration: number) {
    const zoneName = isTimeZone(interval.timezone) ? interval.timezone : zone;
    const local = rfc3339ToLocal(interval.start_at, zoneName);
    const ending = endFrom(local.date, toMinutes(local.time), duration);
    setError("");
    try {
      const end = zonedLocalToRfc3339(`${ending.day}T${ending.time}`, zoneName);
      const finish = () => refresh();
      if (interval.kind === "task_plan" && interval.task_id) {
        const fresh = await api<Task>(`/tasks/${interval.task_id}`);
        await submit(
          `/calendar/intervals/${interval.id}`,
          "PATCH",
          {
            expected_version: fresh.version,
            expected_interval_version: interval.version,
            patch: { end_at: end },
          },
          finish,
        );
        return;
      }
      await submit(
        `/calendar/intervals/${interval.id}`,
        "PATCH",
        { expected_version: interval.version, patch: { end_at: end } },
        finish,
      );
    } catch (reason) {
      setError(message(reason));
    }
  }

  useEffect(() => {
    if (!editorOpen && !confirmOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    const root = sheet.current;
    (
      root?.querySelector<HTMLElement>("input, textarea, button") ?? root
    )?.focus();
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        if (confirmOpen) setConfirm(null);
        else setEditor(null);
        return;
      }
      trapTab(event, root);
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [editorOpen, confirmOpen]);

  useEffect(() => {
    if (!menu && !freeOpen) return;
    function onKey(event: globalThis.KeyboardEvent) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      setMenu(null);
      setFreeOpen(false);
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
    };
  }, [menu, freeOpen]);

  const nowLocal = rfc3339ToLocal(new Date().toISOString(), zone);
  const nowMin = toMinutes(nowLocal.time);
  const menuSource =
    menu && menu.participantId !== session.user_id
      ? (laneData[menu.participantId]?.dayTasks ?? [])
      : dayTasks;
  const menuTasks = [...menuSource].sort(
    (left, right) =>
      Number(taskOnDay(right, menu?.day ?? day, zone)) -
      Number(taskOnDay(left, menu?.day ?? day, zone)),
  );

  return (
    <section
      className={"cal-panel" + (week ? " cal-week" : "")}
      aria-label="Расписание"
      style={{
        ["--cal-hour" as string]: `${HOUR}px`,
        ["--cal-count" as string]: String(week ? days.length : laneCount),
      }}
    >
      <div className="cal-bar">
        <button
          type="button"
          className="cal-button cal-arrow"
          aria-label="Назад"
          onClick={() => onDay(shiftDay(day, week ? -7 : -1))}
        >
          ←
        </button>
        <label className="cal-date">
          {week
            ? `${formatDay(days[0], "short")} – ${formatDay(days[6], "short")}`
            : formatDay(day)}
          {week ? null : <span>, {weekdayShort(day)}</span>}
          <input
            type="date"
            aria-label="Выбрать дату"
            value={day}
            onChange={(event) => {
              if (event.target.value) onDay(event.target.value);
            }}
          />
        </label>
        <button
          type="button"
          className="cal-button cal-arrow"
          aria-label="Вперёд"
          onClick={() => onDay(shiftDay(day, week ? 7 : 1))}
        >
          →
        </button>
        <button
          type="button"
          className="cal-button"
          onClick={() => onDay(today)}
        >
          Сегодня
        </button>
        <div className="cal-mode cal-push" role="group" aria-label="Период">
          <button
            type="button"
            aria-pressed={!week}
            onClick={() => setWeek(false)}
          >
            День
          </button>
          <button
            type="button"
            aria-pressed={week}
            onClick={() => setWeek(true)}
          >
            Неделя
          </button>
        </div>
      </div>
      {planningTask ? (
        <div className="cal-banner" role="status">
          <span>
            Выберите время для «<strong>{planningTask.title}</strong>»
          </span>
          <label className="cal-plan-time">
            Время
            <input
              type="time"
              value={planTime}
              onChange={(event) => setPlanTime(event.target.value)}
            />
          </label>
          <button
            type="button"
            className="cal-button"
            disabled={!planTime}
            onClick={() =>
              void placeTask(
                planningTask,
                day,
                toMinutes(planTime.slice(0, 5)),
                30,
              )
            }
          >
            Поставить
          </button>
          <button
            type="button"
            className="cal-button cal-push"
            onClick={onPlanned}
          >
            Отменить
          </button>
        </div>
      ) : null}
      <div className="cal-controls">
        <button
          type="button"
          className="cal-button"
          aria-expanded={freeOpen}
          onClick={() => {
            setMenu(null);
            setFreeOpen((open) => !open);
          }}
        >
          {freeLabel}
        </button>
        <button
          type="button"
          className="cal-button"
          onClick={() => openSlot(day, 9 * 60)}
        >
          Выбрать время
        </button>
        <button
          type="button"
          className="cal-button"
          onClick={() => openCreate("event")}
        >
          Событие
        </button>
        <button
          type="button"
          className="cal-button"
          onClick={() => openCreate("block")}
        >
          Блок
        </button>
        {agents.length ? (
          <details className="cal-people">
            <summary>Дорожки · {visibleAgents.length}</summary>
            <div
              className="cal-lanes"
              role="group"
              aria-label="Дорожки агентов"
            >
              {agents.map((agent) => {
                const on = lanes.includes(agent.id);
                return (
                  <button
                    type="button"
                    key={agent.id}
                    className="cal-button"
                    aria-pressed={on}
                    disabled={!on && visibleAgents.length >= 10}
                    onClick={() =>
                      setLanes((current) =>
                        on
                          ? current.filter((id) => id !== agent.id)
                          : visibleAgents
                              .map((item) => item.id)
                              .concat(agent.id),
                      )
                    }
                  >
                    {agent.name}
                  </button>
                );
              })}
            </div>
          </details>
        ) : null}
        <button
          type="button"
          className="cal-button cal-push"
          onClick={() => setTick((value) => value + 1)}
        >
          Обновить
        </button>
      </div>
      <p className={"cal-status" + (error ? " cal-error" : "")} role="status">
        {loading ? "Загрузка расписания…" : error || notice}
      </p>
      {freeOpen ? (
        <div className="cal-menu" role="menu" aria-label="Свободные окна">
          <div className="cal-caption">{formatDay(day)}</div>
          {slots.length === 0 ? (
            <div className="cal-caption">Всё рабочее время занято</div>
          ) : null}
          {slots.map((slot) => {
            const local = rfc3339ToLocal(slot.start_at, zone);
            const minutes = toMinutes(local.time);
            const duration = Math.min(slotMinutes(slot), 12 * 60);
            return (
              <button
                type="button"
                key={slot.start_at + slot.end_at}
                onClick={() => {
                  setFreeOpen(false);
                  if (planningTask) {
                    void placeTask(
                      planningTask,
                      local.date || day,
                      minutes,
                      Math.min(duration, 60),
                    );
                    return;
                  }
                  setMenu({
                    day: local.date || day,
                    minutes,
                    duration: Math.min(30, duration),
                    participantId: session.user_id,
                  });
                }}
              >
                {rangeLabel(minutes, minutes + duration)}
                <small> {elapsed(duration)}</small>
              </button>
            );
          })}
        </div>
      ) : null}
      {menu ? (
        <div className="cal-menu" role="menu" aria-label="Новый интервал">
          <div className="cal-caption">
            {formatDay(menu.day)} ·{" "}
            {rangeLabel(menu.minutes, menu.minutes + menu.duration)}
          </div>
          {menu.participantId === session.user_id ? (
            <>
              <button type="button" onClick={() => openCreate("event", menu)}>
                Новое событие
              </button>
              <button type="button" onClick={() => openCreate("block", menu)}>
                Новый блок
              </button>
            </>
          ) : (
            <div className="cal-caption">Дорожка исполнителя</div>
          )}
          {menuTasks.length ? (
            <div className="cal-caption">Запланировать задачу</div>
          ) : null}
          {menuTasks.map((task) => (
            <button
              type="button"
              key={task.id}
              onClick={() =>
                void placeTask(task, menu.day, menu.minutes, menu.duration)
              }
            >
              {task.title}
            </button>
          ))}
        </div>
      ) : null}
      <div className="cal-scroll">
        {week ? (
          <>
            <div className="cal-agenda">
              {days.map((item) => (
                <div className="cal-agenda-day" key={item}>
                  <button
                    type="button"
                    className={
                      "cal-head" + (item === day ? " cal-selected" : "")
                    }
                    aria-pressed={item === day}
                    onClick={() => {
                      onDay(item);
                      setWeek(false);
                    }}
                  >
                    {weekdayShort(item)} {formatDay(item, "short")}
                  </button>
                  {placeDay(intervals, item, zone).map((placed) => (
                    <div className="cal-row" key={placed.interval.id}>
                      <button
                        type="button"
                        onClick={() => openEditor(placed.interval)}
                      >
                        <strong>
                          {placed.interval.title || "Без названия"}
                        </strong>
                        <span className="cal-meta">
                          <small>
                            {rangeLabel(placed.startMin, placed.endMin)}
                          </small>
                          <span>{kindLabel(placed.interval.kind)}</span>
                        </span>
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="cal-button"
                    onClick={() => {
                      onDay(item);
                      setWeek(false);
                    }}
                  >
                    Открыть день
                  </button>
                </div>
              ))}
            </div>
            {visibleAgents.map((agent) => (
              <div className="cal-agenda" key={"agenda-" + agent.id}>
                {days.map((item) => (
                  <div className="cal-agenda-day" key={agent.id + item}>
                    <div className="cal-head">
                      {agent.name} · {weekdayShort(item)}{" "}
                      {formatDay(item, "short")}
                    </div>
                    {placeDay(
                      laneData[agent.id]?.intervals ?? [],
                      item,
                      zone,
                    ).map((placed) => (
                      <div className="cal-row" key={placed.interval.id}>
                        <button
                          type="button"
                          onClick={() => openEditor(placed.interval)}
                        >
                          <strong>
                            {placed.interval.title || "Без названия"}
                          </strong>
                          <span className="cal-meta">
                            <small>
                              {rangeLabel(placed.startMin, placed.endMin)}
                            </small>
                            <span>{kindLabel(placed.interval.kind)}</span>
                          </span>
                        </button>
                      </div>
                    ))}
                    {(laneData[agent.id]?.dayTasks ?? [])
                      .filter((task) => taskOnDay(task, item, zone))
                      .map((task) => (
                        <div className="cal-row" key={task.id}>
                          <button type="button" onClick={() => onOpen(task.id)}>
                            <strong>{task.title}</strong>
                            <span className="cal-meta">
                              <span>Без точного времени</span>
                            </span>
                          </button>
                        </div>
                      ))}
                  </div>
                ))}
              </div>
            ))}
          </>
        ) : null}
        <div className="cal-grid">
          {week || visibleAgents.length ? (
            <>
              <div className="cal-head" />
              {week
                ? days.map((item) => (
                    <button
                      type="button"
                      key={item}
                      className={
                        "cal-head" + (item === day ? " cal-selected" : "")
                      }
                      aria-pressed={item === day}
                      onClick={() => onDay(item)}
                    >
                      {weekdayShort(item)} {Number(item.slice(8))}
                    </button>
                  ))
                : [
                    <div className="cal-head" key="owner-head">
                      Я
                    </div>,
                    ...visibleAgents.map((agent) => (
                      <div className="cal-head" key={agent.id}>
                        {agent.name}
                      </div>
                    )),
                  ]}
            </>
          ) : null}
          <div className="cal-hours">
            {Array.from({ length: 23 }, (_, hour) => (
              <span key={hour} style={{ top: (hour + 1) * HOUR }}>
                {clock((hour + 1) * 60)}
              </span>
            ))}
          </div>
          {days.map((item) => (
            <div
              key={item}
              className="cal-col cal-owner"
              tabIndex={0}
              role="group"
              aria-label={`${formatDay(item)}. Enter — выбрать время`}
              onClick={(event) => onColumnClick(item, event)}
              onKeyDown={(event) => onColumnKey(item, event)}
            >
              {item === today ? (
                <div
                  className="cal-now"
                  style={{ top: (nowMin * HOUR) / 60 }}
                  title={clock(nowMin)}
                />
              ) : null}
              {placeDay(intervals, item, zone).map((placed) => {
                const duration =
                  preview?.id === placed.interval.id
                    ? preview.minutes
                    : placed.endMin - placed.startMin;
                const height = Math.max(22, (duration * HOUR) / 60 - 3);
                const active = placed.interval.state === "active";
                const taskId = placed.interval.task_id;
                const done = placed.interval.task_status === "done";
                return (
                  <div
                    key={placed.interval.id}
                    className={
                      "cal-event cal-kind-" +
                      (placed.interval.kind === "event"
                        ? "meeting"
                        : placed.interval.kind === "block"
                          ? "block"
                          : placed.interval.kind === "review"
                            ? "review"
                            : "task") +
                      (placed.conflict ? " cal-conflict" : "") +
                      (duration < 45 ? " cal-short" : "") +
                      (duration < 30 ? " cal-mini" : "") +
                      (placed.interval.state === "released"
                        ? " cal-released"
                        : "")
                    }
                    style={{
                      top: placed.top,
                      height,
                      left: placed.left,
                      width: placed.width,
                    }}
                  >
                    {active &&
                    placed.interval.kind === "task_plan" &&
                    taskId &&
                    placed.interval.task_version &&
                    placed.interval.task_status &&
                    placed.interval.task_status !== "cancelled" ? (
                      <button
                        type="button"
                        className="cal-check"
                        role="checkbox"
                        aria-checked={done}
                        aria-label={
                          (done ? "Вернуть в работу" : "Завершить") +
                          " · " +
                          (placed.interval.title || "Задача")
                        }
                        onClick={(event) => {
                          event.stopPropagation();
                          toggleTask(placed.interval);
                        }}
                      >
                        {done ? "✓" : ""}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className="cal-open"
                      aria-label={`${placed.interval.title || "Без названия"} · ${rangeLabel(placed.startMin, placed.startMin + duration)} · ${kindLabel(placed.interval.kind)}`}
                      onClick={(event) => {
                        event.stopPropagation();
                        openEditor(placed.interval);
                      }}
                    >
                      <strong>{placed.interval.title || "Без названия"}</strong>
                      <span className="cal-meta">
                        <small>
                          {rangeLabel(
                            placed.startMin,
                            placed.startMin + duration,
                          )}
                        </small>
                        <span>
                          {[
                            placed.conflict ? "Пересечение" : "",
                            kindLabel(placed.interval.kind),
                          ]
                            .filter(Boolean)
                            .join(" · ")}
                        </span>
                      </span>
                    </button>
                    {active ? (
                      <button
                        type="button"
                        className="cal-resize"
                        aria-label="Изменить длительность"
                        onPointerDown={(event) =>
                          beginResize(
                            event,
                            placed.interval,
                            placed.startMin,
                            placed.endMin,
                          )
                        }
                        onKeyDown={(event) => {
                          if (
                            event.key !== "ArrowUp" &&
                            event.key !== "ArrowDown"
                          )
                            return;
                          event.preventDefault();
                          event.stopPropagation();
                          const next = Math.min(
                            1440 - placed.startMin,
                            Math.max(
                              15,
                              duration + (event.key === "ArrowDown" ? 15 : -15),
                            ),
                          );
                          if (next !== duration)
                            void resize(placed.interval, next);
                        }}
                        onClick={(event) => event.stopPropagation()}
                      />
                    ) : null}
                  </div>
                );
              })}
            </div>
          ))}
          {!week
            ? visibleAgents.map((agent) => (
                <div
                  key={agent.id}
                  className="cal-col cal-agent"
                  tabIndex={0}
                  role="group"
                  aria-label={agent.name + " · " + day}
                  onKeyDown={(event) => onColumnKey(day, event, agent.id)}
                  onClick={(event) => onColumnClick(day, event, agent.id)}
                >
                  {day === today ? (
                    <div
                      className="cal-now"
                      style={{ top: (nowMin * HOUR) / 60 }}
                      title={clock(nowMin)}
                    />
                  ) : null}
                  {placeDay(laneData[agent.id]?.intervals ?? [], day, zone).map(
                    (placed) => {
                      const duration = placed.endMin - placed.startMin;
                      const height = Math.max(22, (duration * HOUR) / 60 - 3);
                      return (
                        <div
                          key={placed.interval.id}
                          className={
                            "cal-event cal-kind-agent" +
                            (placed.conflict ? " cal-conflict" : "") +
                            (duration < 45 ? " cal-short" : "") +
                            (duration < 30 ? " cal-mini" : "") +
                            (placed.interval.state === "released"
                              ? " cal-released"
                              : "")
                          }
                          style={{
                            top: placed.top,
                            height,
                            left: placed.left,
                            width: placed.width,
                          }}
                        >
                          <button
                            type="button"
                            className="cal-open"
                            aria-label={`${placed.interval.title || "Без названия"} · ${rangeLabel(placed.startMin, placed.startMin + duration)} · ${agent.name}`}
                            onClick={(event) => {
                              event.stopPropagation();
                              openEditor(placed.interval);
                            }}
                          >
                            <strong>
                              {placed.interval.title || "Без названия"}
                            </strong>
                            <span className="cal-meta">
                              <small>
                                {rangeLabel(
                                  placed.startMin,
                                  placed.startMin + duration,
                                )}
                              </small>
                              <span>{kindLabel(placed.interval.kind)}</span>
                            </span>
                          </button>
                        </div>
                      );
                    },
                  )}
                </div>
              ))
            : null}
        </div>
        {week
          ? visibleAgents.map((agent) => (
              <div className="cal-lane-week" key={"week-" + agent.id}>
                <div className="cal-caption">{agent.name}</div>
                <div className="cal-grid">
                  <div className="cal-head" />
                  {days.map((item) => (
                    <div className="cal-head" key={agent.id + item}>
                      {weekdayShort(item)} {Number(item.slice(8))}
                    </div>
                  ))}
                  <div className="cal-hours">
                    {Array.from({ length: 23 }, (_, hour) => (
                      <span key={hour} style={{ top: (hour + 1) * HOUR }}>
                        {clock((hour + 1) * 60)}
                      </span>
                    ))}
                  </div>
                  {days.map((item) => (
                    <div
                      key={agent.id + item}
                      className="cal-col cal-agent"
                      tabIndex={0}
                      role="group"
                      aria-label={agent.name + " · " + item}
                      onKeyDown={(event) => onColumnKey(item, event, agent.id)}
                      onClick={(event) => onColumnClick(item, event, agent.id)}
                    >
                      {placeDay(
                        laneData[agent.id]?.intervals ?? [],
                        item,
                        zone,
                      ).map((placed) => {
                        const duration = placed.endMin - placed.startMin;
                        const height = Math.max(22, (duration * HOUR) / 60 - 3);
                        return (
                          <div
                            key={placed.interval.id}
                            className="cal-event cal-kind-agent"
                            style={{
                              top: placed.top,
                              height,
                              left: placed.left,
                              width: placed.width,
                            }}
                          >
                            <button
                              type="button"
                              className="cal-open"
                              onClick={(event) => {
                                event.stopPropagation();
                                openEditor(placed.interval);
                              }}
                            >
                              <strong>
                                {placed.interval.title || "Без названия"}
                              </strong>
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  ))}
                </div>
              </div>
            ))
          : null}
      </div>
      <div className="cal-day-tasks">
        <h3>Без точного времени · {selectedTasks.length}</h3>
        {selectedTasks.length === 0 ? (
          <p className="cal-caption">На этот день таких дел нет.</p>
        ) : null}
        {selectedTasks.map((task) => (
          <div className="cal-day-row" key={task.id}>
            <button type="button" onClick={() => onOpen(task.id)}>
              <strong>{task.title}</strong>
            </button>
            <button
              type="button"
              onClick={() => void placeTask(task, day, 9 * 60, 60)}
            >
              На время
            </button>
          </div>
        ))}
        {cursor ? (
          <button
            type="button"
            className="cal-button"
            disabled={loading}
            onClick={() => void more()}
          >
            Показать ещё
          </button>
        ) : null}
        {visibleAgents.map((agent) => {
          const tasks = (laneData[agent.id]?.dayTasks ?? []).filter((task) =>
            taskOnDay(task, day, zone),
          );
          return (
            <div key={"tasks-" + agent.id}>
              <h3>
                {agent.name} · без точного времени · {tasks.length}
              </h3>
              {tasks.length === 0 ? (
                <p className="cal-caption">На этот день таких дел нет.</p>
              ) : null}
              {tasks.map((task) => (
                <div className="cal-day-row" key={task.id}>
                  <button type="button" onClick={() => onOpen(task.id)}>
                    <strong>{task.title}</strong>
                    {task.due ? (
                      <span className="cal-meta">
                        <span>
                          {task.due.kind === "date"
                            ? `срок ${task.due.date}`
                            : "срок"}
                        </span>
                      </span>
                    ) : null}
                  </button>
                  <button
                    type="button"
                    onClick={() => void placeTask(task, day, 9 * 60, 60)}
                  >
                    На время
                  </button>
                </div>
              ))}
              {laneData[agent.id]?.cursor ? (
                <button
                  type="button"
                  className="cal-button"
                  disabled={loading}
                  onClick={() => void more(agent.id)}
                >
                  Показать ещё · {agent.name}
                </button>
              ) : null}
            </div>
          );
        })}
      </div>
      {editor ? (
        <div
          className="cal-sheet"
          role="dialog"
          aria-modal="true"
          aria-labelledby="cal-editor-title"
          tabIndex={-1}
          ref={confirmOpen ? undefined : sheet}
        >
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void saveEditor();
            }}
          >
            <h3 id="cal-editor-title">
              {editor.mode === "create"
                ? editor.kind === "block"
                  ? "Новый блок"
                  : "Новое событие"
                : editor.kind === "task_plan"
                  ? "Время задачи"
                  : "Интервал"}
            </h3>
            {editor.kind === "task_plan" ? (
              <p>{editor.title || "Задача"}</p>
            ) : (
              <label>
                Название
                <input
                  value={editor.title}
                  maxLength={200}
                  required
                  onChange={(event) =>
                    setEditor({ ...editor, title: event.target.value })
                  }
                />
              </label>
            )}
            <label>
              Начало
              <input
                type="date"
                value={editor.startDate}
                required
                onChange={(event) =>
                  setEditor({ ...editor, startDate: event.target.value })
                }
              />
              <input
                type="time"
                value={editor.startTime}
                required
                onChange={(event) =>
                  setEditor({ ...editor, startTime: event.target.value })
                }
              />
            </label>
            <label>
              Окончание
              <input
                type="date"
                value={editor.endDate}
                required
                onChange={(event) =>
                  setEditor({ ...editor, endDate: event.target.value })
                }
              />
              <input
                type="time"
                value={editor.endTime}
                required
                onChange={(event) =>
                  setEditor({ ...editor, endTime: event.target.value })
                }
              />
            </label>
            <label>
              Описание
              <textarea
                value={editor.description}
                onChange={(event) =>
                  setEditor({ ...editor, description: event.target.value })
                }
              />
            </label>
            <div className="cal-actions">
              {editor.released ? null : (
                <button
                  type="submit"
                  className="cal-primary"
                  disabled={loading}
                >
                  Сохранить
                </button>
              )}
              {editor.mode === "edit" && editor.taskId ? (
                <button
                  type="button"
                  className="cal-button"
                  onClick={() => onOpen(editor.taskId!)}
                >
                  Открыть задачу
                </button>
              ) : null}
              {editor.mode === "edit" && !editor.released ? (
                <button
                  type="button"
                  className="cal-danger"
                  onClick={() => void releaseEditor()}
                >
                  {editor.kind === "task_plan" ? "Освободить время" : "Удалить"}
                </button>
              ) : null}
              <button
                type="button"
                className="cal-button"
                onClick={() => setEditor(null)}
              >
                Закрыть
              </button>
            </div>
          </form>
        </div>
      ) : null}
      {confirm ? (
        <div
          className="cal-sheet"
          role="dialog"
          aria-modal="true"
          aria-labelledby="cal-conflict-title"
          tabIndex={-1}
          ref={sheet}
        >
          <div className="cal-card">
            <h3 id="cal-conflict-title">Время занято</h3>
            <p>
              Пересечение можно подтвердить. Новый конфликт потребует нового
              решения.
            </p>
            {confirm.conflicts.map((item) => {
              const span = minutesOnDay(item.start_at, item.end_at, day, zone);
              return (
                <p key={item.id}>
                  {item.title || kindLabel(item.kind)}
                  {span ? ` · ${rangeLabel(span.startMin, span.endMin)}` : ""}
                </p>
              );
            })}
            {confirm.warnings.map((item) => (
              <p key={item.code}>{warningText(item.code)}</p>
            ))}
            <div className="cal-actions">
              <button
                type="button"
                className="cal-primary"
                onClick={() => void confirm.retry(confirm.token)}
              >
                Сохранить с пересечением
              </button>
              <button
                type="button"
                className="cal-button"
                onClick={() => setConfirm(null)}
              >
                Отмена
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}

function mergeById<T extends { id: string }>(current: T[], incoming: T[]) {
  const seen = new Set(current.map((item) => item.id));
  return current.concat(incoming.filter((item) => !seen.has(item.id)));
}

function planParticipant(task: { assignee_id: string | null }, userId: string) {
  return task.assignee_id && task.assignee_id !== userId
    ? task.assignee_id
    : userId;
}

function taskOnDay(task: DayTask, day: string, zone: string) {
  if (task.plan_date === day) return true;
  const due = task.due;
  if (!due) return false;
  if (due.kind === "date") return due.date === day;
  return rfc3339ToLocal(due.at, zone).date === day;
}
