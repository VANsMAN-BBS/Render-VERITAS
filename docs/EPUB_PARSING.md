# EPUB Parsing and Security

## Input handling

An EPUB is treated as a read-only ZIP container. The framework never extracts the
archive to a temporary directory and never writes into it.

Direct parsing path:

1. `EpubArchive` validates every ZIP entry.
2. `META-INF/container.xml` is read and the OPF rootfile is located.
3. OPF metadata, manifest and spine are parsed.
4. EPUB 3 Navigation Document is parsed; if unavailable, EPUB 2 NCX is used.
5. Every linear spine XHTML document is parsed with lxml.
6. Block nodes are classified and given absolute XPaths.
7. Chapter boundaries are derived from navigation (or a spine/heading fallback).
8. Stable chapter and paragraph IDs are assigned.
9. Locations and hashes are persisted as JSON.

EbookLib is optional and, when installed, is invoked only after direct parsing as
a metadata/spine cross-check. A disagreement becomes a warning; it does not replace
direct parser output. The minimal portable package does not bundle EbookLib
(AGPLv3+); direct parsing remains authoritative and is unaffected.

## ZIP security

The following are rejected with `EpubSecurityError`:

- absolute member paths (`/...`);
- Windows drive letters (`C:...`);
- `..` traversal after percent-decoding and normalization;
- NUL characters;
- duplicate exact paths or case-insensitive path collisions;
- encrypted entries;
- symbolic-link entries;
- more than `max_entries` archive members;
- a member larger than `max_file_bytes`;
- total uncompressed size above `max_total_bytes`;
- compression ratio above `max_compression_ratio` for members larger than
  `min_ratio_check_bytes`;
- missing `META-INF/container.xml`.

Defaults are in `config/default.json` and can be overridden by a config overlay.
All reads use the validated normalized member name, never a raw path join.

## XML security

`parse_xml_secure` uses lxml with:

- no network access;
- no DTD loading;
- no entity resolution;
- no huge-tree mode;
- no silent recovery by default.

Internal `<!ENTITY` declarations are rejected outright. A DOCTYPE without entity
declarations is stripped with a warning, because external DTD loading is disabled.
Common HTML named entities (`&nbsp;`, `&mdash;`, etc.) are converted to numeric
character references before parsing. Unknown entities cause an explicit parse error.

Malformed XHTML recovery through lxml's HTML parser is off by default. It can be
enabled with `epub.allow_xhtml_fallback`; when enabled, every repaired document is
recorded with a warning. This option does not remove location/hash checks.

## OPF parsing

The parser is namespace-agnostic and supports EPUB 2.x and 3.x package documents.
It extracts:

- package version;
- DC title, creators, language, publisher, identifiers, ISBN, dates, subjects,
  description and rights;
- manifest items with resolved relative paths and media types;
- item properties (including `nav`);
- spine order, linear flag, item properties and `toc` NCX reference;
- navigation document path and NCX path.

Manifest hrefs are resolved relative to the OPF directory. Remote resources are
reported as unsupported and never fetched. Missing local manifest resources become
warnings; missing spine content is an error or unreadable document error.

## Navigation

EPUB 3 nav parsing looks for a `<nav>` with `epub:type="toc"` or role `doc-toc`.
Nested `<ol>/<li>` structure is preserved with levels and order.

EPUB 2 NCX parsing reads nested `navPoint` elements, labels and `content src`.
If the EPUB 3 nav fails and an NCX exists, NCX is used with a warning.

Navigation targets with fragments support multiple chapters in one XHTML document.
A chapter can span multiple XHTML files when the next navigation boundary occurs in
a later document.

## Chapter segmentation

Primary method: navigation boundaries.

- Top-level chapter boundaries are selected with a configurable/hierarchical
  heuristic (`epub.chapter_nav_depth`, default `auto`).
- If a shallow navigation level looks like a part wrapper, the next level is used.
- Content before the first boundary is retained as `Front Matter` if it contains
  text.
- Chapters with no text nodes are recorded as warnings; they are not silently
  inserted as empty tasks.
- If fewer than two usable navigation boundaries exist, a spine fallback is used.
- The fallback splits an XHTML document at multiple `h1` elements and otherwise
  treats each linear spine document as one chapter.
- Non-linear spine items and non-XHTML spine items are recorded in
  `book.parse_report` and skipped from chapter audit scope.

IDs are assigned after segmentation from physical chapter order, so repeated
extraction of the same EPUB with the same config is deterministic.

## XHTML node classification

The parser is block-aware rather than "collect every `<p>`".

| Context | Node type |
|---|---|
| `h1` | `CHAPTER_TITLE` |
| `h2`–`h6` | `SECTION_HEADING` |
| `p` | `BODY_PARAGRAPH` or context override |
| `li` | `LIST_ITEM` |
| `dd` | `DEFINITION_ITEM` |
| `blockquote` text or child blocks | `BLOCKQUOTE` |
| `figcaption` / text in figure | `FIGURE_CAPTION` |
| `img` with alt/title | `IMAGE` |
| table `th` / `td` | `TABLE_HEADER` / `TABLE_CONTENT` |
| `caption` | `TABLE_CAPTION` |
| `pre` | `PREFORMATTED` |
| footnote/endnote container or ID/class | `FOOTNOTE` / `ENDNOTE` |
| header/footer | `HEADER_FOOTER` |
| hidden/aria-hidden text | `DECORATIVE_TEXT` |
| container or unknown text that cannot be classified | `UNCLASSIFIED_CONTENT` |

Direct text in containers is retained separately from nested paragraph blocks, so a
`div` with direct text and a child `<p>` produces two records without duplication.
`<br>` becomes a newline in raw text and a whitespace collapse in normalized text.

Text inside `script`, `style`, `head`, `template` and similar non-body elements is
not treated as readable body text.

## Footnotes

Footnote references are detected from:

- `epub:type="noteref"`;
- role `doc-noteref`;
- class containing `noteref`.

Footnote/endnote bodies are detected from `epub:type` or conservative class/ID
patterns. Same-archive targets are resolved by fragment ID to a paragraph record.
Unresolved links are retained in `footnote_links` with `status: UNRESOLVED` and
warnings. External footnote documents outside the parsed spine are not fetched or
guessed.

## Text fidelity

- `raw_text` is extracted with the same text mode stored in the location record.
- Hash validation re-parses the original EPUB and re-applies that mode.
- `normalized_text` is derived without changing punctuation, digits, case or
  wording.
- XML entities are resolved by the XML parser (or converted from common HTML named
  entities first).
- No text is truncated during extraction or task generation.

## Known parser limits

- CSS `display:none` beyond inline style and `hidden`/`aria-hidden` is not rendered;
  a headless browser is out of scope.
- Fixed-layout EPUB page positioning and CFI generation are not implemented.
- An XHTML file with a single `body` and unusual custom block wrappers is retained as
  `UNCLASSIFIED_CONTENT` where the role cannot be inferred.
- Non-linear spine content and external note documents are recorded but not audited.
- Navigation without usable targets falls back to spine documents; this can merge
  unusual front matter into neighboring content.
