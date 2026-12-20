import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import "./tokens.css";
import "./style.css";

type Session = {
  user_id: string;
  workspace_id: string;
  name: string;
  csrf_token: string;
};
type Grant = {
  permission: string;
  effect: "allow" | "deny";
  scope: { type: string; id: string };
};
type Agent = {
  id: string;
  name: string;
  role: "viewer" | "executor";
  state: string;
  version: number;
  token_id: string | null;
  grants: Grant[];
};
type Settings = { workspace_version: number; agents_suspended: boolean };
type ApiError = Error & {
  status?: number;
  code?: string;
  retry?: () => Promise<unknown>;
};

async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
  csrf?: string,
): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (csrf) headers["X-CSRF-Token"] = csrf;
  if (!["GET", "DELETE"].includes(method) || path.includes("/token"))
    headers["Idempotency-Key"] = crypto.randomUUID();
  const agentWrite = path.startsWith("/agents") && method !== "GET";
  const payload = body === undefined ? undefined : JSON.stringify(body);
  // Persist only a digest and a retry key for this tab, never the command or its response.
  let retrySlot = "";
  if (agentWrite) {
    const digest = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(JSON.stringify([csrf, method, path, payload])),
    );
    retrySlot =
      "axis.retry." + btoa(String.fromCharCode(...new Uint8Array(digest)));
    headers["Idempotency-Key"] =
      sessionStorage.getItem(retrySlot) ?? crypto.randomUUID();
    sessionStorage.setItem(retrySlot, headers["Idempotency-Key"]);
  }
  async function send() {
    const response = await fetch("/api/v1" + path, {
      method,
      headers,
      body: payload,
      credentials: "same-origin",
      cache: "no-store",
    });
    if (agentWrite && response.status >= 500)
      throw new Error("Сервис временно недоступен.");
    const data = await response.json();
    if (agentWrite && data.error?.code === "OPERATION_IN_PROGRESS")
      throw new Error("Операция ещё выполняется.");
    if (agentWrite) sessionStorage.removeItem(retrySlot);
    return { response, data };
  }
  let outcome;
  try {
    outcome = await send();
  } catch (error) {
    if (!agentWrite) throw error;
    try {
      outcome = await send();
    } catch {
      const pending: ApiError = new Error(
        "Ответ потерян. Повторите исходную операцию с тем же ключом.",
      );
      pending.retry = async () => {
        const { response, data } = await send();
        if (!response.ok) throw new Error("Проверьте состояние операции.");
        return data;
      };
      throw pending;
    }
  }
  const { response, data } = outcome;
  if (!response.ok) {
    const code =
      typeof data.detail === "string" ? data.detail : data.error?.code;
    const messages: Record<string, string> = {
      UNAUTHENTICATED: "Неверный логин или пароль либо срок сессии истёк.",
      SESSION_EXPIRED: "Срок сессии истёк. Войдите снова.",
      FORBIDDEN: "Недостаточно прав для этого действия.",
      CSRF_FAILED: "Сессия устарела. Обновите страницу и повторите.",
      ACCOUNT_SUSPENDED: "Доступ приостановлен.",
      NOT_FOUND: "Объект не найден. Обновите список.",
      RATE_LIMITED: "Слишком много попыток. Попробуйте позже.",
      VALIDATION_ERROR: "Проверьте введённые данные.",
      INVALID_REQUEST: "Проверьте введённые данные.",
      OPERATION_IN_PROGRESS: "Операция ещё выполняется. Обновите данные позже.",
      IDEMPOTENCY_MISMATCH: "Запрос конфликтует с предыдущей операцией.",
    };
    const error: ApiError = new Error(
      messages[code] ||
        (response.status === 401
          ? "Неверный логин или пароль либо срок сессии истёк."
          : response.status === 422
            ? "Проверьте введённые данные."
            : response.status === 429
              ? "Слишком много попыток. Попробуйте позже."
              : response.status >= 500
                ? "Сервис временно недоступен. Попробуйте позже."
                : "Не удалось выполнить запрос. Попробуйте снова."),
    );
    error.status = response.status;
    error.code = code;
    throw error;
  }
  return data;
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [secret, setSecret] = useState("");
  const [secretFor, setSecretFor] = useState<{
    agent: string;
    token: string;
  } | null>(null);
  const [pending, setPending] = useState<(() => Promise<unknown>) | null>(null);
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState<"viewer" | "executor">("executor");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [panel, setPanel] = useState<"agents" | "settings">("agents");
  const agent = agents.find((a) => a.id === selected);

  async function refresh() {
    const config = await api<Settings>("/settings");
    const all: Agent[] = [];
    let cursor: string | null = null;
    const seen = new Set<string>();
    do {
      const path = cursor
        ? "/agents?cursor=" + encodeURIComponent(cursor)
        : "/agents";
      const page: { items: Agent[]; next_cursor: string | null } =
        await api(path);
      all.push(...page.items);
      cursor = page.next_cursor;
      if (cursor && seen.has(cursor))
        throw new Error("Не удалось загрузить список агентов.");
      if (cursor) seen.add(cursor);
    } while (cursor);
    setAgents(all);
    setSettings(config);
  }
  useEffect(() => {
    api<Session>("/session")
      .then((s) => {
        setSession(s);
        return refresh();
      })
      .catch((e: ApiError) => {
        if (e.status === 401) {
          setSession(null);
          setSecret("");
          setAgents([]);
          setSettings(null);
          setSelected(null);
        } else setError(e.message || "Ошибка соединения.");
      })
      .finally(() => setLoading(false));
  }, []);
  async function run(action: () => Promise<void>) {
    if (pending) {
      setError("Сначала повторите ожидающую операцию.");
      return;
    }
    setError("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      const err = e as ApiError;
      if (err.retry) setPending(() => err.retry!);
      if (
        err.status === 401 &&
        panel === "settings" &&
        err.code === "UNAUTHENTICATED"
      ) {
        try {
          await api<Session>("/session");
          setCurrentPassword("");
          setError("Неверный текущий пароль.");
          return;
        } catch {
          /* Сессия недействительна. */
        }
      }
      setError(
        err.status === 409
          ? "Данные изменились. Обновите список и повторите действие."
          : err.message || "Ошибка соединения",
      );
      if (err.status === 401) {
        setSession(null);
        setSecret("");
        setSecretFor(null);
        setPending(null);
        setPassword("");
        setCurrentPassword("");
        setNewPassword("");
        setAgents([]);
        setSettings(null);
        setSelected(null);
      }
    } finally {
      setBusy(false);
    }
  }
  async function signIn(e: FormEvent) {
    e.preventDefault();
    await run(async () => {
      setSecret("");
      setSecretFor(null);
      setPending(null);
      setSelected(null);
      setAgents([]);
      setSettings(null);
      const s = await api<Session>("/session", "POST", { login, password });
      setPassword("");
      setSession(s);
      await refresh();
    });
  }
  async function mutate(path: string, method: string, data?: unknown) {
    const result = await api<Record<string, unknown>>(
      path,
      method,
      data,
      session?.csrf_token,
    );
    return result.data && typeof result.data === "object"
      ? (result.data as Record<string, unknown>)
      : result;
  }
  async function changeAgent(patch: object) {
    if (!agent) return;
    setSecret("");
    setSecretFor(null);
    await mutate("/agents/" + agent.id, "PATCH", {
      expected_version: agent.version,
      patch,
    });
    await refresh();
  }
  function grant(permission: string, scopeType: string, id: string) {
    return agent?.grants.find(
      (g) =>
        g.permission === permission &&
        g.scope.type === scopeType &&
        g.scope.id === id,
    );
  }
  async function setGrant(
    permission: string,
    scopeType: string,
    id: string,
    effect: string,
  ) {
    if (!agent) return;
    const grants = agent.grants.filter(
      (g) =>
        !(
          g.permission === permission &&
          g.scope.type === scopeType &&
          g.scope.id === id
        ),
    );
    if (effect !== "none")
      grants.push({
        permission,
        effect: effect as "allow" | "deny",
        scope: { type: scopeType, id },
      });
    await changeAgent({ grants });
  }
  if (loading) return <div className="loading">Загружаем Axis Vector…</div>;
  if (!session)
    return (
      <main className="login-shell">
        <div className="brand">
          <span className="mark">↗</span> Axis Vector
        </div>
        <div className="login-card">
          <p className="eyebrow">ВАШЕ РАБОЧЕЕ ПРОСТРАНСТВО</p>
          <h1>Рады вас видеть</h1>
          <p className="muted">
            Войдите, чтобы управлять задачами и доступом агентов.
          </p>
          <form onSubmit={signIn}>
            <label>
              Логин
              <input
                autoComplete="username"
                required
                value={login}
                onChange={(e) => setLogin(e.target.value)}
              />
            </label>
            <label>
              Пароль
              <input
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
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
  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <span className="mark">↗</span> Axis Vector
        </div>
        <div className="space">ОБЩЕЕ ПРОСТРАНСТВО</div>
        <nav aria-label="Навигация">
          <button
            className={panel === "agents" ? "nav active" : "nav"}
            onClick={() => setPanel("agents")}
          >
            ◈　Агенты
          </button>
          <button
            className={panel === "settings" ? "nav active" : "nav"}
            onClick={() => (
              setSecret(""),
              setSecretFor(null),
              setPanel("settings")
            )}
          >
            ⚙　Настройки
          </button>
        </nav>
        <div className="account">
          {session.name}
          <button
            className="link"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await mutate("/session", "DELETE");
                setSession(null);
                setSecret("");
              })
            }
          >
            Выйти
          </button>
        </div>
      </aside>
      <main className="content">
        {pending && (
          <div role="alert" className="notice">
            Ответ на изменение потерян. Новые изменения временно заблокированы.
            <button
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const result = (await pending()) as {
                    data?: {
                      secret_already_issued?: boolean;
                      secret?: string;
                      agent_id?: string;
                      token_id?: string;
                    };
                  };
                  setPending(null);
                  setSecret("");
                  setSecretFor(null);
                  await refresh();
                  if (
                    result.data?.secret &&
                    result.data.agent_id &&
                    result.data.token_id
                  ) {
                    setSelected(result.data.agent_id);
                    setPanel("agents");
                    setSecret(result.data.secret);
                    setSecretFor({
                      agent: result.data.agent_id,
                      token: result.data.token_id,
                    });
                  }
                  setError(
                    result.data?.secret_already_issued
                      ? "Токен был выдан ранее. Секрет больше недоступен. Выдайте новый токен."
                      : "Операция подтверждена. Проверьте обновлённые данные.",
                  );
                } catch {
                  setError(
                    "Операция ещё не подтверждена. Повторите исходный запрос.",
                  );
                } finally {
                  setBusy(false);
                }
              }}
            >
              Повторить исходный запрос
            </button>
            <button
              className="secondary"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await refresh();
                  setPending(null);
                  setSecret("");
                  setSecretFor(null);
                  setError(
                    "Сверьте обновлённые данные перед новым действием. Потерянный секрет токена восстановить нельзя.",
                  );
                } catch {
                  setError("Не удалось обновить данные. Повторите проверку.");
                } finally {
                  setBusy(false);
                }
              }}
            >
              Проверить состояние
            </button>
          </div>
        )}
        <div className="topline">
          ОБЩЕЕ ПРОСТРАНСТВО{" "}
          <span> / {panel === "agents" ? "АГЕНТЫ" : "НАСТРОЙКИ"}</span>
        </div>
        {error && (
          <div role="alert" className="error banner">
            {error}{" "}
            <button className="link" onClick={() => run(refresh)}>
              Обновить
            </button>
          </div>
        )}
        {panel === "settings" ? (
          <section>
            <h1>Настройки</h1>
            <p className="muted">Безопасность вашей учётной записи</p>
            <div className="card narrow">
              <h2>Смена пароля</h2>
              <p className="muted">
                После изменения потребуется войти снова на всех устройствах.
              </p>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void run(async () => {
                    await mutate("/session/password", "POST", {
                      current_password: currentPassword,
                      new_password: newPassword,
                    });
                    setCurrentPassword("");
                    setNewPassword("");
                    setSecret("");
                    setSecretFor(null);
                    setAgents([]);
                    setSettings(null);
                    setSelected(null);
                    setSession(null);
                  });
                }}
              >
                <label>
                  Текущий пароль
                  <input
                    type="password"
                    autoComplete="current-password"
                    required
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                  />
                </label>
                <label>
                  Новый пароль
                  <input
                    type="password"
                    autoComplete="new-password"
                    required
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                  />
                </label>
                <button disabled={busy}>Сменить пароль</button>
              </form>
            </div>
          </section>
        ) : (
          <section>
            <div className="heading">
              <div>
                <h1>Агенты</h1>
                <p className="muted">
                  Управляйте доступом к общему пространству
                </p>
              </div>
              <button
                className="secondary"
                disabled={busy || !settings}
                onClick={() =>
                  run(async () => {
                    if (!settings) return;
                    await mutate("/agents/access", "POST", {
                      expected_version: settings.workspace_version,
                      suspended: !settings.agents_suspended,
                    });
                    await refresh();
                  })
                }
              >
                {settings?.agents_suspended
                  ? "Возобновить всех"
                  : "Приостановить всех"}
              </button>
            </div>
            {settings?.agents_suspended && (
              <p className="notice">
                Доступ всех агентов приостановлен. Индивидуальные настройки
                сохранены.
              </p>
            )}
            <div className="grid">
              <div>
                <div className="card">
                  <h2>Новый агент</h2>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      setSecret("");
                      setSecretFor(null);
                      void run(async () => {
                        const result = await mutate("/agents", "POST", {
                          name: newName,
                          role: newRole,
                        });
                        setNewName("");
                        await refresh();
                        setSelected(result.id as string);
                      });
                    }}
                  >
                    <label>
                      Название
                      <input
                        required
                        maxLength={100}
                        value={newName}
                        onChange={(e) => setNewName(e.target.value)}
                        placeholder="Например, Research Agent"
                      />
                    </label>
                    <label>
                      Роль
                      <select
                        value={newRole}
                        onChange={(e) =>
                          setNewRole(e.target.value as "viewer" | "executor")
                        }
                      >
                        <option value="executor">Исполнитель</option>
                        <option value="viewer">Наблюдатель</option>
                      </select>
                    </label>
                    <button disabled={busy}>Добавить агента</button>
                  </form>
                </div>
                <div className="agent-list">
                  <h2>Ваши агенты</h2>
                  {agents.length === 0 && (
                    <p className="muted">Пока нет агентов</p>
                  )}
                  {agents.map((a) => (
                    <button
                      key={a.id}
                      className={
                        "agent-row " + (selected === a.id ? "chosen" : "")
                      }
                      onClick={() => {
                        setSelected(a.id);
                        setSecret("");
                      }}
                    >
                      <span>
                        <strong>{a.name}</strong>
                        <small>
                          {a.role === "viewer" ? "Наблюдатель" : "Исполнитель"}
                        </small>
                      </span>
                      <span className="status">
                        {a.state === "active" ? "Активен" : "Приостановлен"}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
              <div>
                {agent ? (
                  <div className="card detail">
                    <div className="heading">
                      <div>
                        <p className="eyebrow">НАСТРОЙКИ АГЕНТА</p>
                        <h2>{agent.name}</h2>
                      </div>
                      <span className="status">
                        {settings?.agents_suspended
                          ? "Общая пауза"
                          : agent.state === "active"
                            ? "Активен"
                            : "Приостановлен"}
                      </span>
                    </div>
                    {(settings?.agents_suspended ||
                      agent.state !== "active") && (
                      <p className="notice">
                        Сейчас агент не может пользоваться разрешениями.
                        Настройки сохранятся после возобновления доступа.
                      </p>
                    )}
                    <label>
                      Роль
                      <select
                        value={agent.role}
                        disabled={busy}
                        onChange={(e) => {
                          const role = e.target.value;
                          if (
                            agent.token_id &&
                            !window.confirm(
                              "Смена роли отзовёт текущий токен. Продолжить?",
                            )
                          )
                            return;
                          void run(() => changeAgent({ role }));
                        }}
                      >
                        <option value="viewer">Наблюдатель</option>
                        <option value="executor">Исполнитель</option>
                      </select>
                    </label>
                    <h3>Разрешения</h3>
                    <p className="muted">
                      Отдельное запрещение имеет приоритет. Доступ к проектам и
                      задачам появится вместе с ними.
                    </p>
                    {(
                      [
                        [
                          "create_task",
                          "workspace",
                          session.workspace_id,
                          "Создание собственных задач",
                        ],
                        [
                          "read_busy",
                          "participant",
                          session.user_id,
                          "Просмотр занятости владельца",
                        ],
                      ] as const
                    ).map(([permission, scope, id, label]) => (
                      <label className="permission" key={permission}>
                        <span>{label}</span>
                        <select
                          disabled={busy}
                          value={grant(permission, scope, id)?.effect ?? "none"}
                          onChange={(e) =>
                            run(() =>
                              setGrant(permission, scope, id, e.target.value),
                            )
                          }
                        >
                          <option value="none">Не задано</option>
                          <option value="allow">Разрешить</option>
                          <option value="deny">Запретить</option>
                        </select>
                      </label>
                    ))}
                    <p className="muted">
                      Для этих объектов «Не задано» означает отсутствие права.{" "}
                      {settings?.agents_suspended || agent.state !== "active"
                        ? "Все права сейчас приостановлены."
                        : "Действуют явно разрешённые действия."}
                    </p>
                    <h3>Токен доступа</h3>
                    <p className="muted">
                      {agent.token_id
                        ? "Токен выдан. При замене прежний перестанет работать."
                        : "Токен ещё не выдан."}
                    </p>
                    {secret &&
                      secretFor?.agent === agent.id &&
                      secretFor.token === agent.token_id && (
                        <div className="secret" role="status">
                          <strong>
                            Сохраните токен сейчас. Повторно он не отображается.
                          </strong>
                          <code>{secret}</code>
                          <button
                            className="link"
                            onClick={() => setSecret("")}
                          >
                            Закрыть
                          </button>
                        </div>
                      )}
                    <div className="actions">
                      <button
                        disabled={busy}
                        onClick={() => {
                          if (
                            agent.token_id &&
                            !window.confirm(
                              "Заменить токен? Прежний токен перестанет работать.",
                            )
                          )
                            return;
                          setSecret("");
                          void run(async () => {
                            const r = await mutate(
                              "/agents/" + agent.id + "/token",
                              "POST",
                              { expected_version: agent.version },
                            );
                            setSecret(
                              typeof r.secret === "string" ? r.secret : "",
                            );
                            setSecretFor(
                              typeof r.secret === "string" &&
                                typeof r.token_id === "string"
                                ? { agent: agent.id, token: r.token_id }
                                : null,
                            );
                            await refresh();
                            if (r.secret_already_issued)
                              setError(
                                "Токен был выдан ранее. Секрет больше недоступен. Выдайте новый токен.",
                              );
                          });
                        }}
                      >
                        {agent.token_id ? "Заменить токен" : "Выдать токен"}
                      </button>
                      {agent.token_id && (
                        <button
                          className="secondary"
                          disabled={busy}
                          onClick={() =>
                            run(async () => {
                              await mutate(
                                "/agents/" + agent.id + "/token",
                                "DELETE",
                                { expected_version: agent.version },
                              );
                              setSecret("");
                              await refresh();
                            })
                          }
                        >
                          Отозвать
                        </button>
                      )}
                    </div>
                    <hr />
                    <button
                      className="secondary"
                      disabled={busy || agent.state === "revoked"}
                      onClick={() =>
                        run(async () => {
                          await mutate(
                            "/agents/" + agent.id + "/access",
                            "POST",
                            {
                              expected_version: agent.version,
                              state:
                                agent.state === "active"
                                  ? "suspended"
                                  : "active",
                            },
                          );
                          await refresh();
                        })
                      }
                    >
                      {agent.state === "active"
                        ? "Приостановить доступ"
                        : "Возобновить доступ"}
                    </button>
                  </div>
                ) : (
                  <div className="empty">
                    <span>◈</span>
                    <h2>Выберите агента</h2>
                    <p>Здесь появятся настройки доступа и токен.</p>
                  </div>
                )}
              </div>
            </div>
          </section>
        )}
      </main>
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
