import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { command } from "./api";
import {
  WEEKDAYS,
  intervalsForDay,
  planningDraft,
  settingsPatch,
  validatePlanningDraft,
  type PlanningDraft,
  type WorkInterval,
} from "./workHours";
import { timeZones } from "./time";
import type { CommandResult, Settings } from "./types";
import "./planning-settings.css";

export function PlanningSettings({
  settings,
  csrf,
  onChanged,
}: {
  settings: Settings;
  csrf: string;
  onChanged: () => Promise<void>;
}) {
  const [draft, setDraft] = useState<PlanningDraft>(() =>
    planningDraft(settings),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const zones = useMemo(
    () => timeZones(draft.timezone || settings.timezone),
    [draft.timezone, settings.timezone],
  );
  const fields = settings as Settings & {
    week_start?: number;
    work_hours?: WorkInterval[];
  };
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const revision = JSON.stringify([
    settings.version ?? null,
    settings.timezone ?? "",
    fields.week_start ?? null,
    fields.work_hours ?? [],
  ]);

  useEffect(() => {
    setDraft(planningDraft(settingsRef.current));
    setError("");
  }, [revision]);

  function patch(part: Partial<PlanningDraft>) {
    setDraft((current) => ({ ...current, ...part }));
    setStatus("");
  }

  function updateInterval(index: number, part: Partial<WorkInterval>) {
    setDraft((current) => ({
      ...current,
      work_hours: current.work_hours.map((item, itemIndex) =>
        itemIndex === index ? { ...item, ...part } : item,
      ),
    }));
    setStatus("");
  }

  function addInterval(weekday: number) {
    setDraft((current) => ({
      ...current,
      work_hours: [
        ...current.work_hours,
        { weekday, start_local: "09:00", end_local: "18:00" },
      ],
    }));
    setStatus("");
  }

  function removeInterval(index: number) {
    setDraft((current) => ({
      ...current,
      work_hours: current.work_hours.filter(
        (_, itemIndex) => itemIndex !== index,
      ),
    }));
    setStatus("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const problem = validatePlanningDraft(draft);
    if (problem) {
      setError(problem);
      return;
    }
    if (typeof settings.version !== "number") {
      setError("Не удалось прочитать версию настроек. Обновите страницу.");
      return;
    }
    setBusy(true);
    setError("");
    setStatus("");
    try {
      await command<Settings | CommandResult<Settings>>(
        "/settings",
        "PATCH",
        {
          expected_version: settings.version,
          patch: settingsPatch(draft),
        },
        csrf,
      );
      await onChanged();
      setStatus("Настройки планирования сохранены.");
    } catch (caught) {
      setError((caught as Error).message || "Не удалось сохранить настройки.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="ps-panel">
      <div className="ps-card">
        <h2>Планирование</h2>
        <p className="ps-lead">
          Часовой пояс, начало недели и рабочие часы используются календарём и
          свободным временем. Личные напоминания, push и почта в этой версии не
          отправляются.
        </p>
        <form onSubmit={submit}>
          <div className="ps-grid">
            <label>
              Часовой пояс
              <select
                value={draft.timezone}
                disabled={busy}
                onChange={(event) => patch({ timezone: event.target.value })}
              >
                {zones.map((zone) => (
                  <option key={zone} value={zone}>
                    {zone}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Начало недели
              <select
                value={draft.week_start}
                disabled={busy}
                onChange={(event) =>
                  patch({ week_start: Number(event.target.value) })
                }
              >
                {WEEKDAYS.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p className="ps-hint">
            Интервалы задаются по дням недели. Ночная смена — два соседних
            диапазона. Окончание 24:00 допустимо только в конце суток.
          </p>
          <div className="ps-days">
            {WEEKDAYS.map(([weekday, label]) => {
              const rows = intervalsForDay(draft.work_hours, weekday);
              return (
                <div className="ps-day" key={weekday}>
                  <div className="ps-day-head">
                    <strong>{label}</strong>
                    <button
                      type="button"
                      className="secondary"
                      disabled={busy}
                      onClick={() => addInterval(weekday)}
                    >
                      Добавить интервал
                    </button>
                  </div>
                  {rows.length === 0 && (
                    <p className="ps-empty">Нет рабочих часов</p>
                  )}
                  {rows.map(({ item, index }) => (
                    <div className="ps-interval" key={index}>
                      <label>
                        Начало
                        <input
                          value={item.start_local}
                          disabled={busy}
                          inputMode="numeric"
                          placeholder="09:00"
                          onChange={(event) =>
                            updateInterval(index, {
                              start_local: event.target.value,
                            })
                          }
                        />
                      </label>
                      <label>
                        Окончание
                        <input
                          value={item.end_local}
                          disabled={busy}
                          inputMode="numeric"
                          placeholder="18:00"
                          onChange={(event) =>
                            updateInterval(index, {
                              end_local: event.target.value,
                            })
                          }
                        />
                      </label>
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy}
                        onClick={() => removeInterval(index)}
                      >
                        Удалить
                      </button>
                    </div>
                  ))}
                </div>
              );
            })}
          </div>
          {error && (
            <p className="ps-error" role="alert">
              {error}
            </p>
          )}
          {status && (
            <p className="ps-status" role="status">
              {status}
            </p>
          )}
          <div className="ps-actions">
            <button disabled={busy}>Сохранить</button>
          </div>
        </form>
      </div>
    </section>
  );
}
