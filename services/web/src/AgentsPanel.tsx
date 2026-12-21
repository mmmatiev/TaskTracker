import type { FormEvent } from "react";
import {
  PROJECT_PERMISSIONS,
  TASK_PERMISSIONS,
  type Agent,
  type Grant,
  type Project,
  type Settings,
  type TaskSummary,
} from "./types";

export function AgentsPanel({
  agents,
  agent,
  settings,
  projects,
  tasks,
  selected,
  selectedProject,
  selectedTask,
  secret,
  secretFor,
  newName,
  newRole,
  busy,
  workspaceId,
  userId,
  onNewName,
  onNewRole,
  onCreate,
  onSelect,
  onSelectProject,
  onSelectTask,
  onToggleAll,
  onRole,
  onGrant,
  onIssueToken,
  onRevokeToken,
  onToggleAccess,
  onHideSecret,
}: {
  agents: Agent[];
  agent: Agent | undefined;
  settings: Settings | null;
  projects: Project[];
  tasks: TaskSummary[];
  selected: string | null;
  selectedProject: string;
  selectedTask: string;
  secret: string;
  secretFor: { agent: string; token: string } | null;
  newName: string;
  newRole: "viewer" | "executor";
  busy: boolean;
  workspaceId: string;
  userId: string;
  onNewName: (value: string) => void;
  onNewRole: (value: "viewer" | "executor") => void;
  onCreate: (event: FormEvent) => void;
  onSelect: (id: string) => void;
  onSelectProject: (id: string) => void;
  onSelectTask: (id: string) => void;
  onToggleAll: () => void;
  onRole: (role: string) => void;
  onGrant: (
    permission: string,
    scopeType: string,
    id: string,
    effect: string,
  ) => void;
  onIssueToken: () => void;
  onRevokeToken: () => void;
  onToggleAccess: () => void;
  onHideSecret: () => void;
}) {
  function grant(permission: string, scopeType: string, id: string) {
    return agent?.grants.find(
      (item: Grant) =>
        item.permission === permission &&
        item.scope.type === scopeType &&
        item.scope.id === id,
    );
  }
  const liveProjects = projects.filter(
    (project) => project.status !== "archived",
  );
  return (
    <section>
      <div className="heading">
        <div>
          <h2>Агенты</h2>
          <p className="muted">Управляйте доступом к общему пространству</p>
        </div>
        <button
          className="secondary"
          disabled={busy || !settings}
          onClick={onToggleAll}
        >
          {settings?.agents_suspended
            ? "Возобновить всех"
            : "Приостановить всех"}
        </button>
      </div>
      {settings?.agents_suspended && (
        <p className="notice">
          Доступ всех агентов приостановлен. Индивидуальные настройки сохранены.
        </p>
      )}
      <div className="grid">
        <div>
          <div className="card">
            <h2>Новый агент</h2>
            <form onSubmit={onCreate}>
              <label>
                Название
                <input
                  required
                  maxLength={100}
                  value={newName}
                  onChange={(event) => onNewName(event.target.value)}
                  placeholder="Например, Research Agent"
                />
              </label>
              <label>
                Роль
                <select
                  value={newRole}
                  onChange={(event) =>
                    onNewRole(event.target.value as "viewer" | "executor")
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
            {agents.length === 0 && <p className="muted">Пока нет агентов</p>}
            {agents.map((item) => (
              <button
                key={item.id}
                className={
                  "agent-row " + (selected === item.id ? "chosen" : "")
                }
                onClick={() => onSelect(item.id)}
              >
                <span>
                  <strong>{item.name}</strong>
                  <small>
                    {item.role === "viewer" ? "Наблюдатель" : "Исполнитель"}
                  </small>
                </span>
                <span className="status">
                  {item.state === "active" ? "Активен" : "Приостановлен"}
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
              {(settings?.agents_suspended || agent.state !== "active") && (
                <p className="notice">
                  Сейчас агент не может пользоваться разрешениями. Настройки
                  сохранятся после возобновления доступа.
                </p>
              )}
              <label>
                Роль
                <select
                  value={agent.role}
                  disabled={busy}
                  onChange={(event) => onRole(event.target.value)}
                >
                  <option value="viewer">Наблюдатель</option>
                  <option value="executor">Исполнитель</option>
                </select>
              </label>
              <h3>Разрешения пространства</h3>
              <p className="muted">
                Отдельное запрещение имеет приоритет. Для этих объектов «Не
                задано» означает отсутствие права.
              </p>
              {(
                [
                  [
                    "create_task",
                    "workspace",
                    workspaceId,
                    "Создание собственных задач",
                  ],
                  [
                    "read_busy",
                    "participant",
                    userId,
                    "Просмотр занятости владельца",
                  ],
                ] as const
              ).map(([permission, scope, id, label]) => (
                <label className="permission" key={permission}>
                  <span>{label}</span>
                  <select
                    disabled={busy}
                    value={grant(permission, scope, id)?.effect ?? "none"}
                    onChange={(event) =>
                      onGrant(permission, scope, id, event.target.value)
                    }
                  >
                    <option value="none">Не задано</option>
                    <option value="allow">Разрешить</option>
                    <option value="deny">Запретить</option>
                  </select>
                </label>
              ))}
              <h3>Разрешения проекта</h3>
              <p className="muted">
                Контекст проекта и карточки задач открываются разными правами.
                Чтение инструкций не открывает карточки.
              </p>
              {liveProjects.length === 0 ? (
                <p className="muted">Сначала создайте проект.</p>
              ) : (
                <>
                  <label>
                    Проект
                    <select
                      value={selectedProject}
                      onChange={(event) => onSelectProject(event.target.value)}
                    >
                      {liveProjects.map((project) => (
                        <option key={project.id} value={project.id}>
                          {project.name}
                        </option>
                      ))}
                    </select>
                  </label>
                  {PROJECT_PERMISSIONS.map(([permission, label]) => (
                    <label className="permission" key={permission}>
                      <span>{label}</span>
                      <select
                        disabled={busy || !selectedProject}
                        value={
                          grant(permission, "project", selectedProject)
                            ?.effect ?? "none"
                        }
                        onChange={(event) =>
                          onGrant(
                            permission,
                            "project",
                            selectedProject,
                            event.target.value,
                          )
                        }
                      >
                        <option value="none">Не задано</option>
                        <option value="allow">Разрешить</option>
                        <option value="deny">Запретить</option>
                      </select>
                    </label>
                  ))}
                </>
              )}
              <h3>Разрешения задачи</h3>
              <p className="muted">
                Точечное разрешение или запрет на карточку перекрывает общее
                правило проекта. Для личной задачи можно открыть только условия.
              </p>
              {tasks.length === 0 ? (
                <p className="muted">Сначала создайте задачу.</p>
              ) : (
                <>
                  <label>
                    Задача
                    <select
                      value={selectedTask}
                      onChange={(event) => onSelectTask(event.target.value)}
                    >
                      <option value="">Выберите задачу</option>
                      {tasks.map((task) => (
                        <option key={task.id} value={task.id}>
                          {task.title}
                        </option>
                      ))}
                    </select>
                  </label>
                  {TASK_PERMISSIONS.map(([permission, label]) => (
                    <label className="permission" key={permission}>
                      <span>{label}</span>
                      <select
                        disabled={busy || !selectedTask}
                        value={
                          grant(permission, "task", selectedTask)?.effect ??
                          "none"
                        }
                        onChange={(event) =>
                          onGrant(
                            permission,
                            "task",
                            selectedTask,
                            event.target.value,
                          )
                        }
                      >
                        <option value="none">Не задано</option>
                        <option value="allow">Разрешить</option>
                        <option value="deny">Запретить</option>
                      </select>
                    </label>
                  ))}
                </>
              )}
              <p className="muted">
                {settings?.agents_suspended || agent.state !== "active"
                  ? "Все права сейчас приостановлены."
                  : "Действуют явно разрешённые действия."}{" "}
                {agent.role === "viewer"
                  ? "Наблюдатель читает разрешённое и не меняет карточки без отдельного права."
                  : "Исполнитель работает со своим поручением в пределах выданных прав."}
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
                    <button className="link" onClick={onHideSecret}>
                      Закрыть
                    </button>
                  </div>
                )}
              <div className="actions">
                <button disabled={busy} onClick={onIssueToken}>
                  {agent.token_id ? "Заменить токен" : "Выдать токен"}
                </button>
                {agent.token_id && (
                  <button
                    className="secondary"
                    disabled={busy}
                    onClick={onRevokeToken}
                  >
                    Отозвать
                  </button>
                )}
              </div>
              <hr />
              <button
                className="secondary"
                disabled={busy || agent.state === "revoked"}
                onClick={onToggleAccess}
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
  );
}
