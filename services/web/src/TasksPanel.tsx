import { useMemo, useState } from "react";
import { formatDue } from "./time";
import {
  applyLocalFilters,
  buildTree,
  childProgress,
  dueDay,
  flattenTree,
  isClosed,
  PRIORITY_LABEL,
  sortTasks,
  STATUS_LABEL,
  type TreeNode,
} from "./task";
import type {
  Agent,
  Panel,
  Project,
  Section,
  Session,
  TaskFilters,
  TaskSummary,
} from "./types";

function TaskRow({
  node,
  zone,
  collapsed,
  completing,
  focused,
  writable,
  parentTitle,
  onToggle,
  onOpen,
  onComplete,
  onFocus,
}: {
  node: TreeNode;
  zone: string;
  collapsed: Set<string>;
  completing: string | null;
  focused: string | null;
  writable: boolean;
  parentTitle?: string;
  onToggle: (id: string) => void;
  onOpen: (id: string) => void;
  onComplete: (task: TaskSummary) => void;
  onFocus: (id: string) => void;
}) {
  const task = node.task;
  const progress = childProgress(node);
  const closed = isClosed(task);
  return (
    <div
      id={"task-row-" + task.id}
      className={
        "task-row" +
        (focused === task.id ? " chosen" : "") +
        (completing === task.id ? " completing" : "") +
        (closed ? " done" : "")
      }
      style={{ paddingLeft: 8 + node.depth * 18 }}
      tabIndex={0}
      onFocus={() => onFocus(task.id)}
      onKeyDown={(event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          onOpen(task.id);
        }
      }}
    >
      {node.children.length > 0 ? (
        <button
          type="button"
          className="tree-toggle"
          aria-label={collapsed.has(task.id) ? "Развернуть" : "Свернуть"}
          onClick={() => onToggle(task.id)}
        >
          {collapsed.has(task.id) ? "▸" : "▾"}
        </button>
      ) : (
        <span className="tree-toggle spacer" />
      )}
      <label className="task-check">
        <input
          type="checkbox"
          checked={task.status === "done"}
          disabled={!writable || task.status === "cancelled"}
          aria-label={task.status === "done" ? "Открыть заново" : "Завершить"}
          onChange={() => onComplete(task)}
        />
        <span className="check-ring" />
      </label>
      <button
        type="button"
        className="task-main"
        onClick={() => onOpen(task.id)}
      >
        <strong>{task.title}</strong>
        <small>
          {PRIORITY_LABEL[task.priority] ?? task.priority}
          {" · "}
          {STATUS_LABEL[task.status] ?? task.status}
          {task.due ? " · " + formatDue(task.due, zone) : ""}
          {task.plan_date
            ? " · план " + task.plan_date.split("-").reverse().join(".")
            : ""}
          {progress.total ? " · " + progress.done + "/" + progress.total : ""}
          {parentTitle ? " · в «" + parentTitle + "»" : ""}
        </small>
      </button>
    </div>
  );
}

