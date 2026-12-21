import type { FormEvent } from "react";
import type { ThemeChoice } from "./prefs";

export function SettingsPanel({
  currentPassword,
  newPassword,
  busy,
  theme,
  split,
  onCurrent,
  onNew,
  onSubmit,
  onTheme,
  onSplit,
  onKeys,
}: {
  currentPassword: string;
  newPassword: string;
  busy: boolean;
  theme: ThemeChoice;
  split: number;
  onCurrent: (value: string) => void;
  onNew: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
  onTheme: (theme: ThemeChoice) => void;
  onSplit: (split: number) => void;
  onKeys: () => void;
}) {
  const rounded = Math.round(split);
  const widths = Array.from(new Set([40, 48, 50, 60, rounded])).sort(
    (a, b) => a - b,
  );
  return (
    <div className="sheet">
      <p className="muted">
        Отображение хранится на этом устройстве. Пароль меняет учётную запись.
      </p>
      <section className="card param">
        <h2>Отображение</h2>
        <div className="ws-grid">
          <label>
            Тема
            <select
              id="themeAV"
              value={theme}
              onChange={(event) => onTheme(event.target.value as ThemeChoice)}
            >
              <option value="light">Светлая</option>
              <option value="dark">Тёмная</option>
              <option value="system">Как в системе</option>
            </select>
          </label>
          <label>
            Ширина списка на компьютере
            <select
              id="splitSelect"
              aria-label="Ширина списка на компьютере"
              value={String(rounded)}
              onChange={(event) => onSplit(Number(event.target.value))}
            >
              {widths.map((value) => (
                <option key={value} value={value}>
                  {value} %
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="muted">
          Доля списка применится в разделе «Сегодня». По умолчанию 48 %.
        </p>
        <button type="button" className="secondary" onClick={onKeys}>
          Быстрые действия
        </button>
      </section>
      <section className="card param">
        <h2>Смена пароля</h2>
        <p className="muted">
          После изменения потребуется войти снова на всех устройствах.
        </p>
        <form onSubmit={onSubmit}>
          <label>
            Текущий пароль
            <input
              type="password"
              autoComplete="current-password"
              required
              value={currentPassword}
              onChange={(event) => onCurrent(event.target.value)}
            />
          </label>
          <label>
            Новый пароль
            <input
              type="password"
              autoComplete="new-password"
              required
              value={newPassword}
              onChange={(event) => onNew(event.target.value)}
            />
          </label>
          <button disabled={busy}>Сменить пароль</button>
        </form>
      </section>
    </div>
  );
}
