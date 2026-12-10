"""Safe ZIP and XML access for EPUB files.

EPUB files are never extracted to disk by this module. XML is parsed from
archive bytes with external entities, DTD loading and network access
disabled. The raw EPUB is always opened read-only.
"""

from __future__ import annotations

import html.entities
import logging
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from lxml import etree

from ..utils.paths import PathSafetyError, normalize_zip_path

LOGGER = logging.getLogger(__name__)

_XML_ENTITY_RE = re.compile(rb"&([A-Za-z][A-Za-z0-9]+);")
_XML_STANDARD_ENTITIES = {b"amp", b"lt", b"gt", b"quot", b"apos"}
_DOCTYPE_RE = re.compile(rb"<!DOCTYPE\s+[^>\[]*(?:\[[\s\S]*?\])?\s*>", re.IGNORECASE)


class EpubError(RuntimeError):
    """Base error for malformed or unsafe EPUB input."""


class EpubSecurityError(EpubError):
    """Raised when a ZIP/XML security limit or path rule is violated."""


class EpubParseError(EpubError):
    """Raised when required EPUB XML cannot be parsed."""


@dataclass(frozen=True)
class EpubLimits:
    max_entries: int = 5000
    max_file_bytes: int = 52_428_800
    max_total_bytes: int = 536_870_912
    max_compression_ratio: float = 200.0
    min_ratio_check_bytes: int = 1_048_576

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "EpubLimits":
        return cls(
            max_entries=int(data.get("max_entries", 5000)),
            max_file_bytes=int(data.get("max_file_bytes", 52_428_800)),
            max_total_bytes=int(data.get("max_total_bytes", 536_870_912)),
            max_compression_ratio=float(data.get("max_compression_ratio", 200.0)),
            min_ratio_check_bytes=int(data.get("min_ratio_check_bytes", 1_048_576)),
        )


@dataclass
class ZipEntry:
    name: str
    size: int
    compress_size: int
    flag_bits: int
    crc: int
    is_dir: bool


