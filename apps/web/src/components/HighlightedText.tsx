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
    parts.push(<mark key={`hl-${index}`} className="ta-issue-highlight">{text.slice(start, end)}</mark>);
    cursor = end;
  });
  if (cursor < text.length) parts.push(text.slice(cursor));
  return <>{parts}</>;
}
