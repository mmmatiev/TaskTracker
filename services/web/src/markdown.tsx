import type { ReactNode } from "react";

function safeHref(url: string) {
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "http:" || parsed.protocol === "https:")
      return parsed.href;
  } catch {
    return null;
  }
  return null;
}

function inline(text: string, key: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern =
    /(`[^`]+`)|(\*\*[^*]+\*\*)|(\*[^*]+\*)|(\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let index = 0;
  while ((match = pattern.exec(text))) {
    if (match.index > last) nodes.push(text.slice(last, match.index));
    const token = match[0];
    const id = key + "-" + index;
    index += 1;
    if (token.startsWith("`"))
      nodes.push(<code key={id}>{token.slice(1, -1)}</code>);
    else if (token.startsWith("**"))
      nodes.push(<strong key={id}>{token.slice(2, -2)}</strong>);
    else if (token.startsWith("*"))
      nodes.push(<em key={id}>{token.slice(1, -1)}</em>);
    else {
      const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
      const href = link ? safeHref(link[2]) : null;
      if (href && link)
        nodes.push(
          <a key={id} href={href} target="_blank" rel="noopener noreferrer">
            {link[1]}
          </a>,
        );
      else nodes.push(token);
    }
    last = match.index + token.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

export function MarkdownView({ source }: { source: string }) {
  if (!source.trim()) return <p className="muted">Текст пока пуст.</p>;
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].startsWith("```")) {
        body.push(lines[i]);
        i += 1;
      }
      blocks.push(
        <pre key={"c" + i}>
          <code>{body.join("\n")}</code>
        </pre>,
      );
      i += 1;
      continue;
    }
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      const Tag = ("h" + heading[1].length) as "h1" | "h2" | "h3";
      blocks.push(<Tag key={"h" + i}>{inline(heading[2], "h" + i)}</Tag>);
      i += 1;
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ul key={"u" + i}>
          {items.map((item, n) => (
            <li key={n}>{inline(item, "u" + i + "-" + n)}</li>
          ))}
        </ul>,
      );
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push(
        <ol key={"o" + i}>
          {items.map((item, n) => (
            <li key={n}>{inline(item, "o" + i + "-" + n)}</li>
          ))}
        </ol>,
      );
      continue;
    }
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const para: string[] = [line];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].startsWith("```") &&
      !/^(#{1,3})\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i])
    ) {
      para.push(lines[i]);
      i += 1;
    }
    blocks.push(<p key={"p" + i}>{inline(para.join(" "), "p" + i)}</p>);
  }
  return <div className="md">{blocks}</div>;
}

export function isHttpUrl(url: string) {
  return Boolean(safeHref(url));
}
