"use strict";

const $ = (id) => document.getElementById(id);
const outcomes = {on_time: "В срок", late: "С опозданием", no_deadline: "Без дедлайна"};
const format = new Intl.DateTimeFormat("ru", {dateStyle: "medium", timeStyle: "short"});
let activePage = "tasks";
let loadSequence = 0;
let editing = null;
let deleting = null;

async function request(path, method = "GET", values) {
  let response;
  try {
    response = await fetch("/api" + path, {
      method,
      headers: values ? {"Content-Type": "application/json"} : undefined,
      body: values ? JSON.stringify(values) : undefined,
      signal: AbortSignal.timeout(9000)
    });
  } catch {
    throw new Error("Не удалось связаться с приложением. Повторите попытку.");
  }
  const messages = {
    404: "Эта задача уже удалена.",
    422: "Проверьте название и дату дедлайна.",
    503: "База данных временно недоступна. Повторите попытку."
  };
  if (!response.ok) {
    throw new Error(messages[response.status] || "Сервис временно недоступен. Повторите попытку.");
  }
  return response.status === 204 ? null : response.json();
}

function errorAt(element, message = "") {
  element.textContent = message;
  element.hidden = !message;
}

function element(tag, className, content) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (content) node.textContent = content;
  return node;
}

function button(label, className, action) {
  const node = element("button", className, label);
  node.type = "button";
  node.addEventListener("click", action);
  return node;
}

async function action(control, error, work) {
  control.disabled = true;
  errorAt(error);
  try {
    await work();
  } catch (failure) {
    errorAt(error, failure.message);
  } finally {
    control.disabled = false;
  }
}

function taskRow(task) {
  const row = element("li", "row");
  if (task.completed_at) {
    const done = element("span", "completion done", "✓");
    done.setAttribute("aria-label", "Выполнена");
    row.append(done);
  } else {
    const complete = button("○", "completion", () => action(complete, $("error"), async () => {
      row.replaceWith(taskRow(await request(`/tasks/${task.id}/complete`, "POST")));
      await loadPage();
    }));
    complete.setAttribute("aria-label", `Завершить задачу «${task.title}»`);
    row.append(complete);
  }
  const details = element("div", "details");
  const state = task.completed_at ? "Выполнена" : "Открыта";
  const deadline = task.deadline ? "Дедлайн " + format.format(new Date(task.deadline)) : "Без дедлайна";
  details.append(element("strong", "", task.title), element("p", "", state + " · " + deadline));
  const actions = element("div", "actions");
  actions.append(
    button("Изменить", "action", () => openEdit(task)),
    button("Удалить", "action", () => openDelete(task))
  );
  row.append(details, actions);
  return row;
}

function historyRow(entry) {
  const row = element("li", "row");
  const details = element("div", "details");
  details.append(
    element("strong", "", entry.title),
    element("p", "", "Завершена " + format.format(new Date(entry.completed_at)))
  );
  row.append(details, element("span", "tag " + entry.outcome, outcomes[entry.outcome]));
  return row;
}

async function loadPage() {
  const page = activePage;
  const seq = ++loadSequence;
  try {
    const data = await request("/" + page);
    if (seq !== loadSequence) return;
    const list = $(page + "-list");
    list.replaceChildren(...data.map(page === "tasks" ? taskRow : historyRow));
    $(page + "-empty").hidden = data.length !== 0;
    const summary = page === "tasks"
      ? `Открыто: ${data.filter((task) => !task.completed_at).length} · Выполнено: ${data.filter((task) => task.completed_at).length}`
      : `Записей: ${data.length}`;
    $(page === "tasks" ? "task-summary" : "history-summary").textContent = summary;
  } catch (failure) {
    if (seq === loadSequence) {
      $(page === "tasks" ? "task-summary" : "history-summary").textContent = "Не удалось обновить данные";
      errorAt($("error"), failure.message);
    }
  }
}

function showPage(page) {
  activePage = page;
  for (const name of ["tasks", "history"]) {
    $(name + "-panel").hidden = name !== page;
    if (name === page) $(name + "-tab").setAttribute("aria-current", "page");
    else $(name + "-tab").removeAttribute("aria-current");
  }
  errorAt($("error"));
  loadPage();
}

function localInputValue(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

function valuesFrom(form) {
  const data = new FormData(form);
  return {
    title: data.get("title").trim(),
    deadline: data.get("deadline") ? new Date(data.get("deadline")).toISOString() : null
  };
}

function openEdit(task) {
  editing = task;
  const form = $("edit-form");
  form.elements.title.value = task.title;
  form.elements.deadline.value = localInputValue(task.deadline);
  errorAt($("edit-error"));
  $("edit-dialog").showModal();
}

function openDelete(task) {
  deleting = task.id;
  $("delete-title").textContent = task.title;
  errorAt($("delete-error"));
  $("delete-dialog").showModal();
}

$("create-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, $("error"), async () => {
    await request("/tasks", "POST", valuesFrom(event.target));
    event.target.reset();
    event.target.elements.title.focus();
    await loadPage();
  });
});
$("edit-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, $("edit-error"), async () => {
    const changes = valuesFrom(event.target);
    if (event.target.elements.deadline.value === localInputValue(editing.deadline)) {
      delete changes.deadline;
    }
    await request("/tasks/" + editing.id, "PATCH", changes);
    $("edit-dialog").close();
    await loadPage();
  });
});
$("delete-form").addEventListener("submit", (event) => {
  event.preventDefault();
  action(event.submitter, $("delete-error"), async () => {
    await request("/tasks/" + deleting, "DELETE");
    $("delete-dialog").close();
    await loadPage();
  });
});
for (const name of ["edit", "delete"]) {
  $(name + "-cancel").addEventListener("click", () => $(name + "-dialog").close());
}
$("tasks-tab").addEventListener("click", () => showPage("tasks"));
$("history-tab").addEventListener("click", () => showPage("history"));
setInterval(() => {
  if (activePage === "history" && !document.hidden) loadPage();
}, 2000);
showPage("tasks");
