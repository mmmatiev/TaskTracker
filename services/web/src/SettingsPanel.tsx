import type { FormEvent } from "react";

export function SettingsPanel({
  currentPassword,
  newPassword,
  busy,
  onCurrent,
  onNew,
  onSubmit,
}: {
  currentPassword: string;
  newPassword: string;
  busy: boolean;
  onCurrent: (value: string) => void;
  onNew: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
}) {
  return (
    <section>
      <h1>Настройки</h1>
      <p className="muted">Безопасность вашей учётной записи</p>
      <div className="card narrow">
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
      </div>
    </section>
  );
}
