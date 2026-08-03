"""Executable dependency rules for the ChemExtract package layers."""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "chemextract"

LAYER_FORBIDDEN_IMPORTS: dict[str, tuple[str, ...]] = {
    "core": (
        "chemextract.agent",
        "chemextract.api",
        "chemextract.database",
        "chemextract.document",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.services",
    ),
    "schemas": (
        "chemextract.agent",
        "chemextract.api",
        "chemextract.database",
        "chemextract.document",
        "chemextract.legacy",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.services",
    ),
    "document": (
        "chemextract.agent",
        "chemextract.api",
        "chemextract.database",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.services",
    ),
    "runtime": (
        "chemextract.agent",
        "chemextract.api",
        "chemextract.database",
        "chemextract.document",
        "chemextract.legacy",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.services",
    ),
    "api": (
        "chemextract.agent",
        "chemextract.document",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.services",
        "chemextract.worker",
    ),
    "exporters": (
        "chemextract.agent",
        "chemextract.api",
        "chemextract.database",
        "chemextract.document",
        "chemextract.llm",
        "chemextract.mcp_server",
        "chemextract.rag",
        "chemextract.runtime",
        "chemextract.services",
        "chemextract.worker",
    ),
    "worker": ("chemextract.api",),
}


def imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_low_level_layers_do_not_import_higher_layers(self) -> None:
        violations: list[str] = []
        for layer, forbidden_prefixes in LAYER_FORBIDDEN_IMPORTS.items():
            for path in (PACKAGE_ROOT / layer).rglob("*.py"):
                for module in imported_modules(path):
                    if module.startswith(forbidden_prefixes):
                        violations.append(f"{path.relative_to(PACKAGE_ROOT)} -> {module}")
        self.assertEqual(violations, [], "Invalid layer imports:\n" + "\n".join(violations))

    def test_new_package_does_not_bypass_legacy_adapter(self) -> None:
        violations: list[str] = []
        for path in PACKAGE_ROOT.rglob("*.py"):
            if "legacy" in path.relative_to(PACKAGE_ROOT).parts:
                continue
            for module in imported_modules(path):
                if module == "src" or module.startswith("src."):
                    violations.append(f"{path.relative_to(PACKAGE_ROOT)} -> {module}")
        self.assertEqual(violations, [], "Direct legacy imports:\n" + "\n".join(violations))


if __name__ == "__main__":
    unittest.main()
