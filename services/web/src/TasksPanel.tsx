import { useMemo, useState } from "react";
import { Icon } from "./icons";
import { formatDay, formatDue, shiftIso } from "./time";
import {
  applyLocalFilters,
  buildTree,
  childProgress,
  dayBucket,
  dueDay,
  flattenTree,
  isClosed,
  PRIORITY_LABEL,
  projectColor,
  sortTasks,
  STATUS_LABEL,
  todayIso,
  type DayBucket,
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

const DAY_GROUPS: { id: DayBucket; name: string }[] = [
  { id: "overdue", name: "Просрочено" },
  { id: "planned", name: "План" },
  { id: "due", name: "Срок" },
  { id: "carried", name: "С прошлых дней" },
  { id: "done", name: "Выполнено" },
];

function priorityClass(priority: string) {
  if (priority === "P1") return " p1";
  if (priority === "P2") return " p2";
  return "";
}

function TaskRow({
  node,
  zone,
  today,
  projects,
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
  today: string;
  projects: Project[];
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
  const due = dueDay(task.due, zone);
  const late = Boolean(due && due < today && !closed);
  const project = projects.find((item) => item.id === task.project_id);
  const priority =
    task.priority === "P1"
      ? "Срочно"
      : task.priority === "P2"
        ? "Высокий"
        : task.priority === "P4"
          ? "Низкий"
          : "";
  const bits = [
    project?.name ?? "Входящие",
    !closed ? priority : "",
    !closed && task.status !== "planned"
      ? (STATUS_LABEL[task.status] ?? task.status)
      : "",
    progress.total ? progress.done + "/" + progress.total : "",
    !closed && task.due ? "Срок " + formatDue(task.due, zone) : "",
    task.plan_date && task.plan_date !== today ? formatDay(task.plan_date) : "",
    parentTitle ? "↳ " + parentTitle : "",
  ].filter(Boolean);
  return (
    <div
      id={"task-row-" + task.id}
      className={
        "taskline" +
        (focused === task.id ? " chosen" : "") +
        (completing === task.id ? " checking" : "") +
        (closed ? " done" : "")
      }
      style={{ paddingLeft: node.depth * 16 }}
    >
      <button
        type="button"
        className={"tick" + priorityClass(task.priority)}
        aria-label={
          (task.status === "done" ? "Открыть заново" : "Завершить") +
          " · " +
          task.title
        }
        disabled={
          !writable || task.status === "cancelled" || completing === task.id
        }
        onClick={() => onComplete(task)}
      >
        <i>{task.status === "done" ? <Icon name="check" size={13} /> : null}</i>
      </button>
      {node.children.length > 0 ? (
        <button
          type="button"
          className="branch"
          aria-expanded={!collapsed.has(task.id)}
          aria-label={collapsed.has(task.id) ? "Развернуть" : "Свернуть"}
          onClick={() => onToggle(task.id)}
        >
          <Icon
            name={collapsed.has(task.id) ? "chevron-right" : "chevron-down"}
            size={14}
          />
          {node.children.length}
        </button>
      ) : null}
      <button
        type="button"
        id={"row-" + task.id}
        className="taskname"
        onClick={() => onOpen(task.id)}
        onFocus={() => onFocus(task.id)}
      >
        <b>{task.title}</b>
        <small>
          <i
            className="dot"
            style={{ background: projectColor(task.project_id) }}
          />
          {bits.map((bit, index) => (
            <span
              key={index}
              className={late && bit.startsWith("Срок") ? "late" : ""}
            >
              {bit}
            </span>
          ))}
        </small>
      </button>
    </div>
  );
}

function DayNav({
  day,
  today,
  onDay,
}: {
  day: string;
  today: string;
  onDay: (day: string) => void;
}) {
  return (
    <div className="daynav">
      <button
        type="button"
        className="ib"
        aria-label="Предыдущий день"
        onClick={() => onDay(shiftIso(day, -1))}
      >
        <Icon name="chevron-left" />
      </button>
      <input
        type="date"
        aria-label="День списка"
        value={day}
        onChange={(event) => {
          if (event.target.value) onDay(event.target.value);
        }}
      />
      <button
        type="button"
        className="ib"
        aria-label="Следующий день"
        onClick={() => onDay(shiftIso(day, 1))}
      >
        <Icon name="chevron-right" />
      </button>
      <button type="button" onClick={() => onDay(today)}>
        Сегодня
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
  day,
  today,
  showDayNav,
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
  onDay,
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
  day: string;
  today: string;
  showDayNav?: boolean;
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
  onDay: (day: string) => void;
}) {
  const [showFilters, setShowFilters] = useState(false);
  const filtered = useMemo(
    () => (panel === "today" ? tasks : applyLocalFilters(tasks, filters, zone)),
    [tasks, filters, zone, panel],
  );
  const titles = useMemo(
    () => new Map(tasks.map((task) => [task.id, task.title])),
    [tasks],
  );
  const treeMode =
    panel !== "search" && panel !== "archive" && panel !== "trash";
  const todayMode = panel === "today";

  function rows(list: TaskSummary[], nested: boolean) {
    const nodes = nested
      ? flattenTree(buildTree(list, filters.sort), collapsed)
      : sortTasks(list, filters.sort).map((task) => ({
          task,
          children: [] as TreeNode[],
          depth: 0,
        }));
    return nodes.map((node) => (
      <TaskRow
        key={node.task.id}
        node={node}
        zone={zone}
        today={today}
        projects={projects}
        collapsed={collapsed}
        completing={completing}
        focused={focused}
        writable={writable && panel !== "trash" && panel !== "archive"}
        parentTitle={
          !nested && node.task.parent_id
            ? titles.get(node.task.parent_id)
            : undefined
        }
        onToggle={onToggle}
        onOpen={onOpen}
        onComplete={onComplete}
        onFocus={onFocus}
      />
    ));
  }

  const open = filtered.filter((task) => !isClosed(task));
  const done = sortTasks(
    filtered.filter((task) => isClosed(task)),
    filters.sort,
  );
  const sectionGroups = showSections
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
    : [
        {
          id: "all",
          name: panel === "inbox" || panel === "tasks" ? "Задачи" : "",
          items: open,
        },
      ];

  const dayGroups = todayMode
    ? DAY_GROUPS.map((group) => ({
        ...group,
        items: filtered.filter(
          (task) => dayBucket(task, day, zone, today) === group.id,
        ),
      })).filter((group) => group.items.length > 0)
    : [];

  let sorterPlaced = false;
  const placeholder =
    panel === "today"
      ? "Добавить на " + (day === today ? "сегодня" : formatDay(day) || "день")
      : "Добавить задачу";

  return (
    <section className="task-pane" aria-label={title}>
      {showDayNav && <DayNav day={day || today} today={today} onDay={onDay} />}
      {writable && (
        <form
          className="rapid"
          onSubmit={(event) => {
            event.preventDefault();
            onCreate();
          }}
        >
          <span className="ib" aria-hidden="true">
            <Icon name="plus" />
          </span>
          <input
            id="quick-title"
            maxLength={200}
            placeholder={placeholder}
            aria-label="Быстрая запись"
            autoComplete="off"
            value={quick}
            disabled={busy}
            onChange={(event) => onQuick(event.target.value)}
          />
          <kbd>Enter</kbd>
        </form>
      )}
      {panel !== "today" && panel !== "archive" && panel !== "trash" && (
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
            aria-expanded={showFilters}
            onClick={() => setShowFilters((value) => !value)}
          >
            Фильтры
          </button>
        </div>
      )}
      {panel === "search" && (
        <p className="sr-only" id="search-hint">
          {subtitle}
        </p>
      )}
      {showFilters && panel !== "today" && (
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
      <div className="list-scroll" id="list">
        {todayMode ? (
          dayGroups.length === 0 ? (
            <div className="empty compact">
              <Icon name="check-check" size={32} />
              <strong>Здесь пока пусто</strong>
              <p>Добавьте дело выше или выберите другой день.</p>
            </div>
          ) : (
            dayGroups.map((group) => {
              const isDone = group.id === "done";
              const showSorter = !isDone && !sorterPlaced;
              if (showSorter) sorterPlaced = true;
              return (
                <div key={group.id}>
                  <div
                    className={
                      "group" + (group.id === "overdue" ? " late" : "")
                    }
                  >
                    {isDone ? (
                      <button
                        type="button"
                        id="toggleDone"
                        aria-expanded={!doneFolded}
                        onClick={onFoldDone}
                      >
                        <Icon
                          name={doneFolded ? "chevron-right" : "chevron-down"}
                          size={16}
                        />
                        Выполнено <span>{group.items.length}</span>
                      </button>
                    ) : (
                      <>
                        {group.name} <span>{group.items.length}</span>
                      </>
                    )}
                    {showSorter && (
                      <button
                        type="button"
                        className={
                          "ib sorter" +
                          (filters.sort === "priority" ? " sorted" : "")
                        }
                        aria-label={
                          filters.sort === "priority"
                            ? "По порядку обновления"
                            : "Сначала важные"
                        }
                        onClick={() =>
                          onFilters({
                            ...filters,
                            sort:
                              filters.sort === "priority"
                                ? "updated"
                                : "priority",
                          })
                        }
                      >
                        <Icon name="arrow-down-up" size={16} />
                      </button>
                    )}
                  </div>
                  {(!isDone || !doneFolded) &&
                    rows(group.items, !isDone && treeMode)}
                </div>
              );
            })
          )
        ) : open.length === 0 && done.length === 0 ? (
          <div className="empty compact">
            <Icon
              name={panel === "search" ? "search" : "check-check"}
              size={32}
            />
            <strong>
              {panel === "search" ? "Ничего не найдено" : "Здесь пока пусто"}
            </strong>
            <p>
              {panel === "search"
                ? "Введите название или измените фильтры."
                : "Запишите дело по названию или измените фильтры."}
            </p>
          </div>
        ) : (
          <>
            {sectionGroups.map((group) =>
              showSections && group.items.length === 0 ? (
                <div key={group.id || "none"} className="pr-section-block">
                  <div className="group">
                    {group.name} <span>0</span>
                  </div>
                </div>
              ) : group.items.length === 0 ? null : (
                <div key={group.id || "root"}>
                  {group.name && (
                    <div className="group">
                      {group.name} <span>{group.items.length}</span>
                    </div>
                  )}
                  {rows(group.items, treeMode)}
                </div>
              ),
            )}
            {done.length > 0 && (
              <div>
                <div className="group">
                  <button
                    type="button"
                    id="toggleDone"
                    aria-expanded={!doneFolded}
                    onClick={onFoldDone}
                  >
                    <Icon
                      name={doneFolded ? "chevron-right" : "chevron-down"}
                      size={16}
                    />
                    Выполнено <span>{done.length}</span>
                  </button>
                </div>
                {!doneFolded && rows(done, false)}
              </div>
            )}
          </>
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
      </div>
    </section>
  );
}

function DayCard({
  task,
  zone,
  projects,
  completing,
  onOpen,
  onComplete,
}: {
  task: TaskSummary;
  zone: string;
  projects: Project[];
  completing: string | null;
  onOpen: (id: string) => void;
  onComplete: (task: TaskSummary) => void;
}) {
  const project = projects.find((item) => item.id === task.project_id);
  const closed = isClosed(task);
  const due = task.due ? formatDue(task.due, zone) : "";
  return (
    <article
      className={
        "cal-event cal-kind-task" +
        (closed ? " cal-done" : "") +
        (completing === task.id ? " checking" : "")
      }
    >
      <button
        type="button"
        className={"cal-check tick" + priorityClass(task.priority)}
        aria-label={
          (task.status === "done" ? "Открыть заново" : "Завершить") +
          " · " +
          task.title
        }
        disabled={closed && task.status === "cancelled"}
        onClick={() => onComplete(task)}
      >
        <i>{task.status === "done" ? <Icon name="check" size={12} /> : null}</i>
      </button>
      <button
        type="button"
        className="cal-open"
        onClick={() => onOpen(task.id)}
      >
        <strong>{task.title}</strong>
        <span className="cal-meta">
          <small>{project?.name ?? "Входящие"}</small>
          {due ? <span>{due}</span> : null}
          {!closed && task.status !== "planned" ? (
            <span>{STATUS_LABEL[task.status] ?? task.status}</span>
          ) : null}
        </span>
      </button>
    </article>
  );
}

export function CalendarPane({
  day,
  today,
  zone,
  tasks,
  projects,
  completing,
  onDay,
  onOpen,
  onComplete,
}: {
  day: string;
  today: string;
  zone: string;
  tasks: TaskSummary[];
  projects: Project[];
  completing: string | null;
  onDay: (day: string) => void;
  onOpen: (id: string) => void;
  onComplete: (task: TaskSummary) => void;
}) {
  const selected = day || today;
  const overdue =
    selected === today
      ? tasks.filter((task) => {
          const dueDate = dueDay(task.due, zone);
          return Boolean(dueDate && dueDate < today && !isClosed(task));
        })
      : [];
  const overdueIds = new Set(overdue.map((task) => task.id));
  const planned = tasks.filter(
    (task) => task.plan_date === selected && !overdueIds.has(task.id),
  );
  const due = tasks.filter((task) => {
    const dueDate = dueDay(task.due, zone);
    return (
      dueDate === selected &&
      task.plan_date !== selected &&
      !overdueIds.has(task.id)
    );
  });
  const blocks = [
    { id: "overdue", name: "Просрочено", items: overdue },
    { id: "planned", name: "План", items: planned },
    { id: "due", name: "Срок", items: due },
  ].filter((block) => block.items.length > 0);
  return (
    <section className="cal-panel" aria-label="Календарь дня">
      <div className="cal-bar">
        <button
          type="button"
          className="cal-button"
          aria-label="Предыдущий день"
          onClick={() => onDay(shiftIso(selected, -1))}
        >
          <Icon name="chevron-left" size={16} />
        </button>
        <label className="cal-date">
          {formatDay(selected, true)}
          <input
            type="date"
            aria-label="Выбрать день"
            value={selected}
            onChange={(event) => {
              if (event.target.value) onDay(event.target.value);
            }}
          />
        </label>
        <button
          type="button"
          className="cal-button"
          aria-label="Следующий день"
          onClick={() => onDay(shiftIso(selected, 1))}
        >
          <Icon name="chevron-right" size={16} />
        </button>
        <button
          type="button"
          className="cal-button cal-today"
          onClick={() => onDay(today || todayIso(zone))}
        >
          Сегодня
        </button>
      </div>
      <div className="cal-scroll">
        {blocks.length === 0 ? (
          <div className="empty compact">
            <Icon name="calendar" size={32} />
            <strong>На этот день пусто</strong>
            <p>Дела с плановой датой и сроком появятся здесь.</p>
          </div>
        ) : (
          blocks.map((block) => (
            <div key={block.id} className="cal-day-block">
              <h3 className={block.id === "overdue" ? "late" : ""}>
                {block.name} <span>{block.items.length}</span>
              </h3>
              {block.items.map((task) => (
                <DayCard
                  key={block.id + task.id}
                  task={task}
                  zone={zone}
                  projects={projects}
                  completing={completing}
                  onOpen={onOpen}
                  onComplete={onComplete}
                />
              ))}
            </div>
          ))
        )}
      </div>
    </section>
  );
}
