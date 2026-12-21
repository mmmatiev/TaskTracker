import type { FormEvent } from "react";
import { Mark } from "./icons";

export function LoginScreen({
  login,
  password,
  error,
  busy,
  onLogin,
  onPassword,
  onSubmit,
}: {
  login: string;
  password: string;
  error: string;
  busy: boolean;
  onLogin: (value: string) => void;
  onPassword: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
}) {
  return (
    <main className="login-shell">
      <div className="brand">
        <Mark /> Axis Vector
      </div>
      <div className="login-card">
        <p className="eyebrow">ВАШЕ РАБОЧЕЕ ПРОСТРАНСТВО</p>
        <h1>Рады вас видеть</h1>
        <p className="muted">
          Войдите, чтобы управлять задачами и доступом агентов.
        </p>
        <form onSubmit={onSubmit}>
          <label>
            Логин
            <input
              autoComplete="username"
              required
              value={login}
              onChange={(event) => onLogin(event.target.value)}
            />
          </label>
          <label>
            Пароль
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => onPassword(event.target.value)}
            />
          </label>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <button disabled={busy}>Войти</button>
        </form>
      </div>
      <p className="foot">Axis Vector · Ваши планы в одном месте</p>
    </main>
  );
}