export function TasksPanel({
  title,
  subtitle,
  panel,
  tasks,
  sections,
  projects,
  agents,
  session,
  zone,
  busy,
  filters,
  collapsed,
  doneFolded,
  completing,
  focused,
  quick,
  writable,
  showSections,
  hasMore,
  onFilters,
  onQuick,
  onCreate,
  onOpen,
  onComplete,
  onToggle,
  onFoldDone,
  onFocus,
  onMore,
}: {
  title: string;
  subtitle: string;
  panel: Panel;
  tasks: TaskSummary[];
  sections: Section[];
  projects: Project[];
  agents: Agent[];
  session: Session;
  zone: string;
  busy: boolean;
  filters: TaskFilters;
  collapsed: Set<string>;
  doneFolded: boolean;
  completing: string | null;
  focused: string | null;
  quick: string;
  writable: boolean;
  showSections: boolean;
  hasMore?: boolean;
  onFilters: (filters: TaskFilters) => void;
  onQuick: (value: string) => void;
  onCreate: () => void;
  onOpen: (id: string) => void;
  onComplete: (task: TaskSummary) => void;
  onToggle: (id: string) => void;
  onFoldDone: () => void;
  onFocus: (id: string) => void;
  onMore?: () => void;
}) {
  const [showFilters, setShowFilters] = useState(false);
  const filtered = useMemo(
    () => applyLocalFilters(tasks, filters, zone),
    [tasks, filters, zone],
  );
  const open = filtered.filter((task) => !isClosed(task));
  const done = sortTasks(
    filtered.filter((task) => isClosed(task)),
    filters.sort,
  );
  const titles = useMemo(() => {
    const map = new Map(tasks.map((task) => [task.id, task.title]));
    return map;
  }, [tasks]);
  const treeMode =
    panel !== "search" && panel !== "archive" && panel !== "trash";

  function rows(list: TaskSummary[]) {
    if (!treeMode)
      return sortTasks(list, filters.sort).map((task) => (
        <TaskRow
          key={task.id}
          node={{ task, children: [], depth: 0 }}
          zone={zone}
          collapsed={collapsed}
          completing={completing}
          focused={focused}
          writable={writable && panel !== "trash" && panel !== "archive"}
          parentTitle={task.parent_id ? titles.get(task.parent_id) : undefined}
          onToggle={onToggle}
          onOpen={onOpen}
          onComplete={onComplete}
          onFocus={onFocus}
        />
      ));
    return flattenTree(buildTree(list, filters.sort), collapsed).map((node) => (
      <TaskRow
        key={node.task.id}
        node={node}
        zone={zone}
        collapsed={collapsed}
        completing={completing}
        focused={focused}
        writable={writable}
        onToggle={onToggle}
        onOpen={onOpen}
        onComplete={onComplete}
        onFocus={onFocus}
      />
    ));
  }

  const groups = showSections
    ? [
        {
          id: "",
          name: "Без раздела",
          items: open.filter(
            (task) =>
              !task.section_id ||
              !sections.some((section) => section.id === task.section_id),
          ),
        },
        ...sections.map((section) => ({
          id: section.id,
          name: section.name,
          items: open.filter((task) => task.section_id === section.id),
        })),
      ]
    : [{ id: "all", name: "", items: open }];

  return (
    <section className="task-pane">
      <div className="heading">
        <div>
          <p className="eyebrow">ЗАДАЧИ</p>
          <h1>{title}</h1>
          <p className="muted">{subtitle}</p>
        </div>
      </div>
      {writable && (
        <form
          className="quick-add"
          onSubmit={(event) => {
            event.preventDefault();
            onCreate();
          }}
        >
          <input
            id="quick-title"
            maxLength={200}
            placeholder="Новая задача · достаточно названия"
            value={quick}
            disabled={busy}
            onChange={(event) => onQuick(event.target.value)}
          />
          <button disabled={busy || !quick.trim()}>Добавить</button>
        </form>
      )}
      <div className="task-tools">
        <label className="search-label">
          Поиск
          <input
            id="task-search"
            maxLength={200}
            value={filters.q}
            placeholder="Название или описание"
            onChange={(event) =>
              onFilters({ ...filters, q: event.target.value })
            }
          />
        </label>
        <label>
          Сортировка
          <select
            value={filters.sort}
            onChange={(event) =>
              onFilters({ ...filters, sort: event.target.value })
            }
          >
            <option value="priority">Приоритет</option>
            <option value="due">Срок</option>
            <option value="updated">Обновление</option>
            <option value="title">Название</option>
          </select>
        </label>
        <button
          type="button"
          className="secondary"
          onClick={() => setShowFilters((value) => !value)}
        >
          Фильтры
        </button>
      </div>
      {showFilters && (
        <div className="filter-grid">
          {panel !== "inbox" && panel !== "projects" && (
            <label>
              Проект
              <select
                value={filters.project_id}
                onChange={(event) =>
                  onFilters({ ...filters, project_id: event.target.value })
                }
              >
                <option value="">Все</option>
                <option value="inbox">Входящие</option>
                {projects
                  .filter((item) => item.status !== "archived")
                  .map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.name}
                    </option>
                  ))}
              </select>
            </label>
          )}
          <label>
            Состояние
            <select
              value={filters.status}
              onChange={(event) =>
                onFilters({ ...filters, status: event.target.value })
              }
            >
              <option value="">Все</option>
              <option value="open">Открытые</option>
              {Object.entries(STATUS_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Приоритет
            <select
              value={filters.priority}
              onChange={(event) =>
                onFilters({ ...filters, priority: event.target.value })
              }
            >
              <option value="">Все</option>
              {Object.entries(PRIORITY_LABEL).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Исполнитель
            <select
              value={filters.assignee_id}
              onChange={(event) =>
                onFilters({ ...filters, assignee_id: event.target.value })
              }
            >
              <option value="">Все</option>
              <option value={session.user_id}>Я</option>
              {agents.map((agent) => (
                <option key={agent.id} value={agent.id}>
                  {agent.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Срок
            <select
              value={filters.due}
              onChange={(event) =>
                onFilters({ ...filters, due: event.target.value })
              }
            >
              <option value="">Все</option>
              <option value="late">Просрочено</option>
              <option value="today">Сегодня</option>
              <option value="future">Позже</option>
              <option value="none">Без срока</option>
            </select>
          </label>
        </div>
      )}
      {open.length === 0 && done.length === 0 ? (
        <div className="empty compact">
          <span>☰</span>
          <h2>Задач пока нет</h2>
          <p>Запишите дело по названию или измените фильтры.</p>
        </div>
      ) : (
        groups.map((group) =>
          showSections && group.items.length === 0 && group.id ? (
            <div key={group.id} className="pr-section-block">
              <div className="pr-section">{group.name} · 0</div>
            </div>
          ) : group.items.length === 0 && showSections && !group.id ? (
            <div key="none" className="pr-section-block">
              <div className="pr-section">Без раздела · 0</div>
            </div>
          ) : group.items.length === 0 ? null : (
            <div key={group.id || "root"} className="pr-section-block">
              {group.name && (
                <div className="pr-section">
                  {group.name} · {group.items.length}
                </div>
              )}
              {rows(group.items)}
            </div>
          ),
        )
      )}
      {done.length > 0 && (
        <div className="done-group">
          <button type="button" className="secondary" onClick={onFoldDone}>
            {doneFolded ? "Показать выполненные" : "Скрыть выполненные"} ·{" "}
            {done.length}
          </button>
          {!doneFolded &&
            done.map((task) => (
              <TaskRow
                key={task.id}
                node={{ task, children: [], depth: 0 }}
                zone={zone}
                collapsed={collapsed}
                completing={completing}
                focused={focused}
                writable={writable && panel !== "trash"}
                onToggle={onToggle}
                onOpen={onOpen}
                onComplete={onComplete}
                onFocus={onFocus}
              />
            ))}
        </div>
      )}
      {hasMore && onMore && (
        <div className="dialog-actions">
          <button
            type="button"
            className="secondary"
            disabled={busy}
            onClick={onMore}
          >
            Показать ещё
          </button>
        </div>
      )}
    </section>
  );
}

export function CalendarPane({
  day,
  zone,
  tasks,
  onDay,
  onOpen,
}: {
  day: string;
  zone: string;
  tasks: TaskSummary[];
  onDay: (day: string) => void;
  onOpen: (id: string) => void;
}) {
  const planned = tasks.filter((task) => task.plan_date === day);
  const dueToday = tasks.filter((task) => dueDay(task.due, zone) === day);
  function shift(delta: number) {
    const date = new Date(day + "T12:00:00");
    date.setDate(date.getDate() + delta);
    const next = date.toISOString().slice(0, 10);
    onDay(next);
  }
  return (
    <section className="calendar-pane">
      <div className="heading">
        <div>
          <p className="eyebrow">КАЛЕНДАРЬ</p>
          <h2>{day.split("-").reverse().join(".")}</h2>
        </div>
        <div className="actions">
          <button type="button" className="secondary" onClick={() => shift(-1)}>
            ←
          </button>
          <button type="button" className="secondary" onClick={() => shift(1)}>
            →
          </button>
        </div>
      </div>
      <p className="muted">Дела с плановой датой и сроком на выбранный день.</p>
      <h3>План дня · {planned.length}</h3>
      {planned.length === 0 && <p className="muted">На этот день плана нет.</p>}
      {planned.map((task) => (
        <button
          key={task.id}
          type="button"
          className="project-row"
          onClick={() => onOpen(task.id)}
        >
          <strong>{task.title}</strong>
          <small>
            {PRIORITY_LABEL[task.priority] ?? task.priority} ·{" "}
            {STATUS_LABEL[task.status] ?? task.status}
          </small>
        </button>
      ))}
      <h3>Срок сегодня · {dueToday.length}</h3>
      {dueToday.length === 0 && (
        <p className="muted">На этот день сроков нет.</p>
      )}
      {dueToday.map((task) => (
        <button
          key={"due-" + task.id}
          type="button"
          className="project-row"
          onClick={() => onOpen(task.id)}
        >
          <strong>{task.title}</strong>
          <small>{task.due ? formatDue(task.due, zone) : ""}</small>
        </button>
      ))}
    </section>
  );
}
