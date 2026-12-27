import { useEffect, useState, type FormEvent } from "react";
import { api, command } from "./api";
import "./SeriesPanel.css";
import {
  FREQUENCIES,
  WEEKDAYS,
  firstDate,
  frequencyLabel,
  isoWeekday,
  nextDay,
  seriesBlocked,
  todayIn,
  type Series,
  type SeriesFrequency,
  type SeriesPanelProps,
} from "./series";

type Scope = "one" | "future" | "stop";

export function SeriesPanel({ task, csrf, zone, onChanged }: SeriesPanelProps) {
  const [series, setSeries] = useState<Series | null>(null);
  const [frequency, setFrequency] = useState("");
  const [weekdays, setWeekdays] = useState<number[]>([]);
  const [monthDay, setMonthDay] = useState(1);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [scope, setScope] = useState<Scope>("one");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reload, setReload] = useState(0);
  const [confirmSkip, setConfirmSkip] = useState(false);
  const anchor = task.series_local_date || task.plan_date || todayIn(zone);
  const blocked = seriesBlocked(task);

  useEffect(() => {
    let ignore = false;
    if (!task.series_id) {
      setSeries(null);
      setFrequency("");
      setStartDate(anchor);
      setEndDate("");
      setMonthDay(Number(anchor.slice(-2)) || 1);
      setWeekdays([isoWeekday(anchor)]);
      setScope("future");
      return;
    }
    api<Series>(`/series/${task.series_id}`)
      .then((loaded) => {
        if (ignore) return;
        setSeries(loaded);
        setFrequency(loaded.rule.frequency);
        setWeekdays(loaded.rule.weekdays ?? [isoWeekday(anchor)]);
        setMonthDay(loaded.rule.month_day ?? (Number(anchor.slice(-2)) || 1));
        setStartDate(loaded.rule.start_date);
        setEndDate(loaded.rule.end_date ?? "");
        setScope("one");
      })
      .catch((reason: Error) => {
        if (!ignore) setError(reason.message);
      });
    return () => {
      ignore = true;
    };
  }, [task.series_id, reload, anchor]);

  function toggleWeekday(day: number) {
    setWeekdays((current) =>
      current.includes(day)
        ? current.filter((item) => item !== day)
        : [...current, day].sort(),
    );
  }

  function ruleBody() {
    const selected = frequency as SeriesFrequency;
    return {
      frequency: selected,
      weekdays: selected === "weekly" ? weekdays : null,
      month_day: selected === "monthly" ? monthDay : null,
      start_date: startDate,
      end_date: endDate || null,
      timezone: series?.rule.timezone || zone,
    };
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (blocked) {
      setError(blocked);
      return;
    }
    if (!series && !frequency) {
      setError("Выберите частоту повтора.");
      return;
    }
    if (frequency === "weekly" && weekdays.length === 0) {
      setError("Выберите дни недели.");
      return;
    }
    if (frequency === "monthly" && (monthDay < 1 || monthDay > 31)) {
      setError("Выберите число месяца.");
      return;
    }
    const opening = firstDate({
      frequency: frequency as SeriesFrequency,
      weekdays,
      monthDay,
      start: startDate,
      end: endDate,
    });
    if (!series && !opening) {
      setError("В этом периоде нет подходящих дат.");
      return;
    }
    if (!series && task.plan_date && task.plan_date !== opening) {
      setError(
        `Первая дата серии — ${opening}. Измените или очистите дату задачи.`,
      );
      return;
    }
    if (series && scope === "one") {
      setError(
        "Для этой задачи измените карточку. Серия и соседние даты останутся прежними.",
      );
      return;
    }
    setBusy(true);
    try {
      if (!series) {
        await command(
          `/tasks/${task.id}/series`,
          "POST",
          {
            expected_version: task.version,
            rule: ruleBody(),
          },
          csrf,
        );
      } else if (scope === "stop") {
        await command(
          `/series/${series.id}/stop`,
          "POST",
          {
            expected_version: series.version,
            effective_from: nextDay(task.series_local_date || anchor),
          },
          csrf,
        );
      } else if (scope === "future") {
        await command(
          `/series/${series.id}`,
          "PATCH",
          {
            expected_version: series.version,
            effective_from: task.series_local_date || anchor,
            patch: { rule: ruleBody() },
          },
          csrf,
        );
      }
      await onChanged();
      setReload((n) => n + 1);
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Не удалось сохранить повтор.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function skip() {
    if (!series || !task.series_local_date) return;
    setBusy(true);
    setError("");
    try {
      await command(
        `/series/${series.id}/skip`,
        "POST",
        {
          expected_version: series.version,
          date: task.series_local_date,
          expected_task_version: task.version,
        },
        csrf,
      );
      setConfirmSkip(false);
      await onChanged();
      setReload((n) => n + 1);
    } catch (reason) {
      setError(
        reason instanceof Error
          ? reason.message
          : "Не удалось пропустить экземпляр.",
      );
    } finally {
      setBusy(false);
    }
  }

  const showRule = !series || scope === "future";
  const stopped = series?.state === "stopped";
  if (
    task.series_id &&
    (task.status === "done" || task.status === "cancelled")
  ) {
    return (
      <p className="sp-note">
        Экземпляр серии · {task.series_local_date} · Изменения только для этой
        задачи. Чек-лист этого экземпляра не копируется на другие даты.
      </p>
    );
  }

  return (
    <details className="sp-repeat" open={!series}>
      <summary>
        Повторение{" "}
        <small className="sp-frequency">{frequencyLabel(frequency)}</small>
      </summary>
      {series && (
        <small>
          Исходная дата · {task.series_local_date || "—"} ·{" "}
          {stopped ? "Остановлена" : "Активна"} · расчёт до{" "}
          {series.materialized_until}
        </small>
      )}
      {series && <p className="sp-note">Шаблон: {series.template.title}</p>}
      <form onSubmit={save}>
        {series && !stopped && (
          <label className="sp-choice">
            Изменения
            <select
              name="scope"
              value={scope}
              onChange={(event) => setScope(event.target.value as Scope)}
            >
              <option value="one">Только этот экземпляр</option>
              <option value="future">Этот и будущие</option>
              <option value="stop">Остановить после этого</option>
            </select>
          </label>
        )}
        {showRule && !stopped && (
          <div className="sp-rule">
            <label>
              Частота повтора
              <select
                aria-label="Частота повтора"
                value={frequency}
                onChange={(event) => setFrequency(event.target.value)}
              >
                {(series ? FREQUENCIES.slice(1) : FREQUENCIES).map(
                  ([value, label]) => (
                    <option key={value || "none"} value={value}>
                      {label}
                    </option>
                  ),
                )}
              </select>
            </label>
            {frequency === "weekly" && (
              <div className="sp-week">
                {WEEKDAYS.map((label, index) => {
                  const day = index + 1;
                  return (
                    <label key={label}>
                      <input
                        type="checkbox"
                        checked={weekdays.includes(day)}
                        onChange={() => toggleWeekday(day)}
                      />
                      {label}
                    </label>
                  );
                })}
              </div>
            )}
            <div className="sp-grid">
              <label>
                Начало
                <input
                  type="date"
                  required={Boolean(frequency)}
                  readOnly={Boolean(series)}
                  value={startDate}
                  onChange={(event) => setStartDate(event.target.value)}
                />
              </label>
              <label>
                До включительно
                <input
                  type="date"
                  value={endDate}
                  onChange={(event) => setEndDate(event.target.value)}
                />
              </label>
              {frequency === "monthly" && (
                <label>
                  Число месяца
                  <input
                    type="number"
                    min={1}
                    max={31}
                    value={monthDay}
                    onChange={(event) =>
                      setMonthDay(Number(event.target.value))
                    }
                  />
                </label>
              )}
            </div>
            <small>
              Серия создаёт личные задачи заранее, без времени и дедлайна.
              Месяцы без выбранного числа пропускаются.
            </small>
          </div>
        )}
        {series && scope === "one" && (
          <p className="sp-note">
            Экземпляр серии · {task.series_local_date} · Изменения только для
            этой задачи. Чек-лист этого экземпляра не копируется на другие даты.
          </p>
        )}
        {blocked && <p className="sp-note">{blocked}</p>}
        <p className="sp-error" role="alert">
          {error}
        </p>
        <div className="sp-actions">
          {!stopped && (
            <button type="submit" disabled={busy || Boolean(blocked)}>
              {series ? "Сохранить повтор" : "Создать повторение"}
            </button>
          )}
          {series && task.series_local_date && !stopped && (
            <button
              type="button"
              className="sp-secondary"
              disabled={busy}
              onClick={() => (confirmSkip ? skip() : setConfirmSkip(true))}
            >
              {confirmSkip ? "Подтвердить пропуск" : "Пропустить экземпляр"}
            </button>
          )}
        </div>
      </form>
    </details>
  );
}
