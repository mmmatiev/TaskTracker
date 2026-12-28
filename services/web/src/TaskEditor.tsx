import { ReviewPanel } from "./ReviewPanel";
import { AssignmentPanel } from "./AssignmentPanel";
import { SeriesPanel } from "./SeriesPanel";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  api,
  command,
  commandData,
  loadPage,
  loadPages,
  query,
  withCursor,
} from "./api";
import { clearTaskDraft, loadTaskDraft, saveTaskDraft } from "./drafts";
import { isHttpUrl, MarkdownView } from "./markdown";
import { Modal } from "./Modal";
import {
  dependentsFrom,
  draftFromTask,
  dueForSave,
  dueValue,
  PRIORITY_LABEL,
  sameDueDraft,
  STATUS_LABEL,
  warningText,
} from "./task";
import {
  defaultTimeZone,
  formatDue,
  formatStamp,
  timeZones,
  utf8Bytes,
} from "./time";
import type {
  Agent,
  ApiError,
  ChecklistItem,
  ChecklistSaved,
  Comment,
  ChecklistDeleted,
  CommandResult,
  CommentSaved,
  HistoryItem,
  MovePreview,
  Priority,
  Project,
  Section,
  Session,
  Task,
  TaskDraft,
  TaskLifecycleAction,
  TaskSummary,
} from "./types";

function DueFields({
  legend,
  draft,
  zone,
  disabled,
  onChange,
}: {
  legend: string;
  draft: TaskDraft["due"];
  zone: string;
  disabled: boolean;
  onChange: (draft: TaskDraft["due"]) => void;
}) {
  const zones = useMemo(
    () => timeZones(draft.dueZone || zone),
    [draft.dueZone, zone],
  );
  return (
    <fieldset className="due-box" disabled={disabled}>
      <legend>{legend}</legend>
      <label className="inline">
        <input
          type="radio"
          checked={draft.dueKind === "none"}
          onChange={() => onChange({ ...draft, dueKind: "none" })}
        />
        Нет
      </label>
      <label className="inline">
        <input
          type="radio"
          checked={draft.dueKind === "date"}
          onChange={() =>
            onChange({
              ...draft,
              dueKind: "date",
              dueZone: draft.dueZone || defaultTimeZone(zone),
            })
          }
        />
        Дата
      </label>
      <label className="inline">
        <input
          type="radio"
          checked={draft.dueKind === "datetime"}
          onChange={() =>
            onChange({
              ...draft,
              dueKind: "datetime",
              dueZone: draft.dueZone || defaultTimeZone(zone),
            })
          }
        />
        Точное время
      </label>
      {draft.dueKind !== "none" && (
        <>
          <label>
            Дата
            <input
              type="date"
              required
              value={draft.dueDate}
              onChange={(event) =>
                onChange({ ...draft, dueDate: event.target.value })
              }
            />
          </label>
          {draft.dueKind === "datetime" && (
            <label>
              Время
              <input
                type="time"
                required
                value={draft.dueTime}
                onChange={(event) =>
                  onChange({ ...draft, dueTime: event.target.value })
                }
              />
            </label>
          )}
          <label>
            Часовой пояс IANA
            <input
              list="axis-task-zones"
              required
              value={draft.dueZone}
              onChange={(event) =>
                onChange({ ...draft, dueZone: event.target.value })
              }
            />
          </label>
          <datalist id="axis-task-zones">
            {zones.map((item) => (
              <option key={item} value={item} />
            ))}
          </datalist>
        </>
      )}
    </fieldset>
  );
}

