import { Fragment, memo, type ReactNode } from "react";

interface SafeMarkdownProps {
  content: string;
}

type ColumnAlign = "left" | "center" | "right";

type Block =
  | { type: "heading"; level: 1 | 2 | 3 | 4; text: string }
  | { type: "hr" }
  | { type: "code"; language: string; code: string }
  | { type: "table"; headers: string[]; alignments: ColumnAlign[]; rows: string[][] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; start: number; items: string[] }
  | { type: "paragraph"; lines: string[] };

const FENCE_RE = /^\s*```(\S*)\s*$/;
const HEADING_PREFIX_RE = /^\s*(#{1,4})\s+(.+)$/;
const HR_RE = /^\s*(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/;
const UL_ITEM_RE = /^\s*[-*]\s+(.*)$/;
const OL_ITEM_RE = /^\s*(\d+)\.\s+(.*)$/;
const ALIGN_CELL_RE = /^:?-+:?$/;

function stripHeadingClosingHashes(raw: string): string {
  let end = raw.length;
  while (end > 0 && /\s/.test(raw[end - 1])) {
    end -= 1;
  }

  // Strip optional CommonMark ATX closing sequence: whitespace followed by one or more '#'
  let hashStart = end;
  while (hashStart > 0 && raw[hashStart - 1] === "#") {
    hashStart -= 1;
  }
  if (hashStart < end && (hashStart === 0 || /\s/.test(raw[hashStart - 1]))) {
    end = hashStart;
    while (end > 0 && /\s/.test(raw[end - 1])) {
      end -= 1;
    }
  }

  return raw.slice(0, end);
}

function parseHeadingLine(line: string): { level: 1 | 2 | 3 | 4; text: string } | null {
  const match = line.match(HEADING_PREFIX_RE);
  if (!match) return null;
  const text = stripHeadingClosingHashes(match[2]);
  if (!text) return null;
  return {
    level: match[1].length as 1 | 2 | 3 | 4,
    text,
  };
}

function splitTableRow(line: string): string[] {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) {
    trimmed = trimmed.slice(1);
  }
  if (trimmed.endsWith("|") && !trimmed.endsWith("\\|")) {
    trimmed = trimmed.slice(0, -1);
  }

  const cells: string[] = [];
  let current = "";
  for (let i = 0; i < trimmed.length; i += 1) {
    const ch = trimmed[i];
    if (ch === "\\" && i + 1 < trimmed.length && trimmed[i + 1] === "|") {
      current += "|";
      i += 1;
      continue;
    }
    if (ch === "|") {
      cells.push(current.trim());
      current = "";
    } else {
      current += ch;
    }
  }
  cells.push(current.trim());
  return cells;
}

function parseTableAlignments(headerLine: string, delimiterLine: string): {
  headers: string[];
  alignments: ColumnAlign[];
} | null {
  if (!headerLine.includes("|") || !delimiterLine.includes("|")) {
    return null;
  }
  const headers = splitTableRow(headerLine);
  const rawAligns = splitTableRow(delimiterLine);
  if (headers.length === 0 || headers.length !== rawAligns.length) {
    return null;
  }
  const alignments: ColumnAlign[] = [];
  for (const cell of rawAligns) {
    if (!ALIGN_CELL_RE.test(cell)) {
      return null;
    }
    const startsColon = cell.startsWith(":");
    const endsColon = cell.endsWith(":");
    if (startsColon && endsColon) {
      alignments.push("center");
    } else if (endsColon) {
      alignments.push("right");
    } else {
      alignments.push("left");
    }
  }
  return { headers, alignments };
}

function isBlockStarter(lines: string[], index: number): boolean {
  const line = lines[index];
  if (!line.trim()) return true;
  if (FENCE_RE.test(line)) return true;
  if (parseHeadingLine(line) !== null) return true;
  if (HR_RE.test(line)) return true;
  if (UL_ITEM_RE.test(line)) return true;
  if (OL_ITEM_RE.test(line)) return true;
  if (index + 1 < lines.length && parseTableAlignments(line, lines[index + 1]) !== null) {
    return true;
  }
  return false;
}

function parseBlocks(rawContent: string): Block[] {
  const lines = rawContent.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Fenced code block
    const fenceMatch = line.match(FENCE_RE);
    if (fenceMatch) {
      const language = fenceMatch[1] || "";
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !FENCE_RE.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length && FENCE_RE.test(lines[i])) {
        i += 1;
      }
      blocks.push({ type: "code", language, code: codeLines.join("\n") });
      continue;
    }

    // Horizontal rule (check before unordered list so --- / *** never collide)
    if (HR_RE.test(line)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    // Headings (# .. ####)
    const heading = parseHeadingLine(line);
    if (heading) {
      blocks.push({ type: "heading", level: heading.level, text: heading.text });
      i += 1;
      continue;
    }

    // GFM table
    if (i + 1 < lines.length) {
      const tableHeader = parseTableAlignments(line, lines[i + 1]);
      if (tableHeader) {
        const rows: string[][] = [];
        i += 2;
        while (i < lines.length) {
          const rowLine = lines[i];
          if (
            !rowLine.trim() ||
            !rowLine.includes("|") ||
            FENCE_RE.test(rowLine) ||
            parseHeadingLine(rowLine) !== null ||
            HR_RE.test(rowLine)
          ) {
            break;
          }
          const cells = splitTableRow(rowLine);
          const normalized = tableHeader.headers.map((_, colIdx) => cells[colIdx] ?? "");
          rows.push(normalized);
          i += 1;
        }
        blocks.push({
          type: "table",
          headers: tableHeader.headers,
          alignments: tableHeader.alignments,
          rows,
        });
        continue;
      }
    }

    // Unordered list
    const ulMatch = line.match(UL_ITEM_RE);
    if (ulMatch) {
      const items: string[] = [];
      while (i < lines.length) {
        const itemMatch = lines[i].match(UL_ITEM_RE);
        if (itemMatch && !HR_RE.test(lines[i])) {
          items.push(itemMatch[1]);
          i += 1;
        } else if (
          items.length > 0 &&
          /^\s{2,}\S/.test(lines[i]) &&
          !isBlockStarter(lines, i)
        ) {
          items[items.length - 1] += "\n" + lines[i].trim();
          i += 1;
        } else {
          break;
        }
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    // Ordered list
    const olMatch = line.match(OL_ITEM_RE);
    if (olMatch) {
      const start = Number.parseInt(olMatch[1], 10) || 1;
      const items: string[] = [];
      while (i < lines.length) {
        const itemMatch = lines[i].match(OL_ITEM_RE);
        if (itemMatch) {
          items.push(itemMatch[2]);
          i += 1;
        } else if (
          items.length > 0 &&
          /^\s{2,}\S/.test(lines[i]) &&
          !isBlockStarter(lines, i)
        ) {
          items[items.length - 1] += "\n" + lines[i].trim();
          i += 1;
        } else {
          break;
        }
      }
      blocks.push({ type: "ol", start, items });
      continue;
    }

    // Paragraph (preserve soft line breaks)
    const paraLines: string[] = [line];
    i += 1;
    while (i < lines.length && !isBlockStarter(lines, i)) {
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push({ type: "paragraph", lines: paraLines });
  }

  return blocks;
}

function findClosingDoubleAsterisk(text: string, fromIndex: number): number {
  let idx = fromIndex;
  while (idx < text.length - 1) {
    const pos = text.indexOf("**", idx);
    if (pos === -1) return -1;
    if (pos > fromIndex && !/\s/.test(text[pos - 1])) {
      return pos;
    }
    idx = pos + 2;
  }
  return -1;
}

function findClosingSingleAsterisk(text: string, fromIndex: number): number {
  let idx = fromIndex;
  while (idx < text.length) {
    const pos = text.indexOf("*", idx);
    if (pos === -1) return -1;
    // Skip double-asterisk pairs when scanning for a single-asterisk italic closer
    if (text[pos + 1] === "*") {
      idx = pos + 2;
      continue;
    }
    if (pos > fromIndex && !/\s/.test(text[pos - 1])) {
      return pos;
    }
    idx = pos + 1;
  }
  return -1;
}

function renderInline(text: string, keyPrefix: string, depth = 0): ReactNode[] {
  if (!text || depth > 4) {
    return [text];
  }

  const nodes: ReactNode[] = [];
  let plainBuffer = "";
  let i = 0;
  let tokenIdx = 0;
  let noClosingBold = false;
  let noClosingItalic = false;

  const flushPlain = () => {
    if (plainBuffer) {
      nodes.push(plainBuffer);
      plainBuffer = "";
    }
  };

  while (i < text.length) {
    const ch = text[i];

    // Inline code: `...`
    if (ch === "`") {
      const closeIdx = text.indexOf("`", i + 1);
      if (closeIdx > i + 1) {
        flushPlain();
        const codeText = text.slice(i + 1, closeIdx);
        nodes.push(
          <code
            key={`${keyPrefix}-code-${tokenIdx++}`}
            className="rounded bg-slate-200/80 px-1.5 py-0.5 font-mono text-[0.85em] text-slate-900 dark:bg-slate-800 dark:text-emerald-300"
          >
            {codeText}
          </code>
        );
        i = closeIdx + 1;
        continue;
      }
    }

    // Bold: **...**
    if (
      !noClosingBold &&
      ch === "*" &&
      text[i + 1] === "*" &&
      i + 2 < text.length &&
      !/\s/.test(text[i + 2])
    ) {
      const closeIdx = findClosingDoubleAsterisk(text, i + 2);
      if (closeIdx !== -1) {
        flushPlain();
        const inner = text.slice(i + 2, closeIdx);
        const childKey = `${keyPrefix}-b-${tokenIdx++}`;
        nodes.push(
          <strong key={childKey} className="font-semibold text-slate-900 dark:text-white">
            {renderInline(inner, childKey, depth + 1)}
          </strong>
        );
        i = closeIdx + 2;
        continue;
      }
      noClosingBold = true;
    }

    // Italic: *...*
    if (
      !noClosingItalic &&
      ch === "*" &&
      text[i + 1] !== "*" &&
      i + 1 < text.length &&
      !/\s/.test(text[i + 1])
    ) {
      const closeIdx = findClosingSingleAsterisk(text, i + 1);
      if (closeIdx !== -1) {
        flushPlain();
        const inner = text.slice(i + 1, closeIdx);
        const childKey = `${keyPrefix}-i-${tokenIdx++}`;
        nodes.push(
          <em key={childKey} className="italic">
            {renderInline(inner, childKey, depth + 1)}
          </em>
        );
        i = closeIdx + 1;
        continue;
      }
      noClosingItalic = true;
    }

    plainBuffer += ch;
    i += 1;
  }

  flushPlain();
  return nodes;
}