@dataclass
class ContainerData:
    opf_path: str
    rootfile_paths: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class EpubArchive:
    """Read-only, validated ZIP access to an EPUB."""

    def __init__(self, path: str | Path, limits: EpubLimits | None = None) -> None:
        self.path = Path(path)
        self.limits = limits or EpubLimits()
        self._zip: zipfile.ZipFile | None = None
        self.entries: dict[str, ZipEntry] = {}

    def __enter__(self) -> "EpubArchive":
        self.open()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def open(self) -> None:
        if not self.path.is_file():
            raise EpubError(f"EPUB file not found: {self.path}")
        try:
            self._zip = zipfile.ZipFile(self.path, mode="r", allowZip64=True)
        except (zipfile.BadZipFile, OSError) as exc:
            raise EpubParseError(f"cannot open EPUB ZIP {self.path}: {exc}") from exc
        try:
            self._validate_entries()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None

    def _validate_entries(self) -> None:
        assert self._zip is not None
        infos = self._zip.infolist()
        if len(infos) > self.limits.max_entries:
            raise EpubSecurityError(
                f"EPUB entry count {len(infos)} exceeds limit {self.limits.max_entries}"
            )
        total_size = 0
        seen: dict[str, str] = {}
        entries: dict[str, ZipEntry] = {}
        for info in infos:
            raw_name = info.filename
            try:
                normalized = normalize_zip_path(raw_name)
            except PathSafetyError as exc:
                raise EpubSecurityError(f"unsafe EPUB ZIP entry {raw_name!r}: {exc}") from exc
            is_dir = raw_name.endswith("/")
            if not is_dir and normalized in entries:
                raise EpubSecurityError(f"duplicate EPUB ZIP entry: {normalized}")
            folded = normalized.casefold()
            if folded in seen and seen[folded] != normalized:
                raise EpubSecurityError(
                    f"case-insensitive duplicate EPUB ZIP entry: {seen[folded]!r} / {normalized!r}"
                )
            seen[folded] = normalized
            if info.flag_bits & 0x1:
                raise EpubSecurityError(f"encrypted EPUB ZIP entry rejected: {normalized}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise EpubSecurityError(f"symbolic-link EPUB ZIP entry rejected: {normalized}")
            if info.file_size > self.limits.max_file_bytes:
                raise EpubSecurityError(
                    f"EPUB entry {normalized} size {info.file_size} exceeds per-file limit"
                )
            total_size += info.file_size
            if total_size > self.limits.max_total_bytes:
                raise EpubSecurityError(
                    f"EPUB total uncompressed size exceeds limit {self.limits.max_total_bytes}"
                )
            if (
                info.file_size >= self.limits.min_ratio_check_bytes
                and info.compress_size > 0
                and (info.file_size / info.compress_size) > self.limits.max_compression_ratio
            ):
                raise EpubSecurityError(
                    f"EPUB entry {normalized} has suspicious compression ratio "
                    f"{info.file_size / info.compress_size:.1f}"
                )
            if not is_dir:
                entries[normalized] = ZipEntry(
                    name=normalized,
                    size=info.file_size,
                    compress_size=info.compress_size,
                    flag_bits=info.flag_bits,
                    crc=info.CRC,
                    is_dir=False,
                )
        if "META-INF/container.xml" not in entries:
            raise EpubParseError("META-INF/container.xml is missing")
        self.entries = entries

    def exists(self, name: str) -> bool:
        return normalize_zip_path(name) in self.entries

    def read_bytes(self, name: str, max_bytes: int | None = None) -> bytes:
        """Read one archive member after validating its path and size."""

        if self._zip is None:
            raise EpubError("EPUB archive is not open")
        normalized = normalize_zip_path(name)
        entry = self.entries.get(normalized)
        if entry is None:
            raise EpubParseError(f"EPUB entry not found: {normalized}")
        limit = max_bytes if max_bytes is not None else self.limits.max_file_bytes
        if entry.size > limit:
            raise EpubSecurityError(
                f"EPUB entry {normalized} size {entry.size} exceeds read limit {limit}"
            )
        try:
            data = self._zip.read(entry.name)
        except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
            raise EpubParseError(f"cannot read EPUB entry {normalized}: {exc}") from exc
        if len(data) > limit:
            raise EpubSecurityError(
                f"decompressed EPUB entry {normalized} exceeded read limit {limit}"
            )
        return data


def _repair_named_entities(data: bytes) -> tuple[bytes, list[str]]:
    """Replace common HTML named entities with numeric XML references.

    This avoids loading DTDs or enabling entity expansion. If an unknown
    named entity remains, XML parsing fails rather than silently dropping it.
    """

    warnings: list[str] = []
    replacements = 0

    def replace(match: re.Match[bytes]) -> bytes:
        nonlocal replacements
        name = match.group(1)
        if name in _XML_STANDARD_ENTITIES:
            return match.group(0)
        key = name.decode("ascii")
        value = html.entities.html5.get(key + ";") or html.entities.html5.get(key)
        if value is None:
            return match.group(0)
        replacements += 1
        return "".join(f"&#{ord(char)};" for char in value).encode("ascii")

    repaired = _XML_ENTITY_RE.sub(replace, data)
    if replacements:
        warnings.append(
            f"replaced {replacements} HTML named entity reference(s) with numeric references"
        )
    return repaired, warnings


def parse_xml_secure(
    data: bytes,
    source: str,
    *,
    allow_named_entities: bool = True,
    max_bytes: int = 33_554_432,
) -> tuple[etree._Element, list[str]]:
    """Parse XML without network access, DTD loading or entity expansion.

    A DOCTYPE without an internal entity subset is stripped only after any
    ``<!ENTITY`` declaration is rejected. Common HTML named entities are
    converted to numeric character references when allowed.
    """

    if len(data) > max_bytes:
        raise EpubSecurityError(f"XML file {source} exceeds size limit {max_bytes}")
    if b"<!ENTITY" in data.upper():
        raise EpubSecurityError(f"XML entity declarations are not allowed: {source}")
    warnings: list[str] = []
    cleaned = _DOCTYPE_RE.sub(b"", data)
    if cleaned != data:
        warnings.append("removed DOCTYPE declaration; external DTD loading is disabled")
    if allow_named_entities:
        cleaned, entity_warnings = _repair_named_entities(cleaned)
        warnings.extend(entity_warnings)
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        recover=False,
        huge_tree=False,
        remove_blank_text=False,
        strip_cdata=False,
    )
    try:
        root = etree.fromstring(cleaned, parser=parser)
    except etree.XMLSyntaxError as exc:
        raise EpubParseError(f"invalid XML in {source}: {exc}") from exc
    return root, warnings


