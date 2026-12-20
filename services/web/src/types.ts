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
  workspace_version: number;
  agents_suspended: boolean;
  timezone?: string;
  version?: number;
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

export type Panel = "projects" | "agents" | "settings";

export const PROJECT_PERMISSIONS = [
  ["read_project", "Чтение проекта и инструкций"],
  ["read_task", "Чтение карточек задач"],
  ["create_task", "Создание задач в проекте"],
  ["change_due", "Изменение срока задач проекта"],
  ["assign_task", "Назначение задач проекта"],
  ["propose_reschedule", "Предложение переноса в проекте"],
] as const;