export function TaskEditor({
  taskId,
  creating,
  seed,
  csrf,
  zone,
  session,
  projects,
  agents,
  busy,
  onBusy,
  onClose,
  onChanged,
  onOpen,
  onPlan,
  onRetry,
}: {
  taskId: string | null;
  creating: boolean;
  seed: {
    project_id?: string | null;
    section_id?: string | null;
    parent_id?: string | null;
  };
  csrf?: string;
  zone: string;
  session: Session;
  projects: Project[];
  agents: Agent[];
  busy: boolean;
  onBusy: (value: boolean) => void;
  onClose: () => void;
  onChanged: () => Promise<void>;
  onOpen: (id: string) => void;
  onPlan: (task: Task) => void;
  onRetry: (retry: () => Promise<unknown>) => void;
}) {
  const [task, setTask] = useState<Task | null>(null);
  const draftKey = taskId ?? "new-child:" + seed.parent_id;
  const [draft, setDraft] = useState<TaskDraft>(() => {
    const stored = loadTaskDraft(draftKey);
    return (
      stored ?? {
        ...draftFromTask(null, zone),
        ...{
          project_id: seed.project_id ?? "",
          section_id: seed.section_id ?? "",
          parent_id: seed.parent_id ?? "",
        },
      }
    );
  });
  const [conflict, setConflict] = useState("");
  const [error, setError] = useState("");
  const [preview, setPreview] = useState(false);
  const [wide, setWide] = useState(false);
  const [sections, setSections] = useState<Section[]>([]);
  const [parentCursor, setParentCursor] = useState<string | null>(null);
  const [nextParent, setNextParent] = useState<string | null>(null);
  const [parents, setParents] = useState<TaskSummary[]>([]);
  const [children, setChildren] = useState<TaskSummary[]>([]);
  const [checklist, setChecklist] = useState<ChecklistItem[]>([]);
  const [comments, setComments] = useState<Comment[]>([]);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [itemText, setItemText] = useState("");
  const [comment, setComment] = useState("");
  const [commentLinks, setCommentLinks] = useState("");
  const [move, setMove] = useState<MovePreview | null>(null);
  const [dependents, setDependents] = useState<TaskSummary[] | null>(null);
  const [reason, setReason] = useState("");
  const [pendingLife, setPendingLife] = useState<TaskLifecycleAction | null>(
    null,
  );
  const archived = Boolean(task?.archived_at);
  const trashed = Boolean(task?.trashed_at);
  const writable = !creating && task && !archived && !trashed;
  const liveProjects = projects.filter((item) => item.status !== "archived");

  function author(id: string | null) {
    if (!id) return "Система";
    if (id === session.user_id) return session.name;
    return agents.find((item) => item.id === id)?.name ?? "Участник";
  }

  function patchDraft(part: Partial<TaskDraft>) {
    if (part.project_id !== undefined && part.project_id !== draft.project_id) {
      setParents([]);
      setParentCursor(null);
    }
    const next = { ...draft, ...part };
    setDraft(next);
    saveTaskDraft(draftKey, next);
  }

  async function loadCard(id: string, discard = false) {
    const fresh = await api<Task>("/tasks/" + id);
    const list = fresh.project_id
      ? await loadPages<Section>(
          query("/projects/" + fresh.project_id + "/sections", {
            limit: "100",
          }),
        )
      : [];
    list.sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
    const nested = await loadPages<TaskSummary>(
      query("/tasks", { limit: "100", parent_id: id, lifecycle: "active" }),
    );
    const items = await loadPages<ChecklistItem>(
      query("/tasks/" + id + "/checklist", { limit: "100" }),
    );
    items.sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
    const notes = await loadPages<Comment>(
      query("/tasks/" + id + "/comments", { limit: "100" }),
    );
    const log = await loadPages<HistoryItem>(
      query("/tasks/" + id + "/history", { limit: "100" }),
    );
    if (discard) clearTaskDraft(id);
    const stored = loadTaskDraft(id);
    const next = stored ?? draftFromTask(fresh, zone);
    setTask(fresh);
    setSections(list);
    setChildren(nested);
    setChecklist(items);
    setComments(notes);
    setHistory(log);
    setDraft(next);
    setConflict(
      stored && stored.baseVersion !== fresh.version
        ? "Карточка изменилась. Черновик сохранён."
        : "",
    );
    setMove(null);
    setDependents(null);
  }

  useEffect(() => {
    if (!draft.project_id) {
      setSections([]);
      return;
    }
    let cancelled = false;
    void loadPages<Section>(
      query("/projects/" + draft.project_id + "/sections", { limit: "100" }),
    )
      .then((list) => {
        if (cancelled) return;
        list.sort(
          (a, b) => a.position - b.position || a.id.localeCompare(b.id),
        );
        setSections(list);
      })
      .catch(() => {
        if (!cancelled) setError("Не удалось загрузить разделы.");
      });
    return () => {
      cancelled = true;
    };
  }, [draft.project_id]);

  useEffect(() => {
    let cancelled = false;
    const path = query("/tasks", {
      limit: "100",
      lifecycle: "active",
      project_id: draft.project_id || "inbox",
    });
    async function fetchParents() {
      const page = await loadPage<TaskSummary>(
        parentCursor ? withCursor(path, parentCursor) : path,
      );
      if (cancelled) return;
      setParents((current) => {
        const items = new Map(
          (parentCursor ? current : []).map((item) => [item.id, item]),
        );
        for (const item of page.items)
          if (item.id !== taskId) items.set(item.id, item);
        return [...items.values()];
      });
      setNextParent(page.next_cursor);
    }
    setNextParent(null);
    void fetchParents().catch(() => {
      if (!cancelled) setError("Не удалось загрузить список задач.");
    });
    return () => {
      cancelled = true;
    };
  }, [draft.project_id, taskId, parentCursor]);

  useEffect(() => {
    let cancelled = false;
    const id = draft.parent_id;
    if (!id || parents.some((parent) => parent.id === id)) return;
    void api<Task>("/tasks/" + id)
      .then((parent) => {
        if (!cancelled) setParents((current) => [parent, ...current]);
      })
      .catch(() => {
        if (!cancelled) setError("Не удалось загрузить родительскую задачу.");
      });
    return () => {
      cancelled = true;
    };
  }, [draft.parent_id, parents]);

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      onBusy(true);
      setError("");
      try {
        if (creating) {
          if (seed.project_id) {
            const list = await loadPages<Section>(
              query("/projects/" + seed.project_id + "/sections", {
                limit: "100",
              }),
            );
            if (!cancelled) setSections(list);
          }
          if (seed.parent_id) {
            const parent = await api<Task>("/tasks/" + seed.parent_id);
            if (!cancelled)
              setDraft((current) => ({
                ...current,
                parent_id: parent.id,
                project_id: parent.project_id ?? "",
                section_id: parent.section_id ?? current.section_id,
              }));
          }
          return;
        }
        if (taskId) await loadCard(taskId);
      } catch (caught) {
        if (!cancelled)
          setError(
            (caught as ApiError).message || "Не удалось открыть задачу.",
          );
      } finally {
        if (!cancelled) onBusy(false);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [taskId, creating]);

  async function run(action: () => Promise<void>) {
    onBusy(true);
    setError("");
    try {
      await action();
    } catch (caught) {
      const err = caught as ApiError;
      if (err.retry) onRetry(err.retry);
      if (err.status === 409 && err.code === "VERSION_CONFLICT" && task) {
        saveTaskDraft(task.id, draft);
        setConflict("Карточка изменилась в другом месте. Черновик сохранён.");
        const fresh = await api<Task>("/tasks/" + task.id);
        setTask(fresh);
        return;
      }
      if (err.status === 409 && err.code === "DEPENDENTS_OPEN") {
        const listed = dependentsFrom(err.details);
        if (listed.length) setDependents(listed);
        else if (task) {
          const nested = await loadPages<TaskSummary>(
            query("/tasks", {
              limit: "100",
              parent_id: task.id,
              lifecycle: "active",
            }),
          );
          setDependents(
            nested.filter(
              (item) => item.status !== "done" && item.status !== "cancelled",
            ),
          );
        }
        return;
      }
      setError(err.message || "Ошибка соединения");
    } finally {
      onBusy(false);
    }
  }

  function locationChanged() {
    if (!task) return false;
    return (
      (draft.project_id || null) !== (task.project_id || null) ||
      (draft.section_id || null) !== (task.section_id || null) ||
      (draft.parent_id || null) !== (task.parent_id || null)
    );
  }

  function asTask(value: unknown): Task {
    const data = commandData<Task>(value as Task | CommandResult<Task>);
    if (!data || typeof data !== "object" || typeof data.id !== "string")
      throw new Error("Не удалось прочитать задачу.");
    return data;
  }

  function asPreview(value: unknown): MovePreview {
    const data = commandData<MovePreview>(
      value as MovePreview | CommandResult<MovePreview>,
    );
    if (!data || typeof data !== "object" || !data.preview_token)
      throw new Error("Не удалось прочитать предпросмотр переноса.");
    return data;
  }

  function childVersion(value: unknown) {
    const data = commandData<{ task_version?: number }>(
      value as
        | { task_version?: number }
        | CommandResult<{ task_version?: number }>,
    );
    return typeof data?.task_version === "number" ? data.task_version : null;
  }

  function fieldsChanged() {
    if (!task) return true;
    const links = draft.links
      .map((link) => ({
        url: link.url.trim(),
        label: link.label.trim(),
      }))
      .filter((link) => link.url);
    const currentLinks = (task.links ?? []).map((link) => ({
      url: link.url,
      label: link.label ?? "",
    }));
    return (
      draft.title.trim() !== task.title ||
      draft.description_md !== (task.description_md ?? "") ||
      draft.priority !== task.priority ||
      (!task.plan_interval &&
        (draft.plan_date || "") !== (task.plan_date ?? "")) ||
      !sameDueDraft(draft.due, draftFromTask(task, zone).due) ||
      !sameDueDraft(draft.available, draftFromTask(task, zone).available) ||
      JSON.stringify(links) !== JSON.stringify(currentLinks)
    );
  }

  async function rebaseOwnDraft(
    taskId: string,
    previousVersion: number,
    exactVersion: number,
  ) {
    const stored = loadTaskDraft(taskId);
    if (!stored || stored.baseVersion !== previousVersion) return;
    const fresh = await api<Task>("/tasks/" + taskId);
    if (fresh.version !== exactVersion) return;
    saveTaskDraft(taskId, { ...stored, baseVersion: exactVersion });
  }

  async function requestMovePreview(current: Task) {
    const previewed = await command<MovePreview>(
      "/tasks/" + current.id + "/move/preview",
      "POST",
      {
        expected_version: current.version,
        project_id: draft.project_id || null,
        section_id: draft.section_id || null,
        parent_id: draft.parent_id || null,
      },
      csrf,
    );
    return asPreview(previewed);
  }

  async function saveFields() {
    const title = draft.title.trim();
    if (!title) {
      setError("Введите название задачи.");
      return;
    }
    if (title.length > 200) {
      setError("Название — до 200 символов.");
      return;
    }
    if (utf8Bytes(draft.description_md) > 65536) {
      setError("Лимит описания — 64 КиБ.");
      return;
    }
    if (draft.links.length > 50) {
      setError("Можно указать не больше 50 ссылок.");
      return;
    }
    if (draft.links.some((link) => !isHttpUrl(link.url.trim()))) {
      setError("Укажите ссылку HTTP или HTTPS.");
      return;
    }
    let due = null;
    let available = null;
    try {
      due = creating
        ? dueValue(draft.due)
        : dueForSave(task?.due ?? null, draft.due, zone);
      available = creating
        ? dueValue(draft.available)
        : dueForSave(task?.available_from ?? null, draft.available, zone);
    } catch (caught) {
      setError((caught as Error).message);
      return;
    }
    const links = draft.links.map((link) => ({
      url: link.url.trim(),
      ...(link.label.trim() ? { label: link.label.trim() } : {}),
    }));
    if (creating) {
      const body: Record<string, unknown> = {
        title,
        description_md: draft.description_md,
        priority: draft.priority,
        due,
        available_from: available,
        plan_date: draft.plan_date || null,
        links,
        project_id: draft.project_id || null,
        section_id: draft.section_id || null,
        parent_id: draft.parent_id || null,
      };
      if (draft.parent_id) {
        const parent = await api<Task>("/tasks/" + draft.parent_id);
        body.expected_parent_version = parent.version;
        body.project_id = parent.project_id;
      }
      const created = asTask(await command<Task>("/tasks", "POST", body, csrf));
      clearTaskDraft(draftKey);
      await onChanged();
      onOpen(created.id);
      return;
    }
    if (!task || conflict) return;
    const moving = locationChanged();
    const patchNeeded = fieldsChanged();
    let current = task;
    if (patchNeeded) {
      const patch: Record<string, unknown> = {
        title,
        description_md: draft.description_md,
        priority: draft.priority,
        due,
        available_from: available,
        links,
      };
      if (!task.plan_interval) patch.plan_date = draft.plan_date || null;
      const patched = asTask(
        await command<Task>(
          "/tasks/" + task.id,
          "PATCH",
          {
            expected_version: draft.baseVersion ?? task.version,
            patch,
          },
          csrf,
        ),
      );
      current = patched;
      const kept = { ...draft, title, baseVersion: patched.version };
      setTask(patched);
      setDraft(kept);
      saveTaskDraft(task.id, kept);
    }
    if (moving) {
      try {
        const previewed = await requestMovePreview(current);
        setMove(previewed);
      } catch (caught) {
        const err = caught as ApiError;
        if (err.retry) throw err;
        if (patchNeeded) {
          setError(
            "Поля сохранены. " +
              (err.message || "Не удалось подготовить перенос.") +
              " Черновик расположения сохранён.",
          );
          return;
        }
        throw err;
      }
      return;
    }
    if (patchNeeded) {
      clearTaskDraft(task.id);
      await onChanged();
      await loadCard(task.id, true);
    }
  }

  async function confirmMove() {
    if (!task || !move) return;
    asTask(
      await command<Task>(
        "/tasks/" + task.id + "/move",
        "POST",
        {
          expected_version: task.version,
          preview_token: move.preview_token,
          confirm: true,
        },
        csrf,
      ),
    );
    setMove(null);
    await onChanged();
    await loadCard(task.id, true);
  }

  async function previewMoveOnly() {
    if (!task) return;
    setMove(await requestMovePreview(task));
  }

  async function lifecycle(
    action: TaskLifecycleAction,
    extra: Record<string, unknown> = {},
  ) {
    if (!task) return;
    if (action === "block" && !reason.trim() && !extra.reason) {
      setPendingLife("block");
      return;
    }
    if (
      (action === "trash" || action === "cancel") &&
      task.active_attempt_id &&
      !reason.trim() &&
      !extra.reason
    ) {
      setPendingLife(action);
      return;
    }
    await command<Task>(
      "/tasks/" + task.id + "/lifecycle",
      "POST",
      {
        expected_version: task.version,
        action,
        ...(reason.trim() ? { reason: reason.trim() } : {}),
        ...((action === "cancel" || action === "trash") &&
        task.active_attempt_id
          ? { cancel_attempt: true }
          : {}),
        ...extra,
      },
      csrf,
    );
    setPendingLife(null);
    setReason("");
    setDependents(null);
    await onChanged();
    if (action === "trash" || action === "archive") {
      onClose();
      return;
    }
    await loadCard(task.id, true);
  }

  async function addItem() {
    if (!task) return;
    const text = itemText.trim();
    if (!text) return;
    const previous = task.version;
    const saved = await command<ChecklistSaved>(
      "/tasks/" + task.id + "/checklist",
      "POST",
      { expected_version: task.version, text },
      csrf,
    );
    const nextVersion = childVersion(saved);
    setItemText("");
    if (nextVersion != null)
      await rebaseOwnDraft(task.id, previous, nextVersion);
    await loadCard(task.id);
  }

  async function patchItem(
    item: ChecklistItem,
    patch: { text?: string; checked?: boolean; position?: number },
  ) {
    if (!task) return;
    const previous = task.version;
    const saved = await command<ChecklistSaved>(
      "/tasks/" + task.id + "/checklist/" + item.id,
      "PATCH",
      { expected_version: task.version, patch },
      csrf,
    );
    const nextVersion = childVersion(saved);
    if (nextVersion != null)
      await rebaseOwnDraft(task.id, previous, nextVersion);
    await loadCard(task.id);
  }

  async function removeItem(item: ChecklistItem) {
    if (!task) return;
    const previous = task.version;
    const saved = await command<ChecklistDeleted>(
      "/tasks/" + task.id + "/checklist/" + item.id,
      "DELETE",
      { expected_version: task.version },
      csrf,
    );
    const nextVersion = childVersion(saved);
    if (nextVersion != null)
      await rebaseOwnDraft(task.id, previous, nextVersion);
    await loadCard(task.id);
  }

  async function addComment(event: FormEvent) {
    event.preventDefault();
    if (!task) return;
    const body_md = comment.trim();
    if (!body_md) return;
    if (utf8Bytes(body_md) > 65536) {
      setError("Лимит комментария — 64 КиБ.");
      return;
    }
    const links = commentLinks
      .split("\n")
      .map((line) => line.trim())
      .filter(Boolean)
      .map((url) => ({ url }));
    if (links.some((link) => !isHttpUrl(link.url))) {
      setError("Укажите ссылку HTTP или HTTPS.");
      return;
    }
    const previous = task.version;
    const saved = await command<CommentSaved>(
      "/tasks/" + task.id + "/comments",
      "POST",
      {
        expected_version: task.version,
        body_md,
        ...(links.length ? { links } : {}),
      },
      csrf,
    );
    const nextVersion = childVersion(saved);
    setComment("");
    setCommentLinks("");
    if (nextVersion != null)
      await rebaseOwnDraft(task.id, previous, nextVersion);
    await loadCard(task.id);
    await onChanged();
  }

  const title = creating
    ? draft.parent_id
      ? "Новая подзадача"
      : "Новая задача"
    : trashed
      ? "Задача в корзине"
      : archived
        ? "Задача в архиве"
        : "Задача";

  return (
    <Modal title={title} onClose={onClose}>
      <div className={"task-editor" + (wide ? " wide" : "")}>
        <div className="dialog-actions">
          <button
            type="button"
            className="secondary"
            onClick={() => setWide((value) => !value)}
          >
            {wide ? "Свернуть окно" : "Развернуть"}
          </button>
        </div>
        {task && (
          <p className="muted">
            {STATUS_LABEL[task.status] ?? task.status}
            {task.blocked_reason ? " · " + task.blocked_reason : ""}
            {" · "}
            {PRIORITY_LABEL[task.priority] ?? task.priority}
            {task.children_progress?.total
              ? " · подзадачи " +
                task.children_progress.done +
                " из " +
                task.children_progress.total
              : ""}
          </p>
        )}
        {creating && draft.parent_id && (
          <p className="muted">Подзадача сохранится в проекте родителя.</p>
        )}
        <form
          className="pr-form"
          onSubmit={(event) => {
            event.preventDefault();
            void run(saveFields);
          }}
        >
          <label>
            Название
            <input
              required
              maxLength={200}
              value={draft.title}
              disabled={busy || (!creating && !writable)}
              onChange={(event) => patchDraft({ title: event.target.value })}
            />
          </label>
          <div className="ed-grid">
            <label>
              Приоритет
              <select
                value={draft.priority}
                disabled={busy || (!creating && !writable)}
                onChange={(event) =>
                  patchDraft({ priority: event.target.value as Priority })
                }
              >
                {Object.entries(PRIORITY_LABEL).map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Плановая дата
              <input
                type="date"
                value={draft.plan_date}
                disabled={
                  busy ||
                  (!creating && !writable) ||
                  Boolean(task?.plan_interval)
                }
                onChange={(event) =>
                  patchDraft({ plan_date: event.target.value })
                }
              />
            </label>
          </div>
          {task?.plan_interval ? (
            <p className="muted">
              У задачи есть плановый интервал. Дату плана меняют в календаре.
            </p>
          ) : null}
          <label>
            Проект
            <select
              value={draft.project_id}
              disabled={
                busy || Boolean(draft.parent_id) || (!creating && !writable)
              }
              onChange={(event) =>
                patchDraft({
                  project_id: event.target.value,
                  section_id: "",
                  parent_id: "",
                })
              }
            >
              <option value="">Входящие</option>
              {liveProjects.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </select>
          </label>
          {draft.project_id && (
            <label>
              Раздел
              <select
                value={draft.section_id}
                disabled={busy || (!creating && !writable)}
                onChange={(event) =>
                  patchDraft({ section_id: event.target.value })
                }
              >
                <option value="">Без раздела</option>
                {sections.map((section) => (
                  <option key={section.id} value={section.id}>
                    {section.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            Родительская задача
            <select
              value={draft.parent_id}
              disabled={busy || (!creating && !writable)}
              onChange={(event) => {
                const parent_id = event.target.value;
                const parent = parents.find((item) => item.id === parent_id);
                patchDraft({
                  parent_id,
                  project_id: parent
                    ? (parent.project_id ?? "")
                    : draft.project_id,
                  section_id: parent
                    ? (parent.section_id ?? "")
                    : draft.section_id,
                });
              }}
            >
              <option value="">Нет · корневая задача</option>
              {parents.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </select>
          </label>
          {nextParent && (
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => setParentCursor(nextParent)}
            >
              Ещё родительские задачи
            </button>
          )}
          <DueFields
            legend="Срок"
            draft={draft.due}
            zone={zone}
            disabled={busy || (!creating && !writable)}
            onChange={(due) => patchDraft({ due })}
          />
          <DueFields
            legend="Доступна с"
            draft={draft.available}
            zone={zone}
            disabled={busy || (!creating && !writable)}
            onChange={(available) => patchDraft({ available })}
          />
          <div className="actions">
            <button
              type="button"
              className={preview ? "secondary" : ""}
              onClick={() => setPreview(false)}
            >
              Исходник Markdown
            </button>
            <button
              type="button"
              className={preview ? "" : "secondary"}
              onClick={() => setPreview(true)}
            >
              Просмотр
            </button>
          </div>
          {preview ? (
            <MarkdownView source={draft.description_md} />
          ) : (
            <label>
              Описание · Markdown
              <textarea
                rows={5}
                value={draft.description_md}
                disabled={busy || (!creating && !writable)}
                onChange={(event) =>
                  patchDraft({ description_md: event.target.value })
                }
              />
            </label>
          )}
          <strong>Ссылки</strong>
          {draft.links.map((link, index) => (
            <div className="pr-line" key={index}>
              <input
                aria-label="Подпись ссылки"
                placeholder="Подпись"
                value={link.label}
                disabled={busy || (!creating && !writable)}
                onChange={(event) => {
                  const links = draft.links.map((item, n) =>
                    n === index ? { ...item, label: event.target.value } : item,
                  );
                  patchDraft({ links });
                }}
              />
              <input
                aria-label="Адрес ссылки"
                type="url"
                placeholder="https://"
                value={link.url}
                disabled={busy || (!creating && !writable)}
                onChange={(event) => {
                  const links = draft.links.map((item, n) =>
                    n === index ? { ...item, url: event.target.value } : item,
                  );
                  patchDraft({ links });
                }}
              />
              {(creating || writable) && (
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    patchDraft({
                      links: draft.links.filter((_, n) => n !== index),
                    })
                  }
                >
                  Убрать
                </button>
              )}
            </div>
          ))}
          {(creating || writable) && (
            <button
              type="button"
              className="secondary"
              onClick={() =>
                patchDraft({
                  links: [...draft.links, { url: "", label: "" }],
                })
              }
            >
              Добавить ссылку
            </button>
          )}
          {task && (
            <label>
              Прямая ссылка
              <input
                readOnly
                value={location.href.split("#")[0] + "#task=" + task.id}
              />
            </label>
          )}
          {(error || conflict) && (
            <p role="alert" className="error">
              {error || conflict}
            </p>
          )}
          {conflict && task && (
            <button
              type="button"
              className="secondary"
              onClick={() => void run(() => loadCard(task.id, true))}
            >
              Заменить черновик актуальной карточкой
            </button>
          )}
          <div className="dialog-actions">
            <button type="button" className="secondary" onClick={onClose}>
              Закрыть
            </button>
            {(creating || writable) && (
              <button disabled={busy || !!conflict}>
                {creating ? "Создать" : "Сохранить"}
              </button>
            )}
            {!creating && writable && locationChanged() && (
              <button
                type="button"
                className="secondary"
                disabled={busy}
                onClick={() => void run(previewMoveOnly)}
              >
                Предпросмотр переноса
              </button>
            )}
          </div>
        </form>
        {move && task && (
          <div className="card project-block">
            <h3>Подтвердите перенос</h3>
            <p>Затронуто задач · {move.affected_tasks.length}</p>
            <ul>
              {move.affected_tasks.map((item) => (
                <li key={item.id}>
                  {item.id} · версия {item.version}
                </li>
              ))}
            </ul>
            {warningText(move.warnings).map((text) => (
              <p key={text} className="notice">
                {text}
              </p>
            ))}
            <p className="muted">
              Просмотр действует до {formatStamp(move.expires_at)}
            </p>
            <div className="dialog-actions">
              <button
                type="button"
                className="secondary"
                onClick={() => setMove(null)}
              >
                Отмена
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void run(confirmMove)}
              >
                Подтвердить перенос
              </button>
            </div>
          </div>
        )}
        {task && (
          <>
            <div className="actions project-block">
              {writable &&
                !task.plan_interval &&
                task.status !== "done" &&
                task.status !== "cancelled" && (
                  <button
                    type="button"
                    disabled={
                      busy || !!conflict || fieldsChanged() || locationChanged()
                    }
                    onClick={() => onPlan(task)}
                  >
                    Запланировать время
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status !== "cancelled" &&
                task.status !== "done" && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("complete"))}
                  >
                    Завершить
                  </button>
                )}
              {writable &&
                (task.status === "done" || task.status === "cancelled") && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("reopen"))}
                  >
                    Открыть заново
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status === "blocked" && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("start"))}
                  >
                    Продолжить самому
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status === "planned" && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("start"))}
                  >
                    Начать
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status === "working" && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("pause"))}
                  >
                    Пауза
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status === "paused" && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("start"))}
                  >
                    Продолжить
                  </button>
                )}
              {writable &&
                !task.active_attempt_id &&
                task.status !== "blocked" &&
                !["done", "cancelled"].includes(task.status) && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => setPendingLife("block")}
                  >
                    Блок
                  </button>
                )}
              {writable &&
                task.status !== "cancelled" &&
                task.status !== "done" && (
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("cancel"))}
                  >
                    Отменить
                  </button>
                )}
              {writable && (
                <>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() => void run(() => lifecycle("archive"))}
                  >
                    В архив
                  </button>
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() =>
                      task.active_attempt_id
                        ? setPendingLife("trash")
                        : void run(() => lifecycle("trash"))
                    }
                  >
                    В корзину
                  </button>
                </>
              )}
              {(archived || trashed) && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void run(() => lifecycle("restore"))}
                >
                  Восстановить
                </button>
              )}
            </div>
            {pendingLife && (
              <form
                className="pr-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  void run(() => lifecycle(pendingLife));
                }}
              >
                <label>
                  Причина
                  <input
                    required
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                  />
                </label>
                <div className="dialog-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => setPendingLife(null)}
                  >
                    Назад
                  </button>
                  <button disabled={busy}>Подтвердить</button>
                </div>
              </form>
            )}
            {dependents && (
              <div className="card project-block">
                <h3>Открытые подзадачи</h3>
                <ul>
                  {dependents.map((item) => (
                    <li key={item.id}>{item.title}</li>
                  ))}
                </ul>
                <div className="dialog-actions">
                  <button
                    type="button"
                    className="secondary"
                    disabled={busy}
                    onClick={() =>
                      void run(() =>
                        lifecycle("complete", {
                          active_children_policy: "leave_open",
                        }),
                      )
                    }
                  >
                    Оставить родителя открытым
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(() =>
                        lifecycle("complete", {
                          active_children_policy: "complete_parent_only",
                        }),
                      )
                    }
                  >
                    Завершить только родителя
                  </button>
                </div>
              </div>
            )}
            <ReviewPanel
              task={task}
              key={task.id}
              session={session}
              timezone={zone}
              locked={
                busy ||
                Boolean(conflict) ||
                fieldsChanged() ||
                locationChanged()
              }
              onChanged={async () => {
                await loadCard(task.id);
                await onChanged();
              }}
            />
            <AssignmentPanel
              task={task}
              agents={agents}
              csrf={session.csrf_token}
              busy={busy}
              writable={Boolean(writable)}
              locked={Boolean(conflict) || fieldsChanged() || locationChanged()}
              onRetry={onRetry}
              onChanged={async () => {
                await loadCard(task.id, true);
                await onChanged();
              }}
            />
            <div className="project-block">
              <h3>
                Подзадачи · {task.children_progress?.done ?? 0} из{" "}
                {task.children_progress?.total ?? children.length}
              </h3>
              {children.length === 0 && (
                <p className="muted">Подзадач пока нет.</p>
              )}
              {children.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="project-row"
                  onClick={() => onOpen(item.id)}
                >
                  <strong>{item.title}</strong>
                  <small>
                    {STATUS_LABEL[item.status] ?? item.status} ·{" "}
                    {PRIORITY_LABEL[item.priority] ?? item.priority}
                  </small>
                </button>
              ))}
              {writable && (
                <button
                  type="button"
                  className="secondary"
                  disabled={busy}
                  onClick={() => onOpen("new-child:" + task.id)}
                >
                  Добавить подзадачу
                </button>
              )}
            </div>
            <div className="project-block">
              <h3>
                Чек-лист · {checklist.filter((item) => item.checked).length} из{" "}
                {checklist.length}
              </h3>
              {checklist.map((item, index) => (
                <div className="pr-line" key={item.id}>
                  <label className="inline">
                    <input
                      type="checkbox"
                      checked={item.checked}
                      disabled={busy || !writable}
                      onChange={() =>
                        void run(() =>
                          patchItem(item, { checked: !item.checked }),
                        )
                      }
                    />
                    {item.text}
                  </label>
                  {writable && (
                    <>
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy || index === 0}
                        onClick={() =>
                          void run(() =>
                            patchItem(item, {
                              position: checklist[index - 1].position,
                            }),
                          )
                        }
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy || index === checklist.length - 1}
                        onClick={() =>
                          void run(() =>
                            patchItem(item, {
                              position: checklist[index + 1].position,
                            }),
                          )
                        }
                      >
                        ↓
                      </button>
                      <button
                        type="button"
                        className="secondary"
                        disabled={busy}
                        onClick={() => void run(() => removeItem(item))}
                      >
                        Удалить
                      </button>
                    </>
                  )}
                </div>
              ))}
              {writable && (
                <form
                  className="pr-form"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void run(addItem);
                  }}
                >
                  <label>
                    Новый пункт
                    <input
                      value={itemText}
                      onChange={(event) => setItemText(event.target.value)}
                    />
                  </label>
                  <button disabled={busy}>Добавить пункт</button>
                </form>
              )}
            </div>
            <div className="project-block">
              <h3>Комментарии</h3>
              {comments.map((item) => (
                <article key={item.id} className="card">
                  <small>
                    {author(item.author_id)} · {formatStamp(item.created_at)}
                  </small>
                  <MarkdownView source={item.body_md} />
                  {(item.links ?? []).map((link) =>
                    isHttpUrl(link.url) ? (
                      <a
                        key={link.url}
                        href={link.url}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {link.label || link.url}
                      </a>
                    ) : (
                      <span key={link.url}>{link.label || link.url}</span>
                    ),
                  )}
                </article>
              ))}
              {writable && (
                <form
                  className="pr-form"
                  onSubmit={(event) => void run(() => addComment(event))}
                >
                  <label>
                    Комментарий · Markdown
                    <textarea
                      rows={3}
                      value={comment}
                      onChange={(event) => setComment(event.target.value)}
                    />
                  </label>
                  <label>
                    Ссылки · по одному адресу в строке
                    <textarea
                      rows={2}
                      value={commentLinks}
                      onChange={(event) => setCommentLinks(event.target.value)}
                    />
                  </label>
                  <button disabled={busy}>Добавить комментарий</button>
                </form>
              )}
            </div>
            <div className="project-block">
              {writable &&
                (fieldsChanged() || locationChanged() || conflict ? (
                  <p>
                    Сохраните изменения перед настройкой повторов и времени.
                  </p>
                ) : (
                  <SeriesPanel
                    key={task.id}
                    task={task}
                    csrf={session.csrf_token}
                    zone={zone}
                    onChanged={async () => {
                      await loadCard(task.id, true);
                      await onChanged();
                    }}
                  />
                ))}
              <h3>История</h3>
              {history.length === 0 && (
                <p className="muted">Записей пока нет.</p>
              )}
              {history.map((item) => (
                <article key={item.id} className="history-row">
                  <small>
                    {item.actor.type === "system"
                      ? "Система"
                      : author(item.actor.id)}{" "}
                    · {formatStamp(item.at)} · {item.kind} · версия{" "}
                    {item.task_version}
                  </small>
                  {item.data != null && (
                    <pre>{JSON.stringify(item.data, null, 2)}</pre>
                  )}
                </article>
              ))}
            </div>
            <p className="muted">
              Создана {formatStamp(task.created_at)}
              {task.due ? " · срок " + formatDue(task.due, zone) : ""}
              {task.assignee_id
                ? " · исполнитель " + author(task.assignee_id)
                : ""}
            </p>
          </>
        )}
      </div>
    </Modal>
  );
}
