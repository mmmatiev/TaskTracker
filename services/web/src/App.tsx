import { useEffect, useMemo, useState, type FormEvent } from "react";
import { AgentsPanel } from "./AgentsPanel";
import { api, command, loadPages, query } from "./api";
import { ContextEditor } from "./ContextEditor";
import {
  clearContextDraft,
  clearProjectDraft,
  loadContextDraft,
  loadProjectDraft,
  saveContextDraft,
  saveProjectDraft,
} from "./drafts";
import { LoginScreen } from "./LoginScreen";
import { Modal } from "./Modal";
import { draftFromProject, ProjectForm } from "./ProjectForm";
import { ProjectsPanel } from "./ProjectsPanel";
import { SettingsPanel } from "./SettingsPanel";
import { defaultTimeZone, dueFromDraft } from "./time";
import type {
  Agent,
  ApiError,
  ContextDraft,
  ContextSaved,
  Panel,
  Project,
  ProjectContext,
  ProjectDraft,
  ProjectLifecycle,
  RevisionMeta,
  Section,
  SectionCreated,
  Session,
  Settings,
  TaskSummary,
} from "./types";

function contextDraftFrom(context: ProjectContext): ContextDraft {
  return {
    content_md: context.content_md ?? "",
    sources: (context.sources ?? []).map((source) => ({
      url: source.url,
      label: source.label ?? "",
    })),
  };
}