def local_name(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def namespace_uri(tag: str) -> str | None:
    if tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return None


def strip_namespaces(root: etree._Element) -> None:
    """Remove namespaces in place while preserving EPUB/xlink attributes.

    This makes stored absolute XPaths stable and directly evaluable with
    lxml. EPUB ``epub:type`` becomes ``data-epub-type``; xlink hrefs become
    ``xlink-href``; ``xml:lang`` becomes ``xml-lang``.
    """

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        element.tag = local_name(element.tag)
        attributes: list[tuple[str, str]] = []
        used: set[str] = set()
        for key, value in list(element.attrib.items()):
            if not key.startswith("{"):
                base_key = key
            else:
                uri = namespace_uri(key) or ""
                local = local_name(key)
                if uri == "http://www.idpf.org/2007/ops" and local == "type":
                    base_key = "data-epub-type"
                elif uri == "http://www.w3.org/1999/xlink" and local == "href":
                    base_key = "xlink-href"
                elif uri == "http://www.w3.org/XML/1998/namespace":
                    base_key = f"xml-{local}"
                else:
                    base_key = f"ns-{local}"
            new_key = base_key
            suffix = 2
            while new_key in used:
                new_key = f"{base_key}-{suffix}"
                suffix += 1
            used.add(new_key)
            attributes.append((new_key, value))
        element.attrib.clear()
        for key, value in attributes:
            element.set(key, value)


def read_container(archive: EpubArchive) -> ContainerData:
    """Read META-INF/container.xml and locate the package document."""

    data = archive.read_bytes("META-INF/container.xml")
    root, warnings = parse_xml_secure(data, "META-INF/container.xml")
    rootfiles: list[str] = []
    for element in root.iter():
        if local_name(element.tag) != "rootfile":
            continue
        full_path = element.get("full-path")
        media_type = element.get("media-type", "")
        if not full_path:
            raise EpubParseError("container.xml rootfile has no full-path")
        if media_type and media_type != "application/oebps-package+xml":
            warnings.append(f"unexpected rootfile media-type: {media_type}")
        try:
            normalized = normalize_zip_path(full_path)
        except PathSafetyError as exc:
            raise EpubSecurityError(f"unsafe OPF path in container.xml: {exc}") from exc
        if archive.exists(normalized):
            rootfiles.append(normalized)
        else:
            warnings.append(f"container.xml rootfile not found in archive: {normalized}")
    if not rootfiles:
        raise EpubParseError("container.xml contains no readable OPF rootfile")
    return ContainerData(opf_path=rootfiles[0], rootfile_paths=rootfiles, warnings=warnings)


def get_epub_type(element: etree._Element) -> str:
    value = element.get("data-epub-type") or element.get("epub:type") or ""
    return value.strip().lower()


def epub_types(element: etree._Element) -> set[str]:
    return {part.strip().lower() for part in re.split(r"[\s,]+", get_epub_type(element)) if part}
