import type { ContextDraft, ProjectDraft } from "./types";

function readJson<T>(key: string): T | null {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function projectDraftKey(id: string) {
  return "axis.draft.project." + id;
}

export function contextDraftKey(id: string) {
  return "axis.draft.context." + id;
}

export function loadProjectDraft(id: string) {
  return readJson<ProjectDraft>(projectDraftKey(id));
}

export function saveProjectDraft(id: string, draft: ProjectDraft) {
  sessionStorage.setItem(projectDraftKey(id), JSON.stringify(draft));
}

export function clearProjectDraft(id: string) {
  sessionStorage.removeItem(projectDraftKey(id));
}

export function loadContextDraft(id: string) {
  return readJson<ContextDraft>(contextDraftKey(id));
}

export function saveContextDraft(id: string, draft: ContextDraft) {
  sessionStorage.setItem(contextDraftKey(id), JSON.stringify(draft));
}

export function clearContextDraft(id: string) {
  sessionStorage.removeItem(contextDraftKey(id));
}
