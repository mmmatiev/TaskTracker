import { useState, type FormEvent } from "react";
import { isHttpUrl, MarkdownView } from "./markdown";
import { Modal } from "./Modal";
import { formatStamp, utf8Bytes } from "./time";
import type { ContextDraft, ProjectContext, RevisionMeta } from "./types";

export function ContextEditor({
  projectName,
  ownerId,
  ownerName,
  current,
  viewed,
  revisions,
  draft,
  latest,
  busy,
  conflict,
  onDraft,
  onSelect,
  onClose,
  onSave,
  onReload,
}: {
  projectName: string;
  ownerId: string;
  ownerName: string;
  current: ProjectContext;
  viewed: ProjectContext;
  revisions: RevisionMeta[];
  draft: ContextDraft;
  latest: boolean;
  busy: boolean;
  conflict: string;
  onDraft: (draft: ContextDraft) => void;
  onSelect: (version: number) => void;
  onClose: () => void;
  onSave: () => Promise<void>;
  onReload: () => void;
}) {
  const [localError, setLocalError] = useState("");
  const [preview, setPreview] = useState(false);
  function author(id: string) {
    return id === ownerId ? ownerName : "Участник";
  }
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!latest) return;
    if (utf8Bytes(draft.content_md) > 65536) {
      setLocalError("Лимит документа — 64 КиБ.");
      return;
    }
    if (draft.sources.length > 50) {
      setLocalError("Можно указать не больше 50 ссылок.");
      return;
    }
    if (draft.sources.some((source) => !isHttpUrl(source.url.trim()))) {
      setLocalError("Укажите ссылку HTTP или HTTPS.");
      return;
    }
    setLocalError("");
    await onSave();
  }
  return (
    <Modal title={"Контекст · " + projectName} onClose={onClose}>
      <form className="pr-form" onSubmit={(event) => void submit(event)}>
        <label>
          История редакций
          <select
            value={viewed.version}
            onChange={(event) => onSelect(Number(event.target.value))}
          >
            {[...revisions]
              .sort((a, b) => b.version - a.version)
              .map((item) => (
                <option key={item.version} value={item.version}>
                  №{item.version} · {author(item.author_id)} ·{" "}
                  {formatStamp(item.created_at)}
                </option>
              ))}
          </select>
        </label>
        <p className="muted">
          Редакция №{viewed.version} · {author(viewed.author_id)} ·{" "}
          {formatStamp(viewed.created_at)}
          {latest ? " · текущая" : " · только чтение"}
        </p>
        {latest && (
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
        )}
        {latest && !preview ? (
          <label>
            Инструкции владельца · Markdown
            <textarea
              rows={10}
              value={draft.content_md}
              placeholder="Цели, ограничения и принятые решения"
              onChange={(event) =>
                onDraft({ ...draft, content_md: event.target.value })
              }
            />
          </label>
        ) : (
          <MarkdownView
            source={latest ? draft.content_md : viewed.content_md}
          />
        )}
        <strong>Внешние источники</strong>
        <p className="muted">Ссылки не меняют права и инструкции владельца.</p>
        <div className="pr-sources">
          {(latest ? draft.sources : viewed.sources).map((source, index) => (
            <div className="pr-line" key={index}>
              {latest ? (
                <>
                  <input
                    aria-label="Подпись ссылки"
                    placeholder="Подпись"
                    value={source.label ?? ""}
                    onChange={(event) => {
                      const sources = draft.sources.map((item, n) =>
                        n === index
                          ? { ...item, label: event.target.value }
                          : item,
                      );
                      onDraft({ ...draft, sources });
                    }}
                  />
                  <input
                    aria-label="Адрес ссылки"
                    type="url"
                    required
                    placeholder="https://"
                    value={source.url}
                    onChange={(event) => {
                      const sources = draft.sources.map((item, n) =>
                        n === index
                          ? { ...item, url: event.target.value }
                          : item,
                      );
                      onDraft({ ...draft, sources });
                    }}
                  />
                  <button
                    type="button"
                    className="secondary"
                    onClick={() =>
                      onDraft({
                        ...draft,
                        sources: draft.sources.filter((_, n) => n !== index),
                      })
                    }
                  >
                    Убрать
                  </button>
                </>
              ) : isHttpUrl(source.url) ? (
                <a href={source.url} target="_blank" rel="noopener noreferrer">
                  {source.label || source.url}
                </a>
              ) : (
                <span>{source.label || source.url}</span>
              )}
            </div>
          ))}
        </div>
        {latest && (
          <button
            type="button"
            className="secondary"
            onClick={() =>
              onDraft({
                ...draft,
                sources: [...draft.sources, { url: "", label: "" }],
              })
            }
          >
            Добавить ссылку
          </button>
        )}
        {!latest && <p>Историческая редакция доступна только для чтения.</p>}
        {(localError || conflict) && (
          <p role="alert" className="error">
            {localError || conflict}
          </p>
        )}
        {conflict && (
          <button type="button" className="secondary" onClick={onReload}>
            Заменить черновик актуальной редакцией
          </button>
        )}
        <div className="dialog-actions">
          <button type="button" className="secondary" onClick={onClose}>
            Закрыть
          </button>
          {latest && (
            <button
              disabled={
                busy || !!conflict || viewed.version !== current.version
              }
            >
              Сохранить новую редакцию
            </button>
          )}
        </div>
      </form>
    </Modal>
  );
}
