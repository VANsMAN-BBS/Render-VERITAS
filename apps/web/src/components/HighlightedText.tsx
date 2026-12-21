import type { ReactNode } from "react";

function mergeRanges(ranges: Array<[number, number]>): Array<[number, number]> {
  const sorted = [...ranges].sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const merged: Array<[number, number]> = [];
  for (const range of sorted) {
    const last = merged[merged.length - 1];
    if (last && range[0] <= last[1]) {
      last[1] = Math.max(last[1], range[1]);
    } else {
      merged.push([range[0], range[1]]);
    }
  }
  return merged;
}

export function HighlightedText({ text, quotes }: { text: string; quotes: string[] }) {
  const ranges: Array<[number, number]> = [];
  for (const quote of quotes) {
    if (!quote) continue;
    let cursor = 0;
    while (cursor < text.length) {
      const index = text.indexOf(quote, cursor);
      if (index < 0) break;
      ranges.push([index, index + quote.length]);
      cursor = index + Math.max(1, quote.length);
    }
  }
  const merged = mergeRanges(ranges);
  if (!merged.length) return <>{text}</>;
  const parts: Array<string | ReactNode> = [];
  let cursor = 0;
  merged.forEach(([start, end], index) => {
    if (start > cursor) parts.push(text.slice(cursor, start));
    parts.push(
      <mark key={`hl-${index}`} className="ta-issue-highlight">
        {text.slice(start, end)}
      </mark>,
    );
    cursor = end;
  });
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}

export type IssueHighlightMark = {
  issueId: string;
  quotes: string[];
};

type IssueTextSegment = {
  text: string;
  issueIds: string[];
};

/**
 * Split paragraph text into plain and issue-highlighted segments. Each
 * highlighted segment keeps the issue IDs whose evidence quotes cover it in
 * the same deterministic order as the issue list, so a click target maps to
 * the real issue instead of treating the whole paragraph as clickable.
 */
export function segmentIssueHighlights(
  text: string,
  marks: IssueHighlightMark[],
): IssueTextSegment[] {
  const ranges: Array<{ start: number; end: number; issueId: string; order: number }> = [];
  marks.forEach((mark, order) => {
    if (!mark.issueId) return;
    const seenQuotes = new Set<string>();
    for (const quote of mark.quotes) {
      if (!quote || seenQuotes.has(quote)) continue;
      seenQuotes.add(quote);
      let cursor = 0;
      while (cursor < text.length) {
        const index = text.indexOf(quote, cursor);
        if (index < 0) break;
        ranges.push({
          start: index,
          end: Math.min(text.length, index + quote.length),
          issueId: mark.issueId,
          order,
        });
        cursor = index + Math.max(1, quote.length);
      }
    }
  });
  if (!ranges.length) return [{ text, issueIds: [] }];

  const boundaries = new Set<number>([0, text.length]);
  for (const range of ranges) {
    boundaries.add(range.start);
    boundaries.add(range.end);
  }
  const sorted = [...boundaries].sort((a, b) => a - b);
  const segments: IssueTextSegment[] = [];
  for (let index = 0; index < sorted.length - 1; index += 1) {
    const start = sorted[index];
    const end = sorted[index + 1];
    if (end <= start) continue;
    const issueIds: string[] = [];
    const covering = ranges
      .filter((range) => range.start <= start && range.end >= end)
      .sort((a, b) => a.order - b.order);
    for (const range of covering) {
      if (!issueIds.includes(range.issueId)) issueIds.push(range.issueId);
    }
    segments.push({ text: text.slice(start, end), issueIds });
  }
  return segments;
}

export function IssueHighlightedText({
  text,
  marks,
  onIssueActivate,
}: {
  text: string;
  marks: IssueHighlightMark[];
  onIssueActivate: (issueId: string) => void;
}) {
  const segments = segmentIssueHighlights(text, marks);
  if (!segments.some((segment) => segment.issueIds.length > 0)) return <>{text}</>;
  return (
    <>
      {segments.map((segment, index) => {
        if (!segment.issueIds.length) return segment.text;
        const primaryIssueId = segment.issueIds[0];
        const issueLabel = segment.issueIds.join(", ");
        return (
          <mark
            key={`issue-hl-${index}`}
            className="ta-issue-highlight ta-issue-highlight-action"
            data-issue-id={primaryIssueId}
            data-issue-ids={segment.issueIds.join(",")}
            role="button"
            tabIndex={0}
            title={issueLabel}
            aria-label={issueLabel}
            onClick={(event) => {
              if ((window.getSelection()?.toString() || "").trim()) return;
              event.stopPropagation();
              onIssueActivate(primaryIssueId);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                event.stopPropagation();
                onIssueActivate(primaryIssueId);
              }
            }}
          >
            {segment.text}
          </mark>
        );
      })}
    </>
  );
}
