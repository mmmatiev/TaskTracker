import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { AgentsPanel } from "./AgentsPanel";
import { api, command, loadPage, loadPages, query, withCursor } from "./api";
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
import { dependentsFrom, emptyFilters, isOpen, todayIso } from "./task";
import { TaskEditor } from "./TaskEditor";
import { CalendarPane, TasksPanel } from "./TasksPanel";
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
  SearchHit,
  Section,
  SectionCreated,
  Session,
  Settings,
  Task,
  TaskFilters,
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

function hashTask() {
  const match = location.hash.match(
    /^#task=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i,
  );
  return match?.[1] ?? null;
}

function waitComplete() {
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return new Promise((resolve) => window.setTimeout(resolve, reduce ? 0 : 420));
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
  const [panel, setPanel] = useState<Panel>("inbox");
  const [search, setSearch] = useState("");
  const [archivedView, setArchivedView] = useState(false);
  const [grantProject, setGrantProject] = useState("");
  const [grantTask, setGrantTask] = useState("");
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
  const [sectionArchive, setSectionArchive] = useState<{
    section: Section;
    tasks: TaskSummary[];
    dest: string;
  } | null>(null);
  const [life, setLife] = useState<{
    action: "complete" | "reopen" | "archive" | "restore";
    tasks: TaskSummary[];
  } | null>(null);
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [tasksCursor, setTasksCursor] = useState<string | null>(null);
  const [allTasks, setAllTasks] = useState<TaskSummary[]>([]);
  const viewSeq = useRef(0);
  const viewPath = useRef("");
  const viewKind = useRef<"tasks" | "search">("tasks");
  const allTasksLoaded = useRef(false);
  const allTasksSeq = useRef(0);
  const [filters, setFilters] = useState<TaskFilters>(emptyFilters());
  const [quick, setQuick] = useState("");
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [doneFolded, setDoneFolded] = useState(false);
  const [completing, setCompleting] = useState<string | null>(null);
  const [focused, setFocused] = useState<string | null>(null);
  const [editor, setEditor] = useState<{
    id: string | null;
    creating: boolean;
    parent_id?: string | null;
    project_id?: string | null;
    section_id?: string | null;
  } | null>(null);
  const [parentChoice, setParentChoice] = useState<{
    task: TaskSummary;
    children: TaskSummary[];
  } | null>(null);
  const [day, setDay] = useState("");
  const [mobilePane, setMobilePane] = useState<"list" | "calendar">("list");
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
  const inboxCount = (
    allTasksLoaded.current ? allTasks : panel === "inbox" ? tasks : []
  ).filter((item) => !item.project_id && isOpen(item)).length;
  const workspace =
    panel === "inbox" ||
    panel === "tasks" ||
    panel === "search" ||
    panel === "projects" ||
    panel === "archive" ||
    panel === "trash";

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

  async function loadAllTasks() {
    const seq = ++allTasksSeq.current;
    const active = await loadPages<TaskSummary>(
      query("/tasks", { limit: "100", lifecycle: "active" }),
    );
    if (seq !== allTasksSeq.current) return active;
    setAllTasks(active);
    allTasksLoaded.current = true;
    return active;
  }

  function viewRequest(
    nextPanel = panel,
    nextProject = projectId,
    nextFilters = filters,
  ) {
    const common = {
      limit: "100",
      q: nextFilters.q.trim() || undefined,
      status:
        nextFilters.status && nextFilters.status !== "open"
          ? nextFilters.status
          : undefined,
      priority: nextFilters.priority || undefined,
      assignee_id: nextFilters.assignee_id || undefined,
    };
    if (
      nextPanel === "search" &&
      nextFilters.q.trim() &&
      !nextFilters.priority
    ) {
      if (nextFilters.project_id === "inbox") {
        return {
          kind: "tasks" as const,
          path: query("/tasks", {
            ...common,
            q: nextFilters.q.trim(),
            lifecycle: "active",
            project_id: "inbox",
          }),
        };
      }
      return {
        kind: "search" as const,
        path: query("/search", {
          limit: "100",
          q: nextFilters.q.trim(),
          types: "task",
          status: common.status,
          assignee_id: common.assignee_id,
          project_id: nextFilters.project_id || undefined,
        }),
      };
    }
    const lifecycle =
      nextPanel === "archive"
        ? "archived"
        : nextPanel === "trash"
          ? "trash"
          : "active";
    const projectFilter =
      nextPanel === "inbox"
        ? "inbox"
        : nextPanel === "projects"
          ? (nextProject ?? undefined)
          : nextFilters.project_id || undefined;
    return {
      kind: "tasks" as const,
      path: query("/tasks", {
        ...common,
        lifecycle,
        project_id: projectFilter,
      }),
    };
  }

  function tasksFromPage(
    kind: "tasks" | "search",
    items: TaskSummary[] | SearchHit[],
  ) {
    if (kind === "search")
      return (items as SearchHit[])
        .map((hit) => hit.task)
        .filter((item): item is TaskSummary => Boolean(item));
    return items as TaskSummary[];
  }

  async function loadViewTasks(
    nextPanel = panel,
    nextProject = projectId,
    nextFilters = filters,
  ) {
    const seq = ++viewSeq.current;
    const request = viewRequest(nextPanel, nextProject, nextFilters);
    viewPath.current = request.path;
    viewKind.current = request.kind;
    let page;
    try {
      page =
        request.kind === "search"
          ? await loadPage<SearchHit>(request.path)
          : await loadPage<TaskSummary>(request.path);
    } catch (caught) {
      if (seq !== viewSeq.current) return [];
      throw caught;
    }
    if (seq !== viewSeq.current) return [];
    const list = tasksFromPage(request.kind, page.items);
    setTasks(list);
    setTasksCursor(page.next_cursor);
    return list;
  }

  async function loadMoreTasks() {
    if (!tasksCursor || !viewPath.current) return;
    const seq = viewSeq.current;
    const path = withCursor(viewPath.current, tasksCursor);
    let page;
    try {
      page =
        viewKind.current === "search"
          ? await loadPage<SearchHit>(path)
          : await loadPage<TaskSummary>(path);
    } catch (caught) {
      if (seq !== viewSeq.current) return;
      throw caught;
    }
    if (seq !== viewSeq.current) return;
    const extra = tasksFromPage(viewKind.current, page.items);
    setTasks((current) => [...current, ...extra]);
    setTasksCursor(page.next_cursor);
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
    await loadViewTasks("projects", id);
    return fresh;
  }

  async function refreshAll() {
    await refreshAgents();
    const all = await refreshProjects();
    if (panel === "agents" || workspace) await loadAllTasks();
    const live = all.filter((item) => item.status !== "archived");
    if (!grantProject && live[0]) setGrantProject(live[0].id);
    if (projectId && all.some((item) => item.id === projectId)) {
      const fresh = await api<Project>("/projects/" + projectId);
      const list = await loadPages<Section>(
        query("/projects/" + projectId + "/sections", { limit: "100" }),
      );
      list.sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
      setProject(fresh);
      setSections(list);
    }
    if (workspace) await loadViewTasks();
  }

  function openTask(id: string) {
    if (id.startsWith("new-child:")) {
      const parent = id.slice("new-child:".length);
      setEditor({
        id: null,
        creating: true,
        parent_id: parent,
        project_id: projectId,
      });
      return;
    }
    setEditor({ id, creating: false });
    if (hashTask() !== id) location.hash = "task=" + id;
  }

  function closeEditor() {
    setEditor(null);
    if (location.hash.startsWith("#task="))
      history.replaceState(null, "", location.pathname + location.search);
  }

  useEffect(() => {
    api<Session>("/session")
      .then(async (value) => {
        setSession(value);
        const config = await refreshAgents();
        const all = await refreshProjects();
        await loadViewTasks("inbox", null, emptyFilters());
        setDay(todayIso(defaultTimeZone(config.timezone)));
        void loadAllTasks().catch((caught: ApiError) => {
          setError(caught.message || "Ошибка соединения.");
        });
        const first = all.find((item) => item.status !== "archived");
        if (first) setGrantProject(first.id);
        const linked = hashTask();
        if (linked) openTask(linked);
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

  useEffect(() => {
    function onHash() {
      const id = hashTask();
      if (id) openTask(id);
    }
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      if (event.key === "Escape" && editor) {
        closeEditor();
        return;
      }
      if (typing || editor || formOpen || contextOpen || sectionsOpen) return;
      if (event.key === "/" && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        document.getElementById("task-search")?.focus();
      }
      if (
        event.key === "q" ||
        event.key === "Q" ||
        event.key === "й" ||
        event.key === "Й"
      ) {
        event.preventDefault();
        document.getElementById("quick-title")?.focus();
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [editor, formOpen, contextOpen, sectionsOpen]);

  function resetSession() {
    setSession(null);
    setSearch("");
    setGrantProject("");
    setGrantTask("");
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
    setTasks([]);
    setTasksCursor(null);
    setAllTasks([]);
    allTasksLoaded.current = false;
    viewSeq.current += 1;
    allTasksSeq.current += 1;
    setEditor(null);
    setPanel("inbox");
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
          ? err.message ||
              "Данные изменились. Обновите список и повторите действие."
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
      const config = await refreshAgents();
      const all = await refreshProjects();
      setDay(todayIso(defaultTimeZone(config.timezone)));
      const first = all.find((item) => item.status !== "archived");
      if (first) setGrantProject(first.id);
      setPanel("inbox");
      await loadViewTasks("inbox", null, filters);
      void loadAllTasks().catch((caught: ApiError) => {
        setError(caught.message || "Ошибка соединения.");
      });
      const linked = hashTask();
      if (linked) openTask(linked);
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
    if (!agent || !id) return;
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

  async function beginArchiveSection(section: Section) {
    if (!project) return;
    const active = await loadPages<TaskSummary>(
      query("/tasks", {
        limit: "100",
        project_id: project.id,
        section_id: section.id,
        lifecycle: "active",
      }),
    );
    const archived = await loadPages<TaskSummary>(
      query("/tasks", {
        limit: "100",
        project_id: project.id,
        section_id: section.id,
        lifecycle: "archived",
      }),
    );
    const trashed = await loadPages<TaskSummary>(
      query("/tasks", {
        limit: "100",
        project_id: project.id,
        section_id: section.id,
        lifecycle: "trash",
      }),
    );
    const affected = [...active, ...archived, ...trashed];
    if (affected.length === 0) {
      if (!window.confirm("Архивировать раздел «" + section.name + "»?"))
        return;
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
      return;
    }
    setSectionArchive({ section, tasks: affected, dest: "" });
  }

  async function confirmArchiveSection() {
    if (!project || !sectionArchive) return;
    if (sectionArchive.tasks.length > 100) {
      setError("Сначала перенесите часть задач. Лимит за раз — 100.");
      return;
    }
    await command<unknown>(
      "/projects/" + project.id + "/sections/" + sectionArchive.section.id,
      "DELETE",
      {
        expected_version: sectionArchive.section.version,
        move_tasks_to_section_id: sectionArchive.dest || null,
        expected_task_versions: sectionArchive.tasks.map((task) => ({
          id: task.id,
          version: task.version,
        })),
      },
      session?.csrf_token,
    );
    setSectionArchive(null);
    await openProject(project.id);
  }

  async function switchPanel(next: Panel) {
    setPanel(next);
    if (next === "projects") {
      const first = projects.find((item) =>
        archivedView ? item.status === "archived" : item.status !== "archived",
      );
      if (first) await openProject(first.id);
      else {
        setProject(null);
        setProjectId(null);
        setSections([]);
        setTasks([]);
        setTasksCursor(null);
      }
      if (!allTasksLoaded.current) await loadAllTasks();
      return;
    }
    if (
      next === "inbox" ||
      next === "tasks" ||
      next === "search" ||
      next === "archive" ||
      next === "trash"
    ) {
      await loadViewTasks(next, projectId, filters);
      if (!allTasksLoaded.current) await loadAllTasks();
    }
    if (next === "agents") await loadAllTasks();
  }

  async function createQuick() {
    const title = quick.trim();
    if (!title) return;
    const created = await command<Task>(
      "/tasks",
      "POST",
      {
        title,
        project_id: panel === "projects" ? projectId : null,
      },
      session?.csrf_token,
    );
    if (!created?.id) throw new Error("Не удалось создать задачу.");
    setQuick("");
    await loadViewTasks();
    if (allTasksLoaded.current) await loadAllTasks();
    if (projectId && panel === "projects") await openProject(projectId);
    return created;
  }

  async function completeFromList(task: TaskSummary) {
    if (task.status === "done" || task.status === "cancelled") {
      await command<Task>(
        "/tasks/" + task.id + "/lifecycle",
        "POST",
        { expected_version: task.version, action: "reopen" },
        session?.csrf_token,
      );
      await refreshAll();
      return;
    }
    setCompleting(task.id);
    await waitComplete();
    try {
      await command<Task>(
        "/tasks/" + task.id + "/lifecycle",
        "POST",
        { expected_version: task.version, action: "complete" },
        session?.csrf_token,
      );
    } catch (caught) {
      const err = caught as ApiError;
      if (err.code === "DEPENDENTS_OPEN") {
        const listed = dependentsFrom(err.details);
        const children =
          listed.length > 0
            ? listed
            : (
                await loadPages<TaskSummary>(
                  query("/tasks", {
                    limit: "100",
                    parent_id: task.id,
                    lifecycle: "active",
                  }),
                )
              ).filter(isOpen);
        setParentChoice({ task, children });
        setCompleting(null);
        return;
      }
      setCompleting(null);
      throw caught;
    }
    setCompleting(null);
    await refreshAll();
  }

  async function finishParent(policy: "leave_open" | "complete_parent_only") {
    if (!parentChoice) return;
    await command<Task>(
      "/tasks/" + parentChoice.task.id + "/lifecycle",
      "POST",
      {
        expected_version: parentChoice.task.version,
        action: "complete",
        active_children_policy: policy,
      },
      session?.csrf_token,
    );
    setParentChoice(null);
    await refreshAll();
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
        : panel === "inbox"
          ? "ВХОДЯЩИЕ"
          : panel === "tasks"
            ? "ВСЕ ЗАДАЧИ"
            : panel === "search"
              ? "ПОИСК"
              : panel === "archive"
                ? "АРХИВ ЗАДАЧ"
                : panel === "trash"
                  ? "КОРЗИНА"
                  : archivedView
                    ? "АРХИВ"
                    : "ПРОЕКТЫ";

  const listTitle =
    panel === "inbox"
      ? "Входящие"
      : panel === "tasks"
        ? "Все задачи"
        : panel === "search"
          ? "Поиск"
          : panel === "archive"
            ? "Архив задач"
            : panel === "trash"
              ? "Корзина"
              : (project?.name ?? "Проект");
  const listSubtitle =
    panel === "inbox"
      ? "Личные записи без проекта · " + inboxCount
      : "Открытых · " +
        tasks.filter(isOpen).length +
        " · всего · " +
        tasks.length;

  const taskList = (
    <TasksPanel
      title={listTitle}
      subtitle={listSubtitle}
      panel={panel}
      tasks={tasks}
      sections={panel === "projects" ? sections : []}
      projects={projects}
      agents={agents}
      session={session}
      zone={zone}
      busy={busy}
      filters={filters}
      collapsed={collapsed}
      doneFolded={doneFolded}
      completing={completing}
      focused={focused}
      quick={quick}
      writable={
        panel !== "archive" &&
        panel !== "trash" &&
        (panel !== "projects" || project?.status !== "archived")
      }
      showSections={panel === "projects"}
      hasMore={Boolean(tasksCursor)}
      onFilters={(next) => {
        setFilters(next);
        void run(() =>
          loadViewTasks(panel, projectId, next).then(() => undefined),
        );
      }}
      onQuick={setQuick}
      onCreate={() =>
        void run(async () => {
          await createQuick();
        })
      }
      onOpen={openTask}
      onComplete={(task) => void run(() => completeFromList(task))}
      onToggle={(id) => {
        setCollapsed((current) => {
          const next = new Set(current);
          if (next.has(id)) next.delete(id);
          else next.add(id);
          return next;
        });
      }}
      onFoldDone={() => setDoneFolded((value) => !value)}
      onFocus={setFocused}
      onMore={() => void run(() => loadMoreTasks())}
    />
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
            className={panel === "inbox" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("inbox"))}
          >
            ▤　Входящие · {inboxCount}
          </button>
          <button
            className={panel === "tasks" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("tasks"))}
          >
            ☰　Все задачи
          </button>
          <button
            className={panel === "search" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("search"))}
          >
            ⌕　Поиск
          </button>
          <button
            className={
              panel === "projects" && !archivedView ? "nav active" : "nav"
            }
            onClick={() => {
              setArchivedView(false);
              void run(() => switchPanel("projects"));
            }}
          >
            ▤　Проекты
          </button>
          <button
            className={panel === "archive" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("archive"))}
          >
            Архив задач
          </button>
          <button
            className={panel === "trash" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("trash"))}
          >
            Корзина
          </button>
          <button
            className={panel === "agents" ? "nav active" : "nav"}
            onClick={() => void run(() => switchPanel("agents"))}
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
                  {" · "}
                  {item.task_counts?.done ?? 0}/{item.task_counts?.total ?? 0}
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
                setTasks([]);
                setTasksCursor(null);
              }
            }}
          >
            {archivedView ? "К проектам" : "Архив проектов"}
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
                      title?: string;
                      priority?: string;
                      project_id?: string;
                      status?: string;
                      context_version?: number;
                      task_id?: string;
                    };
                    if (data.id && data.title && data.priority) {
                      openTask(data.id);
                    } else if (data.task_id) {
                      openTask(data.task_id);
                    } else if (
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
        {workspace && (
          <div className="mobile-switch">
            <button
              type="button"
              className={mobilePane === "list" ? "" : "secondary"}
              onClick={() => setMobilePane("list")}
            >
              Список
            </button>
            <button
              type="button"
              className={mobilePane === "calendar" ? "" : "secondary"}
              onClick={() => setMobilePane("calendar")}
            >
              Календарь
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
            tasks={allTasks}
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
            selectedTask={
              allTasks.some((item) => item.id === grantTask) ? grantTask : ""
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
            onSelectTask={setGrantTask}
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
          <div className={"workspace " + mobilePane}>
            <div className="list-pane">
              {panel === "projects" ? (
                <ProjectsPanel
                  project={project}
                  sections={sections}
                  tasks={tasks}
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
                      const open = tasks.filter(isOpen);
                      setLife({ action: "complete", tasks: open });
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
                      setLife({
                        action: "archive",
                        tasks: tasks.filter(isOpen),
                      });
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
                >
                  {project ? taskList : null}
                </ProjectsPanel>
              ) : (
                taskList
              )}
            </div>
            <CalendarPane
              day={day || todayIso(zone)}
              zone={zone}
              tasks={allTasks}
              onDay={setDay}
              onOpen={openTask}
            />
          </div>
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
            Разделы наследуют доступ проекта. Задачи раздела можно перенести при
            архивировании.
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
                onClick={() => void run(() => beginArchiveSection(section))}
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
      {sectionArchive && project && (
        <Modal
          title={"Архивировать раздел «" + sectionArchive.section.name + "»?"}
          onClose={() => setSectionArchive(null)}
        >
          {sectionArchive.tasks.length > 100 ? (
            <p>Сначала перенесите часть задач. Лимит за раз — 100.</p>
          ) : (
            <label>
              Куда перенести задачи · {sectionArchive.tasks.length}
              <select
                value={sectionArchive.dest}
                onChange={(event) =>
                  setSectionArchive({
                    ...sectionArchive,
                    dest: event.target.value,
                  })
                }
              >
                <option value="">Без раздела</option>
                {sections
                  .filter((item) => item.id !== sectionArchive.section.id)
                  .map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <div className="dialog-actions">
            <button
              type="button"
              className="secondary"
              onClick={() => setSectionArchive(null)}
            >
              Назад
            </button>
            {sectionArchive.tasks.length <= 100 && (
              <button
                disabled={busy}
                onClick={() => void run(confirmArchiveSection)}
              >
                Архивировать
              </button>
            )}
          </div>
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
            Открытых задач · {project.task_counts?.open ?? life.tasks.length}.
            Их состояние сохранится.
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
      {parentChoice && (
        <Modal title="Открытые подзадачи" onClose={() => setParentChoice(null)}>
          <p>
            У задачи «{parentChoice.task.title}» есть открытые подзадачи.
            Выберите действие.
          </p>
          <ul>
            {parentChoice.children.map((item) => (
              <li key={item.id}>{item.title}</li>
            ))}
          </ul>
          <div className="dialog-actions">
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => void run(() => finishParent("leave_open"))}
            >
              Оставить родителя открытым
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                void run(() => finishParent("complete_parent_only"))
              }
            >
              Завершить только родителя
            </button>
          </div>
        </Modal>
      )}
      {editor && (
        <TaskEditor
          key={editor.id ?? "new-child:" + editor.parent_id}
          taskId={editor.id}
          creating={editor.creating}
          seed={{
            project_id:
              editor.project_id ?? (panel === "projects" ? projectId : null),
            section_id: editor.section_id ?? null,
            parent_id: editor.parent_id ?? null,
          }}
          csrf={session.csrf_token}
          zone={zone}
          session={session}
          projects={projects}
          agents={agents}
          busy={busy}
          onBusy={setBusy}
          onClose={closeEditor}
          onChanged={refreshAll}
          onOpen={openTask}
          onRetry={(retry) => setPending(() => retry)}
        />
      )}
    </div>
  );
}
