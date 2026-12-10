"""Stage 10 service-layer tests: projects, imports, extraction and storage."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from translation_audit.services.errors import (
    FileTooLargeError,
    FileValidationError,
    InvalidProjectError,
    ProjectNotFoundError,
    StorageCorruptionError,
    UnsupportedFormatError,
    redact_absolute_paths,
)
from translation_audit.services.extraction_service import ExtractionService
from translation_audit.services.import_service import ImportService
from translation_audit.services.project_service import ProjectService
from translation_audit.services.runtime import RuntimeConfig
from translation_audit.utils.hashing import sha256_file
from tests.helpers import build_basic_pair

TOKEN = "test-token"


def _runtime(tmp_path: Path, **overrides) -> RuntimeConfig:
    values = {
        "data_dir": tmp_path / "data",
        "api_token": TOKEN,
        "stage8_data_dir": None,
    }
    values.update(overrides)
    return RuntimeConfig(**values)


def _write_text(tmp_path: Path, name: str, text: str, encoding: str = "utf-8") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding=encoding)
    return path


def _minimal_container_xml() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )


def _minimal_opf() -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="bookid"><metadata '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:identifier id=\"bookid\">urn:uuid:test</dc:identifier>"
        "<dc:title>Test</dc:title><dc:language>en</dc:language></metadata>"
        '<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        '</manifest><spine><itemref idref="c1"/></spine></package>'
    )


def _zip_with_entries(path: Path, entries: dict[str, bytes]) -> Path:
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, payload in entries.items():
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, payload)
    return path


def test_project_create_get_list_update_delete(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        created = projects.create_project(
            "  Book A  ", source_language="en", target_language="zh"
        )
        project_id = created["project_id"]
        assert project_id.startswith("PRJ_")
        assert created["name"] == "Book A"
        assert created["status"] == "CREATED"
        assert created["source_language"] == "en"
        assert created["target_language"] == "zh"
        assert projects.app_db.count() == 1

        root = config.project_dir(project_id)
        for sub in ("input", "extracted", "alignment", "runs", "logs", "cache"):
            assert (root / sub).is_dir()
        assert (root / "project.json").is_file()

        fetched = projects.get_project(project_id)
        assert fetched["project_id"] == project_id
        assert [item["project_id"] for item in projects.list_projects()] == [project_id]

        updated = projects.update_project(project_id, name="Book B", status="FILES_IMPORTED")
        assert updated["name"] == "Book B"
        assert updated["status"] == "FILES_IMPORTED"

        projects.delete_project(project_id)
        assert not root.exists()
        assert projects.app_db.count() == 0
        with pytest.raises(ProjectNotFoundError):
            projects.get_project(project_id)


def test_project_validation_and_unknown_ids(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        with pytest.raises(InvalidProjectError):
            projects.create_project("   ")
        with pytest.raises(InvalidProjectError):
            projects.create_project("x" * 201)
        project_id = projects.create_project("Valid")["project_id"]
        with pytest.raises(InvalidProjectError):
            projects.update_project(project_id, name=None)
        with pytest.raises(InvalidProjectError):
            projects.update_project(project_id, name="   ")
        with pytest.raises(ProjectNotFoundError):
            projects.get_project("PRJ_000000000000")
    with pytest.raises(ValueError):
        config.project_dir("../escape")


def test_two_projects_are_isolated(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        first = projects.create_project("First")
        second = projects.create_project("Second")
        imports = ImportService(config, projects)
        extraction = ExtractionService(config, projects)

        first_txt = _write_text(tmp_path, "first.txt", "Chapter 1\n\nFirst book text.\n")
        second_txt = _write_text(tmp_path, "second.txt", "Chapter 1\n\nSecond book text.\n")
        imports.import_file(first["project_id"], "source", first_txt)
        imports.import_file(second["project_id"], "source", second_txt)
        extraction.extract(first["project_id"], "source")

        first_data = extraction.get_extraction(first["project_id"])
        second_data = extraction.get_extraction(second["project_id"])
        assert first_data["sides"]["source"]["status"] == "EXTRACTED"
        assert second_data["sides"]["source"] is None
        assert first_data["sides"]["source"]["chapters"][0]["title"] == "Chapter 1"

        extraction.extract(second["project_id"], "source")
        second_data = extraction.get_extraction(second["project_id"])
        assert second_data["sides"]["source"]["status"] == "EXTRACTED"
        first_paragraphs = extraction.get_paragraphs(first["project_id"], "source")
        second_paragraphs = extraction.get_paragraphs(second["project_id"], "source")
        assert [item["text_preview"] for item in first_paragraphs] != [
            item["text_preview"] for item in second_paragraphs
        ]


def test_import_epub_and_txt_records_hashes_and_copies(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    source, target = build_basic_pair(tmp_path)
    source_before = sha256_file(source)
    target_before = sha256_file(target)
    txt = _write_text(tmp_path, "translation.txt", "Chapter 1\n\nHello.\n")

    with ProjectService(config) as projects:
        project = projects.create_project("Book")
        project_id = project["project_id"]
        imports = ImportService(config, projects)

        source_record = imports.import_file(project_id, "source", source)
        assert source_record["format"] == "EPUB"
        assert source_record["encoding"] is None
        assert source_record["sha256"] == source_before
        assert source_record["size_bytes"] == source.stat().st_size
        assert source_record["stored_filename"] == "source.epub"
        stored = config.project_input_dir(project_id) / "source.epub"
        assert stored.is_file()
        assert sha256_file(stored) == source_before

        target_record = imports.import_file(project_id, "target", target)
        assert target_record["format"] == "EPUB"
        assert sha256_file(config.project_input_dir(project_id) / "target.epub") == target_before

        assert sha256_file(source) == source_before
        assert sha256_file(target) == target_before
        assert projects.get_project(project_id)["status"] == "FILES_IMPORTED"

        # Replace the target with a TXT file; old target.epub must not linger.
        txt_record = imports.import_file(project_id, "target", txt)
        assert txt_record["format"] == "TXT"
        assert txt_record["encoding"] == "utf-8"
        assert not (config.project_input_dir(project_id) / "target.epub").exists()
        assert (config.project_input_dir(project_id) / "target.txt").is_file()


def test_import_txt_explicit_encoding(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    path = tmp_path / "cp1252.txt"
    path.write_bytes("Café.\r\n\r\nNext.".encode("cp1252"))
    with ProjectService(config) as projects:
        project = projects.create_project("Encoding")
        project_id = project["project_id"]
        imports = ImportService(config, projects)
        record = imports.import_file(project_id, "source", path, encoding="cp1252")
        assert record["encoding"] == "cp1252"

        extraction = ExtractionService(config, projects)
        extraction.extract(project_id, "source")
        data = extraction.get_extraction(project_id, "source")
        assert data["sides"]["source"]["summary"]["encoding"] == "cp1252"
        paragraphs = extraction.get_paragraphs(project_id, "source")
        assert any("Café" in paragraph["text_preview"] for paragraph in paragraphs)


def test_import_rejects_unsupported_damaged_and_unsafe_epubs(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        project = projects.create_project("Security")
        project_id = project["project_id"]
        imports = ImportService(config, projects)

        pdf = _write_text(tmp_path, "notes.pdf", "not an epub")
        with pytest.raises(UnsupportedFormatError):
            imports.import_file(project_id, "source", pdf)

        damaged = tmp_path / "damaged.epub"
        damaged.write_bytes(b"this is not a zip archive")
        with pytest.raises(FileValidationError):
            imports.import_file(project_id, "source", damaged)

        traversal = _zip_with_entries(
            tmp_path / "traversal.epub",
            {
                "mimetype": b"application/epub+zip",
                "META-INF/container.xml": _minimal_container_xml().encode(),
                "../evil.txt": b"escape",
            },
        )
        with pytest.raises(FileValidationError):
            imports.import_file(project_id, "source", traversal)

        bomb = tmp_path / "bomb.epub"
        with ZipFile(bomb, "w", ZIP_DEFLATED) as archive:
            archive.writestr("META-INF/container.xml", _minimal_container_xml())
            archive.writestr("OEBPS/content.opf", _minimal_opf())
            archive.writestr("OEBPS/zeros.bin", b"\x00" * (2 * 1024 * 1024))
        with pytest.raises(FileValidationError):
            imports.import_file(project_id, "source", bomb)

        # Failed imports must not leave a stored source file behind.
        assert not (config.project_input_dir(project_id) / "source.epub").exists()
        assert imports.get_files(project_id) == []


def test_import_size_limits(tmp_path: Path) -> None:
    config = _runtime(tmp_path, max_upload_mb=5, max_extracted_mb=1)
    with ProjectService(config) as projects:
        project = projects.create_project("Limits")
        project_id = project["project_id"]
        imports = ImportService(config, projects)

        large = tmp_path / "large.txt"
        large.write_bytes(b"a" * (5 * 1024 * 1024 + 1))
        with pytest.raises(FileTooLargeError):
            imports.import_file(project_id, "source", large)

        # Within the upload limit but above the extracted-content limit.
        expanded = tmp_path / "expanded.txt"
        expanded.write_bytes(b"b" * (1024 * 1024 + 16))
        with pytest.raises(FileValidationError):
            imports.import_file(project_id, "source", expanded)


def test_extraction_persists_and_reopens(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    source, target = build_basic_pair(tmp_path)
    with ProjectService(config) as projects:
        project = projects.create_project("Persist")
        project_id = project["project_id"]
        imports = ImportService(config, projects)
        imports.import_file(project_id, "source", source)
        imports.import_file(project_id, "target", target)
        extraction = ExtractionService(config, projects)
        result = extraction.extract(project_id)
        assert set(result["sides"]) == {"source", "target"}
        assert result["sides"]["source"]["chapter_count"] >= 2
        assert result["sides"]["target"]["chapter_count"] >= 2
        assert projects.get_project(project_id)["status"] == "EXTRACTED"

        payload_path = config.project_extracted_dir(project_id) / "source.json"
        manifest_path = config.project_extracted_dir(project_id) / "extraction_manifest.json"
        assert payload_path.is_file()
        assert manifest_path.is_file()
        payload = json.loads(payload_path.read_text(encoding="utf-8"))
        assert payload["extraction"]["side"] == "source"
        assert "book" in payload and "chapters" in payload
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert set(manifest["sides"]) == {"source", "target"}

    # New service instance simulates a process restart.
    with ProjectService(config) as reopened:
        extraction = ExtractionService(config, reopened)
        persisted = extraction.get_extraction(project_id)
        assert persisted["sides"]["source"]["status"] == "EXTRACTED"
        assert persisted["sides"]["target"]["status"] == "EXTRACTED"
        assert persisted["sides"]["source"]["summary"]["chapter_count"] >= 2
        paragraphs = extraction.get_paragraphs(project_id, "source")
        assert paragraphs
        assert all(paragraph["text_sha256"] for paragraph in paragraphs)


def test_epub_extraction_limits_follow_runtime_config(tmp_path: Path) -> None:
    config = _runtime(tmp_path, max_extracted_mb=2)
    with ProjectService(config) as projects:
        extraction = ExtractionService(config, projects)
        core = extraction._epub_config()
        assert core.get("epub.limits.max_total_bytes") == 2 * 1024 * 1024
        assert core.get("epub.limits.max_file_bytes") == 2 * 1024 * 1024


def test_project_delete_keeps_original_user_file(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    original = _write_text(tmp_path, "original.txt", "Chapter 1\n\nText.\n")
    original_bytes = original.read_bytes()
    with ProjectService(config) as projects:
        project = projects.create_project("Delete")
        project_id = project["project_id"]
        ImportService(config, projects).import_file(project_id, "source", original)
        projects.delete_project(project_id)
    assert original.is_file()
    assert original.read_bytes() == original_bytes


def test_corrupt_app_database_is_reported(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config):
        pass
    config.app_db_path.write_bytes(b"not a sqlite database")
    for suffix in ("-wal", "-shm"):
        (Path(str(config.app_db_path) + suffix)).unlink(missing_ok=True)
    with pytest.raises(StorageCorruptionError):
        ProjectService(config)


def test_corrupt_project_database_is_reported(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        project_id = projects.create_project("Corrupt")["project_id"]
    db_path = config.project_db_path(project_id)
    db_path.write_bytes(b"not a sqlite database")
    for suffix in ("-wal", "-shm"):
        (Path(str(db_path) + suffix)).unlink(missing_ok=True)
    with ProjectService(config) as projects:
        with pytest.raises(StorageCorruptionError):
            projects.get_project(project_id)


def test_database_schema_versions_and_tables(tmp_path: Path) -> None:
    config = _runtime(tmp_path)
    with ProjectService(config) as projects:
        project_id = projects.create_project("Schema")["project_id"]
    app = sqlite3.connect(config.app_db_path)
    try:
        app_versions = [row[0] for row in app.execute("SELECT version FROM schema_migrations")]
        assert app_versions == [1, 2, 3]
        tables = {row[0] for row in app.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"projects", "providers", "schema_migrations"} <= tables
    finally:
        app.close()
    project = sqlite3.connect(config.project_db_path(project_id))
    try:
        versions = [row[0] for row in project.execute("SELECT version FROM schema_migrations")]
        assert versions == [1, 2, 3]
        tables = {row[0] for row in project.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "files",
            "extraction",
            "chapters",
            "paragraphs",
            "runs",
            "audit_runs",
            "run_tasks",
            "run_issues",
            "run_events",
        } <= tables
    finally:
        project.close()


def test_redact_absolute_paths() -> None:
    assert redact_absolute_paths(r"failed at E:\data\book.epub") == "failed at <path>"
    assert redact_absolute_paths("failed at /home/user/book.epub") == "failed at <path>"
    assert redact_absolute_paths("no path here") == "no path here"


def test_runtime_configuration_from_environment(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TRANSLATION_AUDIT_DATA_DIR", str(tmp_path / "env-data"))
    monkeypatch.setenv("TRANSLATION_AUDIT_MAX_UPLOAD_MB", "12")
    monkeypatch.setenv("TRANSLATION_AUDIT_MAX_EXTRACTED_SIZE_MB", "34")
    monkeypatch.setenv("TRANSLATION_AUDIT_LOG_LEVEL", "debug")
    monkeypatch.setenv("TRANSLATION_AUDIT_API_TOKEN", "environment-token")
    monkeypatch.setenv("TRANSLATION_AUDIT_API_PORT", "8123")
    monkeypatch.setenv("TRANSLATION_AUDIT_API_HOST", "127.0.0.1")
    monkeypatch.delenv("TRANSLATION_AUDIT_STAGE8_DATA_DIR", raising=False)
    config = RuntimeConfig.from_env()
    assert config.data_dir == (tmp_path / "env-data").resolve()
    assert config.max_upload_mb == 12
    assert config.max_extracted_mb == 34
    assert config.log_level == "DEBUG"
    assert config.api_token == "environment-token"
    assert config.api_port == 8123
    assert config.stage8_data_dir is None

    monkeypatch.setenv("TRANSLATION_AUDIT_API_HOST", "0.0.0.0")
    with pytest.raises(ValueError):
        RuntimeConfig.from_env()
