import { AttentionPanel } from "./AttentionPanel";
import { PlanningSettings } from "./PlanningSettings";
import { useWorkspaceEvents } from "./useWorkspaceEvents";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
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
import { Icon, Mark } from "./icons";
import { LoginScreen } from "./LoginScreen";
import { Modal } from "./Modal";
import {
  loadSplit,
  loadTheme,
  resolvedTheme,
  saveSplit,
  saveTheme,
  subscribeTheme,
  type ThemeChoice,
} from "./prefs";
import { draftFromProject, ProjectForm } from "./ProjectForm";
import { ProjectsPanel } from "./ProjectsPanel";
import { SettingsPanel } from "./SettingsPanel";
import {
  dependentsFrom,
  emptyFilters,
  isOpen,
  projectColor,
  todayIso,
} from "./task";
import { TaskEditor } from "./TaskEditor";
import { CalendarView } from "./CalendarView";
import { TasksPanel } from "./TasksPanel";
import { defaultTimeZone, dueFromDraft, formatDay } from "./time";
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
  ViewMode,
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
  const [panel, setPanel] = useState<Panel>("today");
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
    task: Pick<TaskSummary, "id" | "version" | "title">;
    children: TaskSummary[];
  } | null>(null);
  const [day, setDay] = useState("");
  const [mode, setMode] = useState<ViewMode>("both");
  const [navOpen, setNavOpen] = useState(false);
  const [railCollapsed, setRailCollapsed] = useState(false);
  const [projectsFolded, setProjectsFolded] = useState(false);
  const [themeChoice, setThemeChoice] = useState<ThemeChoice>(() =>
    loadTheme(),
  );
  const [resolved, setResolved] = useState<"light" | "dark">(() =>
    resolvedTheme(loadTheme()),
  );
  const [split, setSplit] = useState(() => loadSplit());
  const [keysOpen, setKeysOpen] = useState(false);
  const [focusTarget, setFocusTarget] = useState<
    "quick-title" | "task-search" | null
  >(null);
  const [narrow, setNarrow] = useState(
    () => window.matchMedia("(max-width: 980px)").matches,
  );
  const [tiny, setTiny] = useState(
    () => window.matchMedia("(max-width: 740px)").matches,
  );
  const railRef = useRef<HTMLElement>(null);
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
  const inboxCount = settings?.inbox_open_count ?? 0;
  const workspace =
    panel === "today" ||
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
    return active;
  }

  function viewRequest(
    nextPanel = panel,
    nextProject = projectId,
    nextFilters = filters,
    nextDay = day,
    nextZone = zone,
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
    if (nextPanel === "today") {
      return {
        kind: "tasks" as const,
        path: query("/tasks", {
          limit: "100",
          lifecycle: "active",
          day: nextDay || todayIso(nextZone),
          timezone: nextZone,
        }),
      };
    }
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
    nextDay = day,
    nextZone = zone,
  ) {
    const seq = ++viewSeq.current;
    const request = viewRequest(
      nextPanel,
      nextProject,
      nextFilters,
      nextDay,
      nextZone,
    );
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
    setLastRefresh(new Date());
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
    setNavOpen(false);
    await loadViewTasks("projects", id);
    return fresh;
  }

  const [planningTask, setPlanningTask] = useState<Task | null>(null);
  const [calendarRevision, setCalendarRevision] = useState(0);
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null);
  const offline = useWorkspaceEvents(Boolean(session), () => {
    if (panel === "settings") return Promise.resolve(true);
    return refreshAll()
      .then(() => true)
      .catch((err: ApiError) => {
        if (err.status === 401) resetSession();
        else setError(err.message);
        return false;
      });
  });
  async function refreshAll() {
    setCalendarRevision((v) => v + 1);
    const config = await refreshAgents();
    const all = await refreshProjects();
    if (panel === "agents") await loadAllTasks();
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
    if (workspace)
      await loadViewTasks(
        panel,
        projectId,
        filters,
        day,
        defaultTimeZone(config.timezone),
      );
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
        const today = todayIso(defaultTimeZone(config.timezone));
        setDay(today);
        await loadViewTasks(
          "today",
          null,
          emptyFilters(),
          today,
          defaultTimeZone(config.timezone),
        );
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
    const wide = window.matchMedia("(max-width: 980px)");
    const phone = window.matchMedia("(max-width: 740px)");
    const sync = () => {
      setNarrow(wide.matches);
      setTiny(phone.matches);
      if (!wide.matches) setNavOpen(false);
    };
    wide.addEventListener("change", sync);
    phone.addEventListener("change", sync);
    return () => {
      wide.removeEventListener("change", sync);
      phone.removeEventListener("change", sync);
    };
  }, []);

  useEffect(() => subscribeTheme(setResolved), []);

  useEffect(() => {
    if (!focusTarget) return;
    const node = document.getElementById(focusTarget);
    if (!node) return;
    node.focus();
    setFocusTarget(null);
  }, [focusTarget, panel, mode, tasks, projectId]);

  useEffect(() => {
    const node = railRef.current;
    if (!node) return;
    const locked = narrow ? !navOpen : railCollapsed;
    if (locked) node.setAttribute("inert", "");
    else node.removeAttribute("inert");
  }, [narrow, navOpen, railCollapsed, session]);

  useEffect(() => {
    if (!session) {
      document.title = "Вход · Axis Vector";
      return;
    }
    const title =
      panel === "today"
        ? !day || day === todayIso(zone)
          ? "Сегодня"
          : formatDay(day, true)
        : panel === "projects"
          ? (project?.name ?? (archivedView ? "Архив проектов" : "Проекты"))
          : panel === "inbox"
            ? "Входящие"
            : panel === "tasks"
              ? "Все задачи"
              : panel === "search"
                ? "Поиск"
                : panel === "archive"
                  ? "Архив"
                  : panel === "trash"
                    ? "Корзина"
                    : panel === "agents"
                      ? "Агенты"
                      : "Настройки";
    document.title = title + " — Axis Vector";
  }, [session, panel, day, zone, project, archivedView]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (!session) return;
      const target = event.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable);
      const dialog =
        editor ||
        formOpen ||
        contextOpen ||
        sectionsOpen ||
        sectionArchive ||
        life ||
        parentChoice ||
        keysOpen;
      if (event.key === "Escape" && editor) {
        closeEditor();
        return;
      }
      if (event.key === "Escape" && keysOpen) {
        setKeysOpen(false);
        return;
      }
      if (event.key === "Escape" && navOpen && !dialog) {
        setNavOpen(false);
        return;
      }
      if (typing || dialog) return;
      if (event.key === "/" && !event.ctrlKey && !event.metaKey) {
        event.preventDefault();
        setNavOpen(false);
        if (panel !== "search") void run(() => switchPanel("search"));
        setFocusTarget("task-search");
        return;
      }
      if (
        event.key === "q" ||
        event.key === "Q" ||
        event.key === "й" ||
        event.key === "Й"
      ) {
        event.preventDefault();
        const shown = tiny && mode === "both" ? "list" : mode;
        const quickHidden =
          panel === "agents" ||
          panel === "settings" ||
          panel === "archive" ||
          panel === "trash" ||
          (panel === "projects" && project?.status === "archived") ||
          (panel === "today" && shown === "calendar");
        if (quickHidden) {
          setPanel("today");
          setMode(tiny ? "list" : "both");
          if (!day) setDay(todayIso(zone));
          void run(async () => {
            await loadViewTasks("today");
          });
        }
        setNavOpen(false);
        setFocusTarget("quick-title");
      }
    }
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [
    editor,
    formOpen,
    contextOpen,
    sectionsOpen,
    sectionArchive,
    life,
    parentChoice,
    keysOpen,
    navOpen,
    panel,
    mode,
    tiny,
    zone,
    day,
    project,
    session,
    filters,
    pending,
  ]);

  function resetSession() {
    setSession(null);
    setPlanningTask(null);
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
    viewSeq.current += 1;
    allTasksSeq.current += 1;
    setEditor(null);
    setPanel("today");
    setNavOpen(false);
    setMode("both");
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
      const today = todayIso(defaultTimeZone(config.timezone));
      const nextZone = defaultTimeZone(config.timezone);
      setDay(today);
      const first = all.find((item) => item.status !== "archived");
      if (first) setGrantProject(first.id);
      setPanel("today");
      setMode("both");
      await loadViewTasks("today", null, emptyFilters(), today, nextZone);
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
    setNavOpen(false);
    if (next === "today") {
      const today = todayIso(zone);
      setDay(today);
      setMode("both");
      await loadViewTasks("today", projectId, filters, today, zone);
      return;
    }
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
        ...(panel === "today" && day ? { plan_date: day } : {}),
      },
      session?.csrf_token,
    );
    if (!created?.id) throw new Error("Не удалось создать задачу.");
    setQuick("");
    await Promise.all([loadViewTasks(), refreshAgents()]);
    if (projectId && panel === "projects") await openProject(projectId);
    return created;
  }

  async function toggleCompletion(
    task: Pick<TaskSummary, "id" | "version" | "title" | "status">,
  ) {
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

  const clockToday = todayIso(zone);
  const shownMode: ViewMode = tiny && mode === "both" ? "list" : mode;
  const pageTitle =
    panel === "today"
      ? !day || day === clockToday
        ? "Сегодня"
        : formatDay(day, true)
      : panel === "inbox"
        ? "Входящие"
        : panel === "tasks"
          ? "Все задачи"
          : panel === "search"
            ? "Поиск"
            : panel === "archive"
              ? "Архив"
              : panel === "trash"
                ? "Корзина"
                : panel === "agents"
                  ? "Агенты"
                  : panel === "settings"
                    ? "Настройки"
                    : archivedView
                      ? "Архив проектов"
                      : (project?.name ?? "Проекты");
  const pageHint =
    panel === "today" && (!day || day === clockToday)
      ? formatDay(day || clockToday, true)
      : "";
  const todayCurrent = panel === "today" && (!day || day === clockToday);
  const frameClass =
    "frame" +
    (narrow
      ? navOpen
        ? " mobile-open"
        : " mini"
      : railCollapsed
        ? " mini"
        : "");
  const initial = session.name.trim().slice(0, 1).toUpperCase() || "А";
  const listSubtitle =
    panel === "today"
      ? "План и сроки на выбранный день"
      : panel === "inbox"
        ? "Личные записи без проекта · " + inboxCount
        : "Открытых · " +
          tasks.filter(isOpen).length +
          " · всего · " +
          tasks.length;
  function toggleNav() {
    if (narrow) setNavOpen((value) => !value);
    else setRailCollapsed((value) => !value);
  }
  function focusQuick() {
    const quickHidden =
      panel === "agents" ||
      panel === "settings" ||
      panel === "archive" ||
      panel === "trash" ||
      (panel === "projects" && project?.status === "archived") ||
      (panel === "today" && shownMode === "calendar");
    if (quickHidden) {
      setPanel("today");
      setMode(tiny ? "list" : "both");
      if (!day) setDay(clockToday);
      void run(async () => {
        await loadViewTasks("today");
      });
    }
    setNavOpen(false);
    setFocusTarget("quick-title");
  }
  function beginSplit(event: ReactPointerEvent<HTMLButtonElement>) {
    const handle = event.currentTarget;
    const work = handle.parentElement;
    if (!work) return;
    handle.setPointerCapture(event.pointerId);
    const move = (ev: PointerEvent) => {
      if (!handle.hasPointerCapture(ev.pointerId)) return;
      const box = work.getBoundingClientRect();
      if (!box.width) return;
      const min = Math.max(30, Math.ceil(31800 / box.width));
      const raw = ((ev.clientX - box.left) / box.width) * 100;
      const next = Math.max(min, Math.min(100 - min, raw));
      setSplit(Math.round(next * 10) / 10);
    };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
      handle.removeEventListener("pointercancel", up);
      setSplit((value) => saveSplit(value));
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
    handle.addEventListener("pointercancel", up);
  }

  const taskList = (
    <TasksPanel
      title={pageTitle}
      subtitle={listSubtitle}
      panel={panel}
      tasks={tasks}
      sections={panel === "projects" ? sections : []}
      projects={projects}
      agents={agents}
      session={session}
      zone={zone}
      day={day || clockToday}
      today={clockToday}
      showDayNav={panel === "today" && shownMode === "list"}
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
      onDay={(next) => {
        setDay(next);
        if (panel === "today")
          void run(() =>
            loadViewTasks("today", projectId, filters, next, zone).then(
              () => undefined,
            ),
          );
      }}
      onFilters={(next) => {
        setFilters(next);
        if (panel === "today") return;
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
      onComplete={(task) => void run(() => toggleCompletion(task))}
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
    <div className={frameClass}>
      {narrow && navOpen && (
        <button
          type="button"
          className="veil"
          aria-label="Закрыть меню"
          onClick={() => setNavOpen(false)}
        />
      )}
      <aside className="rail" ref={railRef}>
        <div className="brand">
          <Mark />
          Axis Vector
          <button
            type="button"
            className="ib"
            aria-label={railCollapsed ? "Показать меню" : "Свернуть меню"}
            onClick={toggleNav}
          >
            <Icon name="sidebar" />
          </button>
        </div>
        <button type="button" className="new" id="start" onClick={focusQuick}>
          <Icon name="plus" size={19} />
          Добавить задачу
          <kbd>Q</kbd>
        </button>
        <nav aria-label="Навигация">
          <button
            type="button"
            className={panel === "search" ? "nav active" : "nav"}
            aria-current={panel === "search" ? "page" : undefined}
            onClick={() => {
              setFocusTarget("task-search");
              void run(() => switchPanel("search"));
            }}
          >
            <Icon name="search" size={18} />
            Поиск
            <kbd>/</kbd>
          </button>
          <button
            type="button"
            className={todayCurrent ? "nav active" : "nav"}
            aria-current={todayCurrent ? "page" : undefined}
            onClick={() => void run(() => switchPanel("today"))}
          >
            <Icon name="sun" size={18} />
            Сегодня
          </button>
          <button
            type="button"
            className={panel === "inbox" ? "nav active" : "nav"}
            aria-current={panel === "inbox" ? "page" : undefined}
            onClick={() => void run(() => switchPanel("inbox"))}
          >
            <Icon name="inbox" size={18} />
            Входящие
            {inboxCount > 0 && <span className="num">{inboxCount}</span>}
          </button>
          <button
            type="button"
            className={panel === "tasks" ? "nav active" : "nav"}
            aria-current={panel === "tasks" ? "page" : undefined}
            onClick={() => void run(() => switchPanel("tasks"))}
          >
            <Icon name="list-todo" size={18} />
            Все задачи
          </button>
          <button
            type="button"
            className={panel === "agents" ? "nav active" : "nav"}
            aria-current={panel === "agents" ? "page" : undefined}
            onClick={() => void run(() => switchPanel("agents"))}
          >
            <Icon name="bot" size={18} />
            Агенты
          </button>
          <div className="projhead">
            <button
              type="button"
              className="fold"
              aria-expanded={!projectsFolded}
              onClick={() => setProjectsFolded((value) => !value)}
            >
              <Icon
                name={projectsFolded ? "chevron-right" : "chevron-down"}
                size={14}
              />
              Проекты
            </button>
            <button
              type="button"
              className="ib"
              aria-label="Добавить проект"
              disabled={busy}
              onClick={() => {
                setNavOpen(false);
                startCreate();
              }}
            >
              <Icon name="plus" />
            </button>
          </div>
          {!projectsFolded && (
            <>
              <label className="search-label rail-search">
                Поиск проектов
                <input
                  value={search}
                  maxLength={200}
                  placeholder="Название или цель"
                  onChange={(event) => setSearch(event.target.value)}
                />
              </label>
              {visibleProjects.length === 0 && (
                <p className="muted rail-empty">
                  {archivedView ? "В архиве пусто" : "Нет проектов"}
                </p>
              )}
              {visibleProjects.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={
                    panel === "projects" && projectId === item.id
                      ? "nav active"
                      : "nav"
                  }
                  aria-current={
                    panel === "projects" && projectId === item.id
                      ? "page"
                      : undefined
                  }
                  title={
                    item.name +
                    " · " +
                    (item.task_counts?.done ?? 0) +
                    "/" +
                    (item.task_counts?.total ?? 0)
                  }
                  onClick={() =>
                    void run(async () => {
                      await openProject(item.id);
                    })
                  }
                >
                  <i
                    className="dot"
                    style={{ background: projectColor(item.id) }}
                  />
                  {item.name}
                </button>
              ))}
              <button
                type="button"
                className={archivedView ? "nav active" : "nav"}
                onClick={() => {
                  const next = !archivedView;
                  setArchivedView(next);
                  setPanel("projects");
                  setNavOpen(false);
                  const first = projects.find((item) =>
                    next
                      ? item.status === "archived"
                      : item.status !== "archived",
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
                <Icon name="archive" size={18} />
                {archivedView ? "К проектам" : "Архив проектов"}
              </button>
            </>
          )}
        </nav>
        <div className="foot">
          <button
            type="button"
            className={panel === "archive" ? "nav active" : "nav"}
            aria-current={panel === "archive" ? "page" : undefined}
            onClick={() => void run(() => switchPanel("archive"))}
          >
            <Icon name="archive" size={18} />
            Архив
          </button>
          <button
            type="button"
            className={panel === "trash" ? "nav active" : "nav"}
            aria-current={panel === "trash" ? "page" : undefined}
            onClick={() => void run(() => switchPanel("trash"))}
          >
            <Icon name="trash" size={18} />
            Корзина
          </button>
          <button
            type="button"
            className={panel === "settings" ? "nav active" : "nav"}
            aria-current={panel === "settings" ? "page" : undefined}
            onClick={() => {
              setSecret("");
              setSecretFor(null);
              setNavOpen(false);
              setPanel("settings");
            }}
          >
            <Icon name="settings" size={18} />
            Настройки
          </button>
          <div className="me">
            <b>{initial}</b>
            <div>
              {session.name}
              <small>Владелец</small>
            </div>
            <button
              type="button"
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
        </div>
      </aside>
      <div className="main-col">
        <header className="top">
          <button
            type="button"
            className="ib rail-toggle"
            aria-label="Показать меню"
            onClick={toggleNav}
          >
            <Icon name="sidebar" />
          </button>
          <div className="top-title">
            <h1>{pageTitle}</h1>
            {pageHint ? <span>{pageHint}</span> : null}
          </div>
          <div className="tools">
            {panel === "today" && (
              <div className="modes" role="group" aria-label="Режим просмотра">
                {(
                  [
                    ["list", "list", "Список"],
                    ["both", "columns", "Вместе"],
                    ["calendar", "calendar", "Календарь"],
                  ] as const
                )
                  .filter((item) => !tiny || item[0] !== "both")
                  .map(([id, icon, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-label={label}
                      title={label}
                      aria-pressed={shownMode === id}
                      onClick={() => setMode(id)}
                    >
                      <Icon name={icon} size={16} />
                      <span>{label}</span>
                    </button>
                  ))}
              </div>
            )}
            <button
              type="button"
              className="ib fast"
              aria-label="Новая задача"
              onClick={focusQuick}
            >
              <Icon name="plus" />
            </button>
            <button
              type="button"
              className="ib"
              aria-label={
                resolved === "dark"
                  ? "Включить светлую тему"
                  : "Включить тёмную тему"
              }
              title={
                resolved === "dark"
                  ? "Включить светлую тему"
                  : "Включить тёмную тему"
              }
              onClick={() => {
                const next = resolved === "dark" ? "light" : "dark";
                setThemeChoice(next);
                saveTheme(next);
              }}
            >
              <Icon name={resolved === "dark" ? "sun" : "moon"} size={18} />
            </button>
            <button
              type="button"
              className="ib keytip"
              aria-label="Горячие клавиши"
              title="Горячие клавиши"
              onClick={() => setKeysOpen(true)}
            >
              <Icon name="keyboard" />
            </button>
          </div>
        </header>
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
        {offline && (
          <div role="status" className="error banner">
            Связь прервана. Данные могут устареть.{" "}
            {lastRefresh &&
              "Последнее обновление в " +
                lastRefresh.toLocaleTimeString("ru-RU")}
          </div>
        )}
        {error && (
          <div role="alert" className="error banner">
            {error}{" "}
            <button className="link" onClick={() => run(refreshAll)}>
              Обновить
            </button>
          </div>
        )}
        {panel === "today" && (
          <AttentionPanel
            projects={projects}
            session={session}
            zone={zone}
            revision={calendarRevision}
            onOpen={openTask}
            onChanged={refreshAll}
          />
        )}
        {panel === "settings" ? (
          <div className="content">
            {settings && (
              <PlanningSettings
                settings={settings}
                csrf={session.csrf_token}
                onChanged={refreshAll}
              />
            )}
            <SettingsPanel
              currentPassword={currentPassword}
              newPassword={newPassword}
              busy={busy}
              theme={themeChoice}
              split={split}
              onCurrent={setCurrentPassword}
              onNew={setNewPassword}
              onTheme={(next) => {
                setThemeChoice(next);
                saveTheme(next);
              }}
              onSplit={(next) => setSplit(saveSplit(next))}
              onKeys={() => setKeysOpen(true)}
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
          </div>
        ) : panel === "agents" ? (
          <div className="content">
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
                  !window.confirm(
                    "Смена роли отзовёт текущий токен. Продолжить?",
                  )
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
          </div>
        ) : (
          <div
            className={
              "work" +
              (panel === "today" && shownMode === "both" ? " split" : "")
            }
            style={{ ["--ratio" as string]: split + "%" }}
            data-mode={panel === "today" ? shownMode : "list"}
          >
            {(panel !== "today" || shownMode !== "calendar") && (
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
            )}
            {panel === "today" && shownMode === "both" && (
              <button
                type="button"
                className="split-handle"
                role="separator"
                aria-orientation="vertical"
                aria-label="Ширина списка"
                title="Изменить ширину панелей"
                aria-valuemin={30}
                aria-valuemax={70}
                aria-valuenow={Math.round(split)}
                onPointerDown={beginSplit}
                onDoubleClick={() => {
                  setSplit(48);
                  saveSplit(48);
                }}
                onKeyDown={(event) => {
                  if (!["ArrowLeft", "ArrowRight", "Enter"].includes(event.key))
                    return;
                  event.preventDefault();
                  const next =
                    event.key === "Enter"
                      ? 48
                      : split + (event.key === "ArrowRight" ? 3 : -3);
                  setSplit(saveSplit(Math.max(30, Math.min(70, next))));
                }}
              />
            )}
            {panel === "today" && shownMode !== "list" && settings && (
              <CalendarView
                agents={agents}
                onToggleTask={(task) => void run(() => toggleCompletion(task))}
                session={session}
                settings={settings}
                revision={calendarRevision}
                day={day || clockToday}
                onDay={(next) => {
                  setDay(next);
                  void run(() =>
                    loadViewTasks("today", projectId, filters, next, zone).then(
                      () => undefined,
                    ),
                  );
                }}
                onOpen={openTask}
                onChanged={refreshAll}
                planningTask={planningTask}
                onPlanned={() => setPlanningTask(null)}
              />
            )}
          </div>
        )}
      </div>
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
      {keysOpen && (
        <Modal title="Быстрые действия" onClose={() => setKeysOpen(false)}>
          <p className="keyrow">
            Новая задача
            <kbd>Q</kbd>
          </p>
          <p className="keyrow">
            Поиск
            <kbd>/</kbd>
          </p>
          <p className="keyrow">
            Открыть задачу в фокусе
            <kbd>Пробел</kbd>
          </p>
          <p className="keyrow">
            Закрыть карточку или меню
            <kbd>Esc</kbd>
          </p>
          <p className="keyrow">
            Ширина списка на разделителе
            <kbd>← →</kbd>
          </p>
        </Modal>
      )}
      {editor && (
        <TaskEditor
          key={editor.id ?? "new-child:" + editor.parent_id}
          onPlan={(task) => {
            closeEditor();
            setPlanningTask(task);
            setDay(task.plan_date || clockToday);
            void run(async () => {
              await loadViewTasks(
                "today",
                null,
                filters,
                task.plan_date || clockToday,
              );
            });
            setMode(tiny ? "calendar" : "both");
            setPanel("today");
          }}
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