function renderMultilineInline(text: string, keyPrefix: string): ReactNode {
  const lines = text.split("\n");
  if (lines.length === 1) {
    return renderInline(lines[0], keyPrefix);
  }
  return lines.map((line, idx) => (
    <Fragment key={`${keyPrefix}-ln-${idx}`}>
      {idx > 0 && <br />}
      {renderInline(line, `${keyPrefix}-ln-${idx}`)}
    </Fragment>
  ));
}

function alignClass(alignment: ColumnAlign): string {
  if (alignment === "right") return "text-right";
  if (alignment === "center") return "text-center";
  return "text-left";
}

export const SafeMarkdown = memo(function SafeMarkdown({ content }: SafeMarkdownProps) {
  const blocks = parseBlocks(content);

  if (blocks.length === 0) {
    return <p className="whitespace-pre-wrap break-words leading-relaxed">{content}</p>;
  }

  return (
    <div className="space-y-2.5 break-words">
      {blocks.map((block, idx) => {
        const key = `blk-${idx}`;

        switch (block.type) {
          case "heading": {
            const inner = renderInline(block.text, key);
            if (block.level === 1) {
              return (
                <h1
                  key={key}
                  className="pt-0.5 text-base font-bold leading-snug text-slate-900 dark:text-white"
                >
                  {inner}
                </h1>
              );
            }
            if (block.level === 2) {
              return (
                <h2
                  key={key}
                  className="pt-0.5 text-[15px] font-semibold leading-snug text-slate-900 dark:text-white"
                >
                  {inner}
                </h2>
              );
            }
            if (block.level === 3) {
              return (
                <h3
                  key={key}
                  className="text-sm font-semibold leading-snug text-slate-900 dark:text-white"
                >
                  {inner}
                </h3>
              );
            }
            return (
              <h4
                key={key}
                className="text-xs font-semibold uppercase tracking-wide text-slate-700 dark:text-slate-300"
              >
                {inner}
              </h4>
            );
          }

          case "hr":
            return <hr key={key} className="my-2 border-slate-200 dark:border-slate-700/80" />;

          case "code":
            return (
              <pre
                key={key}
                className="overflow-x-auto rounded-xl border border-slate-200 bg-slate-900 px-3.5 py-2.5 text-xs leading-relaxed text-slate-100 dark:border-slate-700/80 dark:bg-slate-950"
              >
                <code className="font-mono whitespace-pre">{block.code}</code>
              </pre>
            );

          case "table":
            return (
              <div
                key={key}
                className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-700/80"
              >
                <table className="min-w-full border-collapse text-xs">
                  <thead className="bg-slate-100/90 text-slate-700 dark:bg-slate-800/80 dark:text-slate-200">
                    <tr>
                      {block.headers.map((header, colIdx) => (
                        <th
                          key={`${key}-th-${colIdx}`}
                          className={`whitespace-nowrap border-b border-slate-200 px-3 py-2 font-semibold dark:border-slate-700 ${alignClass(block.alignments[colIdx])}`}
                        >
                          {renderInline(header, `${key}-th-${colIdx}`)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200 bg-white dark:divide-slate-800 dark:bg-slate-950/50">
                    {block.rows.map((row, rowIdx) => (
                      <tr
                        key={`${key}-tr-${rowIdx}`}
                        className="transition-colors hover:bg-slate-50 dark:hover:bg-slate-800/40"
                      >
                        {block.headers.map((_, colIdx) => (
                          <td
                            key={`${key}-td-${rowIdx}-${colIdx}`}
                            className={`px-3 py-2 align-top text-slate-700 dark:text-slate-200 ${alignClass(block.alignments[colIdx])}`}
                          >
                            {renderInline(row[colIdx] ?? "", `${key}-td-${rowIdx}-${colIdx}`)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );

          case "ul":
            return (
              <ul
                key={key}
                className="list-disc space-y-1 pl-5 marker:text-emerald-600 dark:marker:text-emerald-400"
              >
                {block.items.map((item, itemIdx) => (
                  <li key={`${key}-li-${itemIdx}`} className="leading-relaxed">
                    {renderMultilineInline(item, `${key}-li-${itemIdx}`)}
                  </li>
                ))}
              </ul>
            );

          case "ol":
            return (
              <ol
                key={key}
                start={block.start !== 1 ? block.start : undefined}
                className="list-decimal space-y-1 pl-5 marker:font-medium marker:text-emerald-600 dark:marker:text-emerald-400"
              >
                {block.items.map((item, itemIdx) => (
                  <li key={`${key}-oli-${itemIdx}`} className="leading-relaxed">
                    {renderMultilineInline(item, `${key}-oli-${itemIdx}`)}
                  </li>
                ))}
              </ol>
            );

          case "paragraph":
            return (
              <p key={key} className="leading-relaxed">
                {block.lines.map((line, lineIdx) => (
                  <Fragment key={`${key}-p-${lineIdx}`}>
                    {lineIdx > 0 && <br />}
                    {renderInline(line, `${key}-p-${lineIdx}`)}
                  </Fragment>
                ))}
              </p>
            );
        }
      })}
    </div>
  );
});
