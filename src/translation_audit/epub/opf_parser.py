"""Namespace-agnostic EPUB 2/3 OPF, manifest and spine parser."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlparse

from ..models.book import BookMetadata, SpineItem
from ..utils.paths import PathSafetyError, normalize_zip_path, resolve_relative
from .container import EpubArchive, EpubParseError, EpubSecurityError, local_name, parse_xml_secure

_ISBN_RE = re.compile(r"(?:urn:isbn:)?([0-9Xx][0-9Xx\- ]{8,20}[0-9Xx])", re.IGNORECASE)


@dataclass
class ManifestItem:
    id: str
    href: str
    media_type: str
    properties: list[str] = field(default_factory=list)
    remote: bool = False


@dataclass
class OpfPackage:
    opf_path: str
    epub_version: str
    metadata: BookMetadata
    manifest: dict[str, ManifestItem]
    spine: list[SpineItem]
    nav_path: str | None
    ncx_path: str | None
    unique_identifier: str | None
    warnings: list[str] = field(default_factory=list)
    opf_dir: str = ""


def _text(element: Any) -> str:
    return " ".join("".join(element.itertext()).split())


def _direct_children(element: Any, name: str) -> list[Any]:
    return [child for child in element if isinstance(child.tag, str) and local_name(child.tag) == name]


def _descendants(element: Any, name: str) -> list[Any]:
    return [
        child
        for child in element.iter()
        if isinstance(child.tag, str) and local_name(child.tag) == name
    ]


def _isbn_from_identifiers(values: list[str]) -> str | None:
    for value in values:
        match = _ISBN_RE.search(value.strip())
        if match:
            return re.sub(r"[^0-9Xx]", "", match.group(1)).upper()
    return None


def parse_opf(archive: EpubArchive, opf_path: str) -> OpfPackage:
    """Parse an OPF package document and resolve local manifest paths."""

    data = archive.read_bytes(opf_path)
    root, xml_warnings = parse_xml_secure(data, opf_path)
    if local_name(root.tag) != "package":
        raise EpubParseError(f"OPF root element is not package: {opf_path}")

    version = (root.get("version") or "").strip()
    if not version:
        version = "2.0"
        xml_warnings.append("OPF version attribute missing; assuming EPUB 2.0")
    if not version.startswith(("2.", "3.")):
        raise EpubParseError(f"unsupported EPUB version {version!r} in {opf_path}")

    opf_dir = posixpath.dirname(opf_path)
    unique_identifier = root.get("unique-identifier")
    metadata_element = next(iter(_direct_children(root, "metadata")), None)
    if metadata_element is None:
        metadata_element = next(iter(_descendants(root, "metadata")), None)
    metadata = BookMetadata()
    if metadata_element is not None:
        values: dict[str, list[str]] = {}
        for child in metadata_element:
            if not isinstance(child.tag, str):
                continue
            name = local_name(child.tag).lower()
            text = _text(child)
            if text:
                values.setdefault(name, []).append(text)
        metadata = BookMetadata(
            title=(values.get("title") or [""])[0],
            creators=values.get("creator", []),
            language=(values.get("language") or [""])[0],
            publisher=(values.get("publisher") or [""])[0],
            isbn=_isbn_from_identifiers(values.get("identifier", [])),
            identifiers=values.get("identifier", []),
            dates=values.get("date", []),
            subjects=values.get("subject", []),
            description=(values.get("description") or [""])[0],
            rights=(values.get("rights") or [""])[0],
        )
    else:
        xml_warnings.append("OPF metadata element is missing")

    manifest_element = next(iter(_direct_children(root, "manifest")), None)
    if manifest_element is None:
        raise EpubParseError(f"OPF manifest is missing: {opf_path}")
    manifest: dict[str, ManifestItem] = {}
    for item in _direct_children(manifest_element, "item"):
        item_id = item.get("id")
        href = item.get("href")
        media_type = item.get("media-type", "")
        if not item_id or not href:
            xml_warnings.append("manifest item missing id or href; ignored")
            continue
        if item_id in manifest:
            raise EpubParseError(f"duplicate manifest item id {item_id!r} in {opf_path}")
        properties = [part for part in item.get("properties", "").split() if part]
        parsed = urlparse(href)
        remote = parsed.scheme in {"http", "https"}
        if remote:
            resolved = href
            xml_warnings.append(f"remote manifest resource is not supported locally: {href}")
        else:
            try:
                resolved, fragment = resolve_relative(opf_dir, href)
            except PathSafetyError as exc:
                raise EpubSecurityError(
                    f"unsafe manifest href {href!r} in {opf_path}: {exc}"
                ) from exc
            if fragment:
                xml_warnings.append(f"manifest href contains fragment: {href}")
            if not archive.exists(resolved):
                xml_warnings.append(f"manifest resource missing from archive: {resolved}")
        manifest[item_id] = ManifestItem(
            id=item_id,
            href=resolved,
            media_type=media_type,
            properties=properties,
            remote=remote,
        )

    spine_element = next(iter(_direct_children(root, "spine")), None)
    if spine_element is None:
        raise EpubParseError(f"OPF spine is missing: {opf_path}")
    spine: list[SpineItem] = []
    for index, itemref in enumerate(_direct_children(spine_element, "itemref")):
        idref = itemref.get("idref")
        if not idref:
            xml_warnings.append(f"spine itemref at index {index} has no idref; skipped")
            continue
        item = manifest.get(idref)
        if item is None:
            raise EpubParseError(f"spine references unknown manifest id {idref!r}")
        if item.remote:
            xml_warnings.append(f"spine item {idref!r} is remote and unsupported")
            continue
        linear = (itemref.get("linear") or "yes").strip().lower() != "no"
        spine.append(
            SpineItem(
                index=index,
                idref=idref,
                href=item.href,
                media_type=item.media_type,
                linear=linear,
                properties=list(itemref.get("properties", "").split()),
            )
        )
    if not spine:
        raise EpubParseError(f"OPF spine contains no local items: {opf_path}")

    nav_path: str | None = None
    for item in manifest.values():
        if "nav" in item.properties and not item.remote:
            nav_path = item.href
            break

    toc_idref = spine_element.get("toc")
    ncx_path: str | None = None
    if toc_idref and toc_idref in manifest and not manifest[toc_idref].remote:
        ncx_path = manifest[toc_idref].href
    if ncx_path is None:
        for item in manifest.values():
            if item.media_type == "application/x-dtbncx+xml" and not item.remote:
                ncx_path = item.href
                break

    if version.startswith("3.") and nav_path is None:
        xml_warnings.append("EPUB 3 package has no manifest nav document; falling back to NCX/spine")
    if version.startswith("2.") and nav_path is not None:
        xml_warnings.append("EPUB 2 package exposes an EPUB 3 nav document; it will be preferred")

    return OpfPackage(
        opf_path=opf_path,
        epub_version=version,
        metadata=metadata,
        manifest=manifest,
        spine=spine,
        nav_path=nav_path,
        ncx_path=ncx_path,
        unique_identifier=unique_identifier,
        warnings=xml_warnings,
        opf_dir=opf_dir,
    )


def validate_manifest_paths(archive: EpubArchive, package: OpfPackage) -> list[str]:
    """Return warnings for local manifest entries absent from the archive."""

    warnings: list[str] = []
    for item in package.manifest.values():
        if item.remote:
            continue
        try:
            normalized = normalize_zip_path(unquote(item.href))
        except PathSafetyError as exc:
            warnings.append(f"unsafe local manifest path {item.href!r}: {exc}")
            continue
        if not archive.exists(normalized):
            warnings.append(f"manifest file absent from archive: {normalized}")
    return warnings
