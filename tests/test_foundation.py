"""Dependency-free checks for the initial project foundation."""

from __future__ import annotations

import ast
import logging
import unittest
from pathlib import Path

import chemextract
from chemextract.core import ProjectPaths, configure_logging
from chemextract.core.errors import ChemExtractError, RetrievalError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class PackageSmokeTests(unittest.TestCase):
    def test_package_has_version(self) -> None:
        self.assertRegex(chemextract.__version__, r"^\d+\.\d+\.\d+$")

    def test_domain_errors_share_a_base_type(self) -> None:
        self.assertTrue(issubclass(RetrievalError, ChemExtractError))

    def test_logging_configuration_accepts_known_level(self) -> None:
        configure_logging("DEBUG")
        self.assertTrue(logging.getLogger().isEnabledFor(logging.DEBUG))


class ProjectPathTests(unittest.TestCase):
    def test_paths_are_derived_from_explicit_root(self) -> None:
        paths = ProjectPaths.from_root(PROJECT_ROOT)
        self.assertEqual(paths.root, PROJECT_ROOT)
        self.assertEqual(paths.uploads, PROJECT_ROOT / "data" / "uploads")

    def test_directory_creation_is_explicit(self) -> None:
        paths = ProjectPaths.from_root(PROJECT_ROOT, "data/foundation-test")
        paths.ensure_runtime_dirs()
        self.assertTrue(paths.uploads.is_dir())
        self.assertTrue(paths.parsed.is_dir())
        self.assertTrue(paths.exports.is_dir())
        self.assertTrue(paths.indexes.is_dir())


class LegacySourceTests(unittest.TestCase):
    def test_legacy_python_files_parse_under_python_311_syntax(self) -> None:
        source_dir = PROJECT_ROOT / "src"
        python_files = sorted(source_dir.glob("*.py"))
        self.assertTrue(python_files, "Expected existing Python files in src/")
        for path in python_files:
            with self.subTest(path=path.name):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


if __name__ == "__main__":
    unittest.main()
