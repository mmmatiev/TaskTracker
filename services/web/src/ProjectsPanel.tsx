import { MarkdownView } from "./markdown";
import { formatDue } from "./time";
import type { Project, Section } from "./types";

function statusLabel(status: Project["status"]) {
  if (status === "completed") return "Завершён";
  if (status === "archived") return "В архиве";
  return "Активен";
}

export function ProjectsPanel({
  project,
  sections,
  zone,
  busy,
  archivedView,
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
  zone: string;
  busy: boolean;
  archivedView: boolean;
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
            <h1>{archivedView ? "Архив проектов" : "Проекты"}</h1>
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
  return (
    <section>
      <div className="heading">
        <div>
          <p className="eyebrow">ПРОЕКТ</p>
          <h1>{project.name}</h1>
          <p className="muted">
            {statusLabel(project.status)}
            {project.due ? " · до " + formatDue(project.due, zone) : ""}
            {" · готово "}
            {project.task_counts?.done ?? 0} из{" "}
            {project.task_counts?.total ?? 0}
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
          <h2>Задачи</h2>
          {writable && (
            <button className="secondary" disabled={busy} onClick={onSections}>
              Управление разделами
            </button>
          )}
        </div>
        {sections.length === 0 ? (
          <div className="empty compact">
            <span>☰</span>
            <h2>Задач пока нет</h2>
            <p>
              Список задач появится на следующем этапе. Разделы уже можно вести.
            </p>
          </div>
        ) : (
          <>
            <div className="pr-section-block">
              <div className="pr-section">Без раздела · 0</div>
              <p className="muted">Задач пока нет.</p>
            </div>
            {sections.map((section) => (
              <div key={section.id} className="pr-section-block">
                <div className="pr-section">{section.name} · 0</div>
                <p className="muted">В этом разделе пока нет задач.</p>
              </div>
            ))}
          </>
        )}
      </div>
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
