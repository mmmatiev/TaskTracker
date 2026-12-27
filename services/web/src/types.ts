export type Session = {
  user_id: string;
  workspace_id: string;
  name: string;
  csrf_token: string;
};

export type Grant = {
  permission: string;
  effect: "allow" | "deny";
  scope: { type: string; id: string };
};

export type Agent = {
  id: string;
  name: string;
  role: "viewer" | "executor";
  state: string;
  version: number;
  token_id: string | null;
  grants: Grant[];
};

export type Settings = {
  inbox_open_count?: number;
  workspace_version: number;
  agents_suspended: boolean;
  timezone?: string;
  week_start?: number;
  version?: number;
};

export type BusyRange = { start_at: string; end_at: string };

export type BusySchedule = {
  timezone: string;
  from_at: string;
  until_at: string;
  busy: BusyRange[];
  next_cursor: string | null;
  truncated: boolean;
  as_of: string;
};

export type Due =
  | { kind: "date"; date: string; timezone: string }
  | { kind: "datetime"; at: string };

export type ProjectStatus = "active" | "completed" | "archived";

export type Project = {
  id: string;
  name: string;
  goal: string;
  description_md: string;
  status: ProjectStatus;
  due: Due | null;
  version: number;
  context_version: number;
  task_counts: { total: number; done: number; open: number };
  created_at: string;
  updated_at: string;
};

export type TaskStatus =
  | "planned"
  | "working"
  | "paused"
  | "blocked"
  | "review"
  | "done"
  | "cancelled";

export type Priority = "P1" | "P2" | "P3" | "P4";

export type TaskSummary = {
  id: string;
  title: string;
  status: string;
  priority: string;
  project_id: string | null;
  section_id: string | null;
  parent_id: string | null;
  assignee_id: string | null;
  plan_date: string | null;
  due: Due | null;
  version: number;
  active_attempt_id: string | null;
  updated_at: string;
};

export type Task = TaskSummary & {
  description_md: string;
  blocked_reason: string | null;
  completed_at: string | null;
  available_from: Due | null;
  links: Source[];
  series_id: string | null;
  series_local_date: string | null;
  archived_at: string | null;
  trashed_at: string | null;
  created_by: string;
  created_at: string;
  children_progress: { done: number; total: number };
  plan_interval: unknown | null;
};

export type ChecklistItem = {
  id: string;
  task_id: string;
  text: string;
  checked: boolean;
  position: number;
  checked_by: string | null;
  checked_at: string | null;
};

export type ChecklistSaved = ChecklistItem & { task_version: number };

export type ChecklistDeleted = {
  id: string;
  deleted: true;
  task_version: number;
};

export type Comment = {
  id: string;
  task_id: string;
  author_id: string;
  created_at: string;
  body_md: string;
  links: Source[];
};

export type CommentSaved = Comment & { task_version: number };

export type HistoryItem = {
  id: string;
  kind: string;
  actor: { type: "user" | "system"; id: string | null };
  at: string;
  operation_id: string;
  task_id: string;
  task_version: number;
  attempt_id: string | null;
  decision_id: string | null;
  result_version_id: string | null;
  data: unknown;
};

export type MovePreview = {
  affected_tasks: { id: string; version: number }[];
  warnings: unknown;
  preview_token: string;
  expires_at: string;
};

export type SearchHit = {
  type: string;
  task?: TaskSummary;
  project?: Project;
};

export type ProjectLifecycle = Project & { active_tasks: TaskSummary[] };

export type Section = {
  id: string;
  project_id: string;
  name: string;
  position: number;
  version: number;
};

export type SectionCreated = Section & { project_version: number };

export type Source = {
  url: string;
  label?: string;
  source_kind?: string;
  author_id?: string | null;
  source_id?: string | null;
  revision?: number | null;
};

export type ProjectContext = {
  project_id: string;
  version: number;
  author_id: string;
  created_at: string;
  content_md: string;
  sources: Source[];
};

export type ContextSaved = ProjectContext & { project_version: number };

export type RevisionMeta = {
  version: number;
  author_id: string;
  created_at: string;
};

export type Page<T> = {
  items: T[];
  next_cursor: string | null;
  truncated: boolean;
  as_of: string;
};

export type CommandResult<T> = {
  operation_id: string;
  committed_at: string;
  data: T;
  versions: { resource_type: string; id: string; version: number }[];
};

export type ApiError = Error & {
  status?: number;
  code?: string;
  details?: Record<string, unknown>;
  retry?: () => Promise<unknown>;
};

export type ProjectDraft = {
  baseVersion?: number;
  name: string;
  goal: string;
  description_md: string;
  dueKind: "none" | "date" | "datetime";
  dueDate: string;
  dueTime: string;
  dueZone: string;
};

export type ContextDraft = {
  baseVersion?: number;
  content_md: string;
  sources: { url: string; label: string }[];
};

export type DueDraft = {
  dueKind: "none" | "date" | "datetime";
  dueDate: string;
  dueTime: string;
  dueZone: string;
};

export type TaskDraft = {
  baseVersion?: number;
  title: string;
  description_md: string;
  priority: Priority;
  plan_date: string;
  due: DueDraft;
  available: DueDraft;
  links: { url: string; label: string }[];
  project_id: string;
  section_id: string;
  parent_id: string;
};

export type Panel =
  | "today"
  | "inbox"
  | "tasks"
  | "search"
  | "projects"
  | "archive"
  | "trash"
  | "agents"
  | "settings";

export type ViewMode = "list" | "both" | "calendar";

export type TaskLifecycleAction =
  | "complete"
  | "reopen"
  | "start"
  | "pause"
  | "block"
  | "cancel"
  | "archive"
  | "restore"
  | "trash";

export type TaskFilters = {
  q: string;
  project_id: string;
  status: string;
  priority: string;
  assignee_id: string;
  due: string;
  sort: string;
};

export const PROJECT_PERMISSIONS = [
  ["read_project", "Чтение проекта и инструкций"],
  ["read_task", "Чтение карточек задач"],
  ["create_task", "Создание задач в проекте"],
  ["change_due", "Изменение срока задач проекта"],
  ["assign_task", "Назначение задач проекта"],
  ["propose_reschedule", "Предложение переноса в проекте"],
] as const;

export const TASK_PERMISSIONS = [
  ["read_task", "Чтение карточки задачи"],
  ["read_terms", "Чтение условий задачи"],
  ["change_due", "Изменение срока задачи"],
  ["assign_task", "Назначение задачи"],
  ["propose_reschedule", "Предложение переноса по задаче"],
] as const;