export function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [agents, setAgents] = useState<Agent[]>([]);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [projectId, setProjectId] = useState<string | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [sections, setSections] = useState<Section[]>([]);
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
  const [panel, setPanel] = useState<Panel>("projects");
  const [search, setSearch] = useState("");
  const [archivedView, setArchivedView] = useState(false);
  const [grantProject, setGrantProject] = useState("");
  const [formOpen, setFormOpen] = useState<"create" | "edit" | null>(null);
  const [formDraft, setFormDraft] = useState<ProjectDraft | null>(null);
  const [formConflict, setFormConflict] = useState("");
  const [contextOpen, setContextOpen] = useState(false);
  const [context, setContext] = useState<ProjectContext | null>(null);
  const [viewed, setViewed] = useState<ProjectContext | null>(null);
  const [revisions, setRevisions] = useState<RevisionMeta[]>([]);
  const [contextDraft, setContextDraft] = useState<ContextDraft | null>(null);
  const [contextConflict, setContextConflict] = useState("");
  const [sectionsOpen, setSectionsOpen] = useState(false);
  const [sectionName, setSectionName] = useState("");
  const [editingSection, setEditingSection] = useState<Section | null>(null);
  const [life, setLife] = useState<{
    action: "complete" | "reopen" | "archive" | "restore";
    tasks: TaskSummary[];
  } | null>(null);
  const agent = agents.find((item) => item.id === selected);
  const zone = defaultTimeZone(settings?.timezone);
  const visibleProjects = useMemo(() => {
    const term = search.trim().toLocaleLowerCase();
    return projects.filter(
      (item) =>
        (item.status === "archived") === archivedView &&
        (!term ||
          [item.name, item.goal, item.description_md].some((text) =>
            text?.toLocaleLowerCase().includes(term),
          )),
    );
  }, [projects, archivedView, search]);

  async function refreshAgents() {
    const config = await api<Settings>("/settings");
    const all = await loadPages<Agent>("/agents");
    setAgents(all);
    setSettings(config);
    return config;
  }

  async function refreshProjects() {
    const all = await loadPages<Project>("/projects?limit=100");
    setProjects(all);
    return all;
  }

  async function openProject(id: string) {
    const fresh = await api<Project>("/projects/" + id);
    const list = await loadPages<Section>(
      query("/projects/" + id + "/sections", { limit: "100" }),
    );
    list.sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
    setProjectId(id);
    setProject(fresh);
    setSections(list);
    setPanel("projects");
    return fresh;
  }

  async function refreshAll() {
    await refreshAgents();
    const all = await refreshProjects();
    const live = all.filter((item) => item.status !== "archived");
    if (!grantProject && live[0]) setGrantProject(live[0].id);
    if (projectId && all.some((item) => item.id === projectId))
      await openProject(projectId);
    else if (panel === "projects") {
      const first = (
        archivedView ? all.filter((item) => item.status === "archived") : live
      )[0];
      if (first) await openProject(first.id);
      else {
        setProject(null);
        setProjectId(null);
        setSections([]);
      }
    }
  }

  useEffect(() => {
    api<Session>("/session")
      .then(async (value) => {
        setSession(value);
        await refreshAgents();
        const all = await refreshProjects();
        const first = all.find((item) => item.status !== "archived");
        if (first) {
          setGrantProject(first.id);
          await openProject(first.id);
        }
      })
      .catch((caught: ApiError) => {
        if (caught.status === 401) {
          setSession(null);
          setSecret("");
          setAgents([]);
          setSettings(null);
          setSelected(null);
        } else setError(caught.message || "Ошибка соединения.");
      })
      .finally(() => setLoading(false));
  }, []);

  function resetSession() {
    setSession(null);
    setSearch("");
    setGrantProject("");
    setFormOpen(null);
    setContextOpen(false);
    setSectionsOpen(false);
    setSecret("");
    setSecretFor(null);
    setPending(null);
    setPassword("");
    setCurrentPassword("");
    setNewPassword("");
    setAgents([]);
    setSettings(null);
    setSelected(null);
    setProjects([]);
    setProject(null);
    setProjectId(null);
    setSections([]);
  }

  async function run(action: () => Promise<void>) {
    if (pending) {
      setError("Сначала повторите ожидающую операцию.");
      return;
    }
    setError("");
    setBusy(true);
    try {
      await action();
    } catch (caught) {
      const err = caught as ApiError;
      if (err.retry) {
        setPending(() => err.retry!);
        setFormOpen(null);
        setContextOpen(false);
        setSectionsOpen(false);
      }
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
        err.status === 409 && !formOpen && !contextOpen
          ? "Данные изменились. Обновите список и повторите действие."
          : err.message || "Ошибка соединения",
      );
      if (err.status === 401) resetSession();
    } finally {
      setBusy(false);
    }
  }

  async function signIn(event: FormEvent) {
    event.preventDefault();
    await run(async () => {
      setSecret("");
      setSecretFor(null);
      setPending(null);
      setSelected(null);
      setAgents([]);
      setSettings(null);
      const next = await api<Session>("/session", "POST", { login, password });
      setPassword("");
      setSession(next);
      await refreshAgents();
      const all = await refreshProjects();
      const first = all.find((item) => item.status !== "archived");
      if (first) {
        setGrantProject(first.id);
        await openProject(first.id);
      }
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
    await refreshAgents();
  }

  async function setGrant(
    permission: string,
    scopeType: string,
    id: string,
    effect: string,
  ) {
    if (!agent) return;
    const grants = agent.grants.filter(
      (item) =>
        !(
          item.permission === permission &&
          item.scope.type === scopeType &&
          item.scope.id === id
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

  function startCreate() {
    const id = "new";
    const draft = loadProjectDraft(id) ?? draftFromProject(null, zone);
    setFormDraft(draft);
    setFormConflict("");
    setFormOpen("create");
  }

  function startEdit() {
    if (!project) return;
    const draft =
      loadProjectDraft(project.id) ?? draftFromProject(project, zone);
    setFormDraft(draft);
    setFormConflict(
      draft.baseVersion !== project.version
        ? "Карточка изменилась. Черновик сохранён."
        : "",
    );
    setFormOpen("edit");
  }

  async function saveProject(draft: ProjectDraft) {
    if (formConflict) return;
    const original = draftFromProject(project, zone);
    const unchanged =
      formOpen === "edit" &&
      original.dueKind === draft.dueKind &&
      original.dueDate === draft.dueDate &&
      original.dueTime === draft.dueTime &&
      original.dueZone === draft.dueZone;
    const due = unchanged ? project?.due : dueFromDraft(draft);
    if (formOpen === "create") {
      const created = await command<Project>(
        "/projects",
        "POST",
        {
          name: draft.name,
          goal: draft.goal,
          description_md: draft.description_md,
          due,
        },
        session?.csrf_token,
      );
      clearProjectDraft("new");
      setFormOpen(null);
      await refreshProjects();
      await openProject(created.id);
      setArchivedView(false);
      return;
    }
    if (!project) return;
    try {
      await command<Project>(
        "/projects/" + project.id,
        "PATCH",
        {
          expected_version: draft.baseVersion,
          patch: {
            name: draft.name,
            goal: draft.goal,
            description_md: draft.description_md,
            due,
          },
        },
        session?.csrf_token,
      );
      clearProjectDraft(project.id);
      setFormOpen(null);
      setFormConflict("");
      await refreshProjects();
      await openProject(project.id);
    } catch (caught) {
      const err = caught as ApiError;
      if (err.status === 409) {
        saveProjectDraft(project.id, draft);
        setFormConflict(
          "Карточка изменилась в другом месте. Черновик сохранён.",
        );
        const fresh = await api<Project>("/projects/" + project.id);
        setProject(fresh);
        return;
      }
      throw caught;
    }
  }

  async function openContext(discard = false) {
    if (!project) return;
    const fresh = await openProject(project.id);
    const current = await api<ProjectContext>(
      "/projects/" + project.id + "/context",
    );
    const history = await loadPages<RevisionMeta>(
      query("/projects/" + project.id + "/context/revisions", { limit: "100" }),
    );
    if (discard) clearContextDraft(project.id);
    const draft = loadContextDraft(project.id) ?? {
      ...contextDraftFrom(current),
      baseVersion: fresh.version,
    };
    setContext(current);
    setViewed(current);
    setRevisions(history);
    setContextDraft(draft);
    setContextConflict(
      draft.baseVersion !== fresh.version
        ? "Проект изменился. Черновик сохранён."
        : "",
    );
    setContextOpen(true);
  }

  async function selectRevision(version: number) {
    if (!project) return;
    const revision = await api<ProjectContext>(
      query("/projects/" + project.id + "/context", {
        version: String(version),
      }),
    );
    setViewed(revision);
  }

  async function saveContext() {
    if (!project || !contextDraft || contextConflict) return;
    try {
      await command<ContextSaved>(
        "/projects/" + project.id + "/context",
        "PUT",
        {
          expected_version: contextDraft.baseVersion,
          content_md: contextDraft.content_md,
          sources: contextDraft.sources.map((source) => ({
            url: source.url.trim(),
            ...(source.label.trim() ? { label: source.label.trim() } : {}),
          })),
        },
        session?.csrf_token,
      );
      clearContextDraft(project.id);
      setContextConflict("");
      await openContext();
    } catch (caught) {
      const err = caught as ApiError;
      if (err.status === 409) {
        saveContextDraft(project.id, contextDraft);
        setContextConflict(
          "Контекст изменился в другом месте. Черновик сохранён.",
        );
        const fresh = await api<Project>("/projects/" + project.id);
        setProject(fresh);
        return;
      }
      throw caught;
    }
  }

  async function lifecycle(
    action: "complete" | "reopen" | "archive" | "restore",
  ) {
    if (!project) return;
    const result = await command<ProjectLifecycle>(
      "/projects/" + project.id + "/lifecycle",
      "POST",
      { expected_version: project.version, action },
      session?.csrf_token,
    );
    setLife(null);
    await refreshProjects();
    if (action === "archive") {
      setArchivedView(true);
      await openProject(project.id);
      return;
    }
    if (action === "restore") {
      setArchivedView(false);
      await openProject(project.id);
      return;
    }
    await openProject(result.id);
  }

  async function addSection() {
    if (!project) return;
    const name = sectionName.trim();
    if (!name) return;
    await command<SectionCreated>(
      "/projects/" + project.id + "/sections",
      "POST",
      { expected_version: project.version, name },
      session?.csrf_token,
    );
    setSectionName("");
    await openProject(project.id);
  }

  async function renameSection() {
    if (!project || !editingSection) return;
    const name = sectionName.trim();
    if (!name) return;
    await command<Section>(
      "/projects/" + project.id + "/sections/" + editingSection.id,
      "PATCH",
      { expected_version: editingSection.version, patch: { name } },
      session?.csrf_token,
    );
    setEditingSection(null);
    setSectionName("");
    await openProject(project.id);
  }

  async function moveSection(section: Section, delta: number) {
    if (!project) return;
    const index = sections.findIndex((item) => item.id === section.id);
    const neighbor = sections[index + delta];
    if (!neighbor) return;
    await command<Section>(
      "/projects/" + project.id + "/sections/" + section.id,
      "PATCH",
      {
        expected_version: section.version,
        patch: { position: neighbor.position },
        swap_with: { id: neighbor.id, expected_version: neighbor.version },
      },
      session?.csrf_token,
    );
    await openProject(project.id);
  }

  async function archiveSection(section: Section) {
    if (!project) return;
    if (!window.confirm("Архивировать раздел «" + section.name + "»?")) return;
    await command<unknown>(
      "/projects/" + project.id + "/sections/" + section.id,
      "DELETE",
      {
        expected_version: section.version,
        move_tasks_to_section_id: null,
        expected_task_versions: [],
      },
      session?.csrf_token,
    );
    await openProject(project.id);
  }

  if (loading) return <div className="loading">Загружаем Axis Vector…</div>;
  if (!session)
    return (
      <LoginScreen
        login={login}
        password={password}
        error={error}
        busy={busy}
        onLogin={setLogin}
        onPassword={setPassword}
        onSubmit={signIn}
      />
    );

  const panelTitle =
    panel === "agents"
      ? "АГЕНТЫ"
      : panel === "settings"
        ? "НАСТРОЙКИ"
        : archivedView
          ? "АРХИВ"
          : "ПРОЕКТЫ";

  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">
          <span className="mark">↗</span> Axis Vector
        </div>
        <div className="space">ОБЩЕЕ ПРОСТРАНСТВО</div>
        <nav aria-label="Навигация">
          <button
            className={
              panel === "projects" && !archivedView ? "nav active" : "nav"
            }
            onClick={() => {
              setArchivedView(false);
              setPanel("projects");
              const first = projects.find((item) => item.status !== "archived");
              if (first)
                void run(() => openProject(first.id).then(() => undefined));
            }}
          >
            ▤　Проекты
          </button>
          <button
            className={panel === "agents" ? "nav active" : "nav"}
            onClick={() => setPanel("agents")}
          >
            ◈　Агенты
          </button>
          <button
            className={panel === "settings" ? "nav active" : "nav"}
            onClick={() => {
              setSecret("");
              setSecretFor(null);
              setPanel("settings");
            }}
          >
            ⚙　Настройки
          </button>
        </nav>
        <div className="project-nav">
          <label className="search-label">
            Поиск проектов
            <input
              value={search}
              maxLength={200}
              placeholder="Название или цель"
              onChange={(event) => setSearch(event.target.value)}
            />
          </label>
          <button
            className="secondary full"
            disabled={busy}
            onClick={startCreate}
          >
            Новый проект
          </button>
          <div className="project-list">
            {visibleProjects.length === 0 && (
              <p className="muted">
                {archivedView ? "В архиве пусто" : "Нет проектов"}
              </p>
            )}
            {visibleProjects.map((item) => (
              <button
                key={item.id}
                className={
                  "project-row " + (projectId === item.id ? "chosen" : "")
                }
                onClick={() =>
                  void run(async () => {
                    await openProject(item.id);
                  })
                }
              >
                <strong>{item.name}</strong>
                <small>
                  {item.status === "completed"
                    ? "Завершён"
                    : item.status === "archived"
                      ? "Архив"
                      : "Активен"}
                </small>
              </button>
            ))}
          </div>
          <button
            className={archivedView ? "nav active" : "nav"}
            onClick={() => {
              const next = !archivedView;
              setArchivedView(next);
              setPanel("projects");
              const first = projects.find((item) =>
                next ? item.status === "archived" : item.status !== "archived",
              );
              if (first)
                void run(() => openProject(first.id).then(() => undefined));
              else {
                setProject(null);
                setProjectId(null);
                setSections([]);
              }
            }}
          >
            {archivedView ? "К проектам" : "Архив"}
          </button>
        </div>
        <div className="account">
          {session.name}
          <button
            className="link"
            disabled={busy}
            onClick={() =>
              run(async () => {
                await mutate("/session", "DELETE");
                resetSession();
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
                  await refreshAll();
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
                  } else if (result.data && typeof result.data === "object") {
                    const data = result.data as {
                      id?: string;
                      project_id?: string;
                      status?: string;
                      context_version?: number;
                    };
                    if (
                      data.id &&
                      data.status &&
                      typeof data.context_version === "number"
                    ) {
                      clearProjectDraft(
                        data.context_version === 1 &&
                          "version" in data &&
                          data.version === 1
                          ? "new"
                          : data.id,
                      );
                      await openProject(data.id);
                    } else if (data.project_id) {
                      if ("content_md" in data)
                        clearContextDraft(data.project_id);
                      await openProject(data.project_id);
                    }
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
                  await refreshAll();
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
          ОБЩЕЕ ПРОСТРАНСТВО <span> / {panelTitle}</span>
        </div>
        {error && (
          <div role="alert" className="error banner">
            {error}{" "}
            <button className="link" onClick={() => run(refreshAll)}>
              Обновить
            </button>
          </div>
        )}
        {panel === "settings" ? (
          <SettingsPanel
            currentPassword={currentPassword}
            newPassword={newPassword}
            busy={busy}
            onCurrent={setCurrentPassword}
            onNew={setNewPassword}
            onSubmit={(event) => {
              event.preventDefault();
              void run(async () => {
                await mutate("/session/password", "POST", {
                  current_password: currentPassword,
                  new_password: newPassword,
                });
                setCurrentPassword("");
                setNewPassword("");
                resetSession();
              });
            }}
          />
        ) : panel === "agents" ? (
          <AgentsPanel
            agents={agents}
            agent={agent}
            settings={settings}
            projects={projects}
            selected={selected}
            selectedProject={
              (projects.some(
                (item) =>
                  item.id === grantProject && item.status !== "archived",
              )
                ? grantProject
                : "") ||
              projects.find((item) => item.status !== "archived")?.id ||
              ""
            }
            secret={secret}
            secretFor={secretFor}
            newName={newName}
            newRole={newRole}
            busy={busy}
            workspaceId={session.workspace_id}
            userId={session.user_id}
            onNewName={setNewName}
            onNewRole={setNewRole}
            onCreate={(event) => {
              event.preventDefault();
              setSecret("");
              setSecretFor(null);
              void run(async () => {
                const result = await mutate("/agents", "POST", {
                  name: newName,
                  role: newRole,
                });
                setNewName("");
                await refreshAgents();
                setSelected(result.id as string);
              });
            }}
            onSelect={(id) => {
              setSelected(id);
              setSecret("");
            }}
            onSelectProject={setGrantProject}
            onToggleAll={() =>
              run(async () => {
                if (!settings) return;
                await mutate("/agents/access", "POST", {
                  expected_version: settings.workspace_version,
                  suspended: !settings.agents_suspended,
                });
                await refreshAgents();
              })
            }
            onRole={(role) => {
              if (
                agent?.token_id &&
                !window.confirm("Смена роли отзовёт текущий токен. Продолжить?")
              )
                return;
              void run(() => changeAgent({ role }));
            }}
            onGrant={(permission, scope, id, effect) =>
              void run(() => setGrant(permission, scope, id, effect))
            }
            onIssueToken={() => {
              if (
                agent?.token_id &&
                !window.confirm(
                  "Заменить токен? Прежний токен перестанет работать.",
                )
              )
                return;
              setSecret("");
              void run(async () => {
                if (!agent) return;
                const result = await mutate(
                  "/agents/" + agent.id + "/token",
                  "POST",
                  { expected_version: agent.version },
                );
                setSecret(
                  typeof result.secret === "string" ? result.secret : "",
                );
                setSecretFor(
                  typeof result.secret === "string" &&
                    typeof result.token_id === "string"
                    ? { agent: agent.id, token: result.token_id }
                    : null,
                );
                await refreshAgents();
                if (result.secret_already_issued)
                  setError(
                    "Токен был выдан ранее. Секрет больше недоступен. Выдайте новый токен.",
                  );
              });
            }}
            onRevokeToken={() =>
              run(async () => {
                if (!agent) return;
                await mutate("/agents/" + agent.id + "/token", "DELETE", {
                  expected_version: agent.version,
                });
                setSecret("");
                await refreshAgents();
              })
            }
            onToggleAccess={() =>
              run(async () => {
                if (!agent) return;
                await mutate("/agents/" + agent.id + "/access", "POST", {
                  expected_version: agent.version,
                  state: agent.state === "active" ? "suspended" : "active",
                });
                await refreshAgents();
              })
            }
            onHideSecret={() => setSecret("")}
          />
        ) : (
          <ProjectsPanel
            project={project}
            sections={sections}
            zone={zone}
            busy={busy}
            archivedView={archivedView}
            onEdit={startEdit}
            onContext={() => void run(openContext)}
            onSections={() => {
              setSectionName("");
              setEditingSection(null);
              setSectionsOpen(true);
            }}
            onComplete={() =>
              void run(async () => {
                if (!project) return;
                const fresh = await openProject(project.id);
                setLife({ action: "complete", tasks: [] });
                setProject(fresh);
              })
            }
            onReopen={() =>
              void run(async () => {
                if (!project) return;
                await openProject(project.id);
                setLife({ action: "reopen", tasks: [] });
              })
            }
            onArchive={() =>
              void run(async () => {
                if (!project) return;
                await openProject(project.id);
                setLife({ action: "archive", tasks: [] });
              })
            }
            onRestore={() =>
              void run(async () => {
                if (!project) return;
                await openProject(project.id);
                setLife({ action: "restore", tasks: [] });
              })
            }
            onCreate={startCreate}
          />
        )}
      </main>
      {formOpen && formDraft && (
        <ProjectForm
          project={formOpen === "edit" ? project : null}
          draft={formDraft}
          zone={zone}
          busy={busy}
          conflict={formConflict}
          onDraft={(draft) => {
            setFormDraft(draft);
            saveProjectDraft(
              formOpen === "edit" && project ? project.id : "new",
              draft,
            );
          }}
          onClose={() => setFormOpen(null)}
          onSubmit={(draft) => run(() => saveProject(draft))}
          onReload={
            project
              ? () =>
                  void run(async () => {
                    const fresh = await openProject(project.id);
                    clearProjectDraft(project.id);
                    setFormDraft(draftFromProject(fresh, zone));
                    setFormConflict("");
                  })
              : undefined
          }
        />
      )}
      {contextOpen && context && viewed && contextDraft && project && (
        <ContextEditor
          projectName={project.name}
          ownerId={session.user_id}
          ownerName={session.name}
          current={context}
          viewed={viewed}
          revisions={revisions}
          draft={contextDraft}
          latest={viewed.version === context.version}
          busy={busy}
          conflict={contextConflict}
          onDraft={(draft) => {
            setContextDraft(draft);
            saveContextDraft(project.id, draft);
          }}
          onSelect={(version) => void run(() => selectRevision(version))}
          onClose={() => setContextOpen(false)}
          onSave={() => run(saveContext)}
          onReload={() =>
            void run(async () => {
              await openContext(true);
            })
          }
        />
      )}
      {sectionsOpen && project && (
        <Modal title="Разделы проекта" onClose={() => setSectionsOpen(false)}>
          <p className="muted">
            Разделы наследуют доступ проекта. Задачи появятся на следующем
            этапе.
          </p>
          {sections.map((section, index) => (
            <div className="pr-line" key={section.id}>
              <strong>{section.name}</strong>
              <button
                type="button"
                className="secondary"
                aria-label="Выше"
                disabled={busy || index === 0 || project.status === "archived"}
                onClick={() => void run(() => moveSection(section, -1))}
              >
                ↑
              </button>
              <button
                type="button"
                className="secondary"
                aria-label="Ниже"
                disabled={
                  busy ||
                  index === sections.length - 1 ||
                  project.status === "archived"
                }
                onClick={() => void run(() => moveSection(section, 1))}
              >
                ↓
              </button>
              <button
                type="button"
                className="secondary"
                disabled={busy || project.status === "archived"}
                onClick={() => {
                  setEditingSection(section);
                  setSectionName(section.name);
                }}
              >
                Изменить
              </button>
              <button
                type="button"
                className="secondary"
                disabled={busy || project.status === "archived"}
                onClick={() => void run(() => archiveSection(section))}
              >
                В архив
              </button>
            </div>
          ))}
          {project.status !== "archived" && (
            <form
              className="pr-form"
              onSubmit={(event) => {
                event.preventDefault();
                void run(editingSection ? renameSection : addSection);
              }}
            >
              <label>
                {editingSection ? "Новое название" : "Новый раздел"}
                <input
                  required
                  maxLength={200}
                  value={sectionName}
                  onChange={(event) => setSectionName(event.target.value)}
                />
              </label>
              <div className="dialog-actions">
                {editingSection && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setEditingSection(null);
                      setSectionName("");
                    }}
                  >
                    Отмена
                  </button>
                )}
                <button disabled={busy}>
                  {editingSection ? "Сохранить" : "Добавить раздел"}
                </button>
              </div>
            </form>
          )}
        </Modal>
      )}
      {life && project && (
        <Modal
          title={
            (life.action === "archive"
              ? "Архивировать"
              : life.action === "restore"
                ? "Восстановить"
                : life.action === "reopen"
                  ? "Открыть заново"
                  : "Завершить") +
            " проект «" +
            project.name +
            "»?"
          }
          onClose={() => setLife(null)}
        >
          {life.action === "archive" && (
            <p>
              Проект можно восстановить из архива. Прежнее состояние сохранится.
            </p>
          )}
          {life.action === "restore" && (
            <p>Проект вернётся с прежним состоянием, разделами и контекстом.</p>
          )}
          <p>
            Открытых задач · {project.task_counts?.open ?? 0}. Их состояние
            сохранится.
          </p>
          {life.tasks.length > 0 && (
            <ul>
              {life.tasks.map((task) => (
                <li key={task.id}>{task.title}</li>
              ))}
            </ul>
          )}
          <div className="dialog-actions">
            <button
              type="button"
              className="secondary"
              onClick={() => setLife(null)}
            >
              Назад
            </button>
            <button
              disabled={busy}
              onClick={() => void run(() => lifecycle(life.action))}
            >
              Подтвердить
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
