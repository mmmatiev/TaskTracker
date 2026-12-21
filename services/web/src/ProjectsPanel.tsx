import type { ReactNode } from "react";
import { MarkdownView } from "./markdown";
import { formatDue } from "./time";
import type { Project, Section, TaskSummary } from "./types";

function statusLabel(status: Project["status"]) {
  if (status === "completed") return "Завершён";
  if (status === "archived") return "В архиве";
  return "Активен";
}

export function ProjectsPanel({
  project,
  sections,
  tasks,
  zone,
  busy,
  archivedView,
  children,
  onEdit,
  onContext,
  onSections,
  onComplete,
  onReopen,
  onArchive,
  onRestore,
  onCreate,
}: {
  project: Project | null;
  sections: Section[];
  tasks: TaskSummary[];
  zone: string;
  busy: boolean;
  archivedView: boolean;
  children?: ReactNode;
  onEdit: () => void;
  onContext: () => void;
  onSections: () => void;
  onComplete: () => void;
  onReopen: () => void;
  onArchive: () => void;
  onRestore: () => void;
  onCreate: () => void;
}) {
  if (!project)
    return (
      <section>
        <div className="heading">
          <div>
            <h2>{archivedView ? "Архив проектов" : "Проекты"}</h2>
            <p className="muted">
              Создайте проект, чтобы вести цель, разделы и инструкции.
            </p>
          </div>
          {!archivedView && (
            <button disabled={busy} onClick={onCreate}>
              Новый проект
            </button>
          )}
        </div>
        <div className="empty">
          <span>↗</span>
          <h2>{archivedView ? "Архив пуст" : "Пока нет проектов"}</h2>
          <p>
            {archivedView
              ? "Восстановленный проект вернётся с прежним состоянием."
              : "Первый проект откроется из бокового меню."}
          </p>
        </div>
      </section>
    );
  const writable = project.status !== "archived";
  const counts = project.task_counts ?? { total: 0, done: 0, open: 0 };
  const unsectioned = tasks.filter(
    (task) =>
      !task.section_id ||
      !sections.some((section) => section.id === task.section_id),
  );
  return (
    <section>
      <div className="heading">
        <div>
          <p className="eyebrow">ПРОЕКТ</p>
          <h2>{project.name}</h2>
          <p className="muted">
            {statusLabel(project.status)}
            {project.due ? " · до " + formatDue(project.due, zone) : ""}
            {" · готово "}
            {counts.done} из {counts.total}
            {" · открыто "}
            {counts.open}
          </p>
        </div>
        <div className="actions">
          {writable && (
            <button className="secondary" disabled={busy} onClick={onEdit}>
              Изменить
            </button>
          )}
          <button className="secondary" disabled={busy} onClick={onContext}>
            Контекст · №{project.context_version}
          </button>
          <button className="secondary" disabled={busy} onClick={onSections}>
            Разделы · {sections.length}
          </button>
        </div>
      </div>
      {project.goal && (
        <div className="card">
          <h2>Цель</h2>
          <p>{project.goal}</p>
        </div>
      )}
      {project.description_md && (
        <div className="card project-block">
          <h2>Описание</h2>
          <MarkdownView source={project.description_md} />
        </div>
      )}
      <div className="card project-block">
        <div className="heading">
          <h2>Разделы</h2>
          {writable && (
            <button className="secondary" disabled={busy} onClick={onSections}>
              Управление разделами
            </button>
          )}
        </div>
        <div className="pr-section-block">
          <div className="pr-section">
            Без раздела · {unsectioned.length}
            {unsectioned.length
              ? " · готово " +
                unsectioned.filter((task) => task.status === "done").length
              : ""}
          </div>
        </div>
        {sections.map((section) => {
          const items = tasks.filter((task) => task.section_id === section.id);
          const done = items.filter((task) => task.status === "done").length;
          return (
            <div key={section.id} className="pr-section-block">
              <div className="pr-section">
                {section.name} · {items.length}
                {items.length ? " · готово " + done : ""}
              </div>
            </div>
          );
        })}
      </div>
      {children}
      <div className="actions project-block">
        {project.status === "archived" ? (
          <button disabled={busy} onClick={onRestore}>
            Восстановить проект
          </button>
        ) : (
          <>
            {project.status === "completed" ? (
              <button className="secondary" disabled={busy} onClick={onReopen}>
                Открыть заново
              </button>
            ) : (
              <button
                className="secondary"
                disabled={busy}
                onClick={onComplete}
              >
                Завершить проект
              </button>
            )}
            <button className="secondary" disabled={busy} onClick={onArchive}>
              Архивировать проект
            </button>
          </>
        )}
      </div>
    </section>
  );
}
