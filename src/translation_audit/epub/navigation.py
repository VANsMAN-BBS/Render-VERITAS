"""EPUB 3 Navigation Document and EPUB 2 NCX parsing."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Iterator
from urllib.parse import urlparse

from ..models.book import NavigationEntry
from ..utils.paths import PathSafetyError, resolve_relative
from .container import EpubArchive, EpubParseError, EpubSecurityError, local_name, parse_xml_secure
from .opf_parser import OpfPackage


@dataclass
class NavigationData:
    entries: list[NavigationEntry] = field(default_factory=list)
    source: str = "NONE"
    nav_path: str | None = None
    ncx_path: str | None = None
    warnings: list[str] = field(default_factory=list)

    def flatten(self) -> list[NavigationEntry]:
        result: list[NavigationEntry] = []
        for entry in self.entries:
            result.extend(entry.flatten())
        return sorted(result, key=lambda item: item.order)


def _epub_type(element: Any) -> set[str]:
    raw = (
        element.get("{http://www.idpf.org/2007/ops}type")
        or element.get("data-epub-type")
        or element.get("epub:type")
        or ""
    )
    return {part.strip().lower() for part in re.split(r"[\s,]+", raw) if part}


def _text(element: Any) -> str:
    return " ".join("".join(element.itertext()).split())


def _direct_children(element: Any, name: str) -> list[Any]:
    return [
        child
        for child in element
        if isinstance(child.tag, str) and local_name(child.tag) == name
    ]


def _descendants(element: Any, name: str) -> list[Any]:
    return [
        child
        for child in element.iter()
        if isinstance(child.tag, str) and local_name(child.tag) == name
    ]


def _resolve_nav_href(
    base_path: str,
    href: str,
    archive: EpubArchive,
    warnings: list[str],
) -> tuple[str, str | None] | None:
    if not href:
        return None
    parsed = urlparse(href)
    if parsed.scheme in {"http", "https", "mailto", "tel"}:
        warnings.append(f"external navigation target ignored: {href}")
        return None
    try:
        path, fragment = resolve_relative(posixpath.dirname(base_path), href)
    except PathSafetyError as exc:
        raise EpubSecurityError(f"unsafe navigation href {href!r}: {exc}") from exc
    if not archive.exists(path):
        warnings.append(f"navigation target missing from archive: {path}")
        return None
    return path, fragment


def parse_navigation(archive: EpubArchive, package: OpfPackage) -> NavigationData:
    """Parse a nav document when present, otherwise fall back to NCX."""

    if package.nav_path:
        try:
            return _parse_nav_document(archive, package.nav_path)
        except (EpubParseError, EpubSecurityError) as exc:
            ncx = (
                _parse_ncx(archive, package.ncx_path)
                if package.ncx_path
                else NavigationData(ncx_path=None)
            )
            ncx.warnings.append(f"nav document failed; NCX fallback used: {exc}")
            ncx.nav_path = package.nav_path
            return ncx
    if package.ncx_path:
        return _parse_ncx(archive, package.ncx_path)
    return NavigationData(warnings=["no EPUB 3 nav document or EPUB 2 NCX found"])


def _parse_nav_document(archive: EpubArchive, nav_path: str) -> NavigationData:
    data = archive.read_bytes(nav_path)
    root, warnings = parse_xml_secure(data, nav_path)
    toc_nav = None
    for nav in _descendants(root, "nav"):
        types = _epub_type(nav)
        role = (nav.get("role") or "").lower()
        if "toc" in types or "doc-toc" in role:
            toc_nav = nav
            break
    if toc_nav is None:
        raise EpubParseError(f"no toc nav element in {nav_path}")

    ordered_lists = _direct_children(toc_nav, "ol")
    if not ordered_lists:
        raise EpubParseError(f"toc nav has no direct ol element in {nav_path}")
    counter = [0]

    def parse_list(ol: Any, level: int) -> list[NavigationEntry]:
        entries: list[NavigationEntry] = []
        for li in _direct_children(ol, "li"):
            link = next(
                (
                    child
                    for child in li
                    if isinstance(child.tag, str) and local_name(child.tag) in {"a", "span"}
                ),
                None,
            )
            label = _text(link) if link is not None else ""
            href = link.get("href", "") if link is not None and local_name(link.tag) == "a" else ""
            path: str | None = None
            fragment: str | None = None
            if href:
                resolved = _resolve_nav_href(nav_path, href, archive, warnings)
                if resolved:
                    path, fragment = resolved
            child_lists = _direct_children(li, "ol")
            children: list[NavigationEntry] = []
            for child_list in child_lists:
                children.extend(parse_list(child_list, level + 1))
            if path is None and not children:
                if label:
                    warnings.append(f"navigation label has no usable target: {label!r}")
                continue
            counter[0] += 1
            entries.append(
                NavigationEntry(
                    label=label,
                    href=href,
                    path=path or "",
                    fragment=fragment,
                    level=level,
                    order=counter[0],
                    children=children,
                )
            )
        return entries

    entries: list[NavigationEntry] = []
    for ordered_list in ordered_lists:
        entries.extend(parse_list(ordered_list, 0))
    if not entries:
        raise EpubParseError(f"toc nav contains no usable entries in {nav_path}")
    return NavigationData(
        entries=entries,
        source="EPUB3_NAV",
        nav_path=nav_path,
        ncx_path=None,
        warnings=warnings,
    )


def _nav_points(parent: Any) -> Iterator[Any]:
    for child in parent:
        if isinstance(child.tag, str) and local_name(child.tag) == "navPoint":
            yield child


def _parse_ncx(archive: EpubArchive, ncx_path: str | None) -> NavigationData:
    if not ncx_path:
        return NavigationData(source="NONE", warnings=["NCX path unavailable"])
    data = archive.read_bytes(ncx_path)
    root, warnings = parse_xml_secure(data, ncx_path)
    nav_maps = _descendants(root, "navMap")
    if not nav_maps:
        raise EpubParseError(f"NCX navMap missing in {ncx_path}")
    counter = [0]

    def parse_point(point: Any, level: int) -> NavigationEntry | None:
        labels = _descendants(point, "navLabel")
        label = ""
        for label_element in labels:
            text_nodes = _descendants(label_element, "text")
            if text_nodes:
                label = _text(text_nodes[0])
                break
        contents = _descendants(point, "content")
        src = contents[0].get("src", "") if contents else ""
        path: str | None = None
        fragment: str | None = None
        if src:
            resolved = _resolve_nav_href(ncx_path, src, archive, warnings)
            if resolved:
                path, fragment = resolved
        children = [
            child
            for child in (parse_point(point_child, level + 1) for point_child in _nav_points(point))
            if child is not None
        ]
        if path is None and not children:
            return None
        counter[0] += 1
        return NavigationEntry(
            label=label,
            href=src,
            path=path or "",
            fragment=fragment,
            level=level,
            order=counter[0],
            children=children,
        )

    points = [
        item
        for item in (parse_point(point, 0) for point in _nav_points(nav_maps[0]))
        if item is not None
    ]
    if not points:
        raise EpubParseError(f"NCX contains no usable navPoint entries in {ncx_path}")
    return NavigationData(
        entries=points,
        source="EPUB2_NCX",
        nav_path=None,
        ncx_path=ncx_path,
        warnings=warnings,
    )
