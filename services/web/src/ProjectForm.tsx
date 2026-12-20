import { useMemo, useState, type FormEvent } from "react";
import { Modal } from "./Modal";
import {
  defaultTimeZone,
  dueFromDraft,
  rfc3339ToLocal,
  timeZones,
  utf8Bytes,
} from "./time";
import type { Project, ProjectDraft } from "./types";

export function draftFromProject(
  project: Project | null,
  zone: string,
): ProjectDraft {
  if (!project)
    return {
      name: "",
      goal: "",
      description_md: "",
      dueKind: "none",
      dueDate: "",
      dueTime: "",
      dueZone: zone,
    };
  if (!project.due)
    return {
      baseVersion: project.version,
      name: project.name,
      goal: project.goal ?? "",
      description_md: project.description_md ?? "",
      dueKind: "none",
      dueDate: "",
      dueTime: "",
      dueZone: zone,
    };
  if (project.due.kind === "date")
    return {
      baseVersion: project.version,
      name: project.name,
      goal: project.goal ?? "",
      description_md: project.description_md ?? "",
      dueKind: "date",
      dueDate: project.due.date,
      dueTime: "",
      dueZone: project.due.timezone,
    };
  const local = rfc3339ToLocal(project.due.at, zone);
  return {
    baseVersion: project.version,
    name: project.name,
    goal: project.goal ?? "",
    description_md: project.description_md ?? "",
    dueKind: "datetime",
    dueDate: local.date,
    dueTime: local.time,
    dueZone: zone,
  };
}

export function ProjectForm({
  project,
  draft,
  zone,
  busy,
  conflict,
  onDraft,
  onClose,
  onSubmit,
  onReload,
}: {
  project: Project | null;
  draft: ProjectDraft;
  zone: string;
  busy: boolean;
  conflict: string;
  onDraft: (draft: ProjectDraft) => void;
  onClose: () => void;
  onSubmit: (draft: ProjectDraft) => Promise<void>;
  onReload?: () => void;
}) {
  const [localError, setLocalError] = useState("");
  const zones = useMemo(
    () => timeZones(draft.dueZone || zone),
    [draft.dueZone, zone],
  );
  function patch(part: Partial<ProjectDraft>) {
    onDraft({ ...draft, ...part });
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    const name = draft.name.trim();
    if (!name) {
      setLocalError("Введите название проекта.");
      return;
    }
    if (name.length > 200) {
      setLocalError("Название — до 200 символов.");
      return;
    }
    if (
      utf8Bytes(draft.goal) > 65536 ||
      utf8Bytes(draft.description_md) > 65536
    ) {
      setLocalError("Лимит каждого текстового поля — 64 КиБ.");
      return;
    }
    try {
      dueFromDraft(draft);
    } catch (error) {
      setLocalError((error as Error).message);
      return;
    }
    setLocalError("");
    await onSubmit({ ...draft, name });
  }
  return (
    <Modal
      title={project ? "Карточка проекта" : "Новый проект"}
      onClose={onClose}
    >
      <form className="pr-form" onSubmit={(event) => void submit(event)}>
        <label>
          Название
          <input
            required
            maxLength={200}
            autoComplete="off"
            value={draft.name}
            onChange={(event) => patch({ name: event.target.value })}
          />
        </label>
        <label>
          Цель
          <input
            value={draft.goal}
            onChange={(event) => patch({ goal: event.target.value })}
          />
        </label>
        <label>
          Описание · Markdown
          <textarea
            rows={5}
            value={draft.description_md}
            onChange={(event) => patch({ description_md: event.target.value })}
          />
        </label>
        <fieldset className="due-box">
          <legend>Срок</legend>
          <label className="inline">
            <input
              type="radio"
              name="dueKind"
              checked={draft.dueKind === "none"}
              onChange={() => patch({ dueKind: "none" })}
            />
            Без срока
          </label>
          <label className="inline">
            <input
              type="radio"
              name="dueKind"
              checked={draft.dueKind === "date"}
              onChange={() =>
                patch({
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
              name="dueKind"
              checked={draft.dueKind === "datetime"}
              onChange={() =>
                patch({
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
                  onChange={(event) => patch({ dueDate: event.target.value })}
                />
              </label>
              {draft.dueKind === "datetime" && (
                <label>
                  Время
                  <input
                    type="time"
                    required
                    value={draft.dueTime}
                    onChange={(event) => patch({ dueTime: event.target.value })}
                  />
                </label>
              )}
              <label>
                Часовой пояс IANA
                <input
                  list="axis-timezones"
                  required
                  value={draft.dueZone}
                  onChange={(event) => patch({ dueZone: event.target.value })}
                  placeholder="Europe/Moscow"
                />
              </label>
              <datalist id="axis-timezones">
                {zones.map((item) => (
                  <option key={item} value={item} />
                ))}
              </datalist>
            </>
          )}
        </fieldset>
        {(localError || conflict) && (
          <p role="alert" className="error">
            {localError || conflict}
          </p>
        )}
        {conflict && onReload && (
          <button type="button" className="secondary" onClick={onReload}>
            Заменить черновик актуальной карточкой
          </button>
        )}
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={onClose}>
            Отмена
          </button>
          <button disabled={busy || !!conflict}>
            {project ? "Сохранить" : "Создать"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
