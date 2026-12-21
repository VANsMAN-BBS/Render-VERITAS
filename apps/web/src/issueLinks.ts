import type { Issue } from "./api/types";

export function issueParagraphIds(issue: Issue): { source: string[]; target: string[] } {
  const source = new Set<string>();
  const target = new Set<string>();
  for (const item of issue.source_evidence || []) {
    if (item.paragraph_id) source.add(item.paragraph_id);
  }
  for (const item of issue.target_evidence || []) {
    if (item.paragraph_id) target.add(item.paragraph_id);
  }
  const context = issue.context_evidence;
  for (const paragraph of context?.source?.paragraphs || []) {
    if (paragraph.paragraph_id && paragraph.role === "anchor") source.add(paragraph.paragraph_id);
  }
  for (const paragraph of context?.target?.paragraphs || []) {
    if (paragraph.paragraph_id && paragraph.role === "anchor") target.add(paragraph.paragraph_id);
  }
  for (const paragraphId of context?.source?.anchor_paragraph_ids || []) source.add(paragraphId);
  for (const paragraphId of context?.target?.anchor_paragraph_ids || []) target.add(paragraphId);
  return { source: [...source], target: [...target] };
}

/** Choose the deterministic source paragraph for a one-time issue jump. */
export function issueSourceParagraphId(issue: Issue): string | null {
  for (const item of issue.source_evidence || []) {
    if (item.paragraph_id) return item.paragraph_id;
  }
  const context = issue.context_evidence?.source;
  for (const paragraphId of context?.anchor_paragraph_ids || []) {
    if (paragraphId) return paragraphId;
  }
  for (const paragraph of context?.paragraphs || []) {
    if (paragraph.role === "anchor" && paragraph.paragraph_id) return paragraph.paragraph_id;
  }
  return null;
}

export function alignmentLink(projectId: string, runId: string, issue: Issue): string {
  const targetSource = issueSourceParagraphId(issue);
  const params = new URLSearchParams();
  params.set("chapter", issue.chapter_id);
  if (runId) params.set("run", runId);
  if (targetSource) {
    // One-time locate instruction: the reader consumes and removes these params.
    params.set("locate", "source");
    params.set("paragraph", targetSource);
    params.set("nonce", `${issue.issue_id}:${targetSource}`);
  }
  return `/projects/${projectId}/alignment?${params.toString()}`;
}

export function resultsIssueLink(projectId: string, runId: string, issueId: string): string {
  const params = new URLSearchParams();
  params.set("issue", issueId);
  return `/results/${projectId}/${runId}?${params.toString()}`;
}

export function parseParagraphIds(value: string | null): string[] {
  return (value || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}
