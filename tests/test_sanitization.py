from __future__ import annotations

import os
import pathlib
import re
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

TEXT_SUFFIXES = {
    ".py",
    ".md",
    ".toml",
    ".txt",
    ".json",
    ".yaml",
    ".yml",
    ".cfg",
    ".ini",
    ".gitignore",
}
SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}


def _iter_repo_text_files() -> list[pathlib.Path]:
    files: list[pathlib.Path] = []
    for path in REPO_ROOT.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if not path.is_file():
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name in {".gitignore", "py.typed"}:
            files.append(path)
    return sorted(files)


def _build_forbidden_patterns() -> dict[str, re.Pattern[str]]:
    url_scheme = "ht" + "tps?://"
    phone_pattern = r"(?<!\d)0\d{1,4}-\d{1,4}-\d{3,4}(?!\d)"
    invoice_id_pattern = r"\b" + "T" + r"\d{13}\b"

    patterns: dict[str, re.Pattern[str]] = {
        "url_scheme": re.compile(url_scheme, re.IGNORECASE),
        "phone_number": re.compile(phone_pattern),
        "invoice_registration_id": re.compile(invoice_id_pattern),
    }
    extra_terms = [
        re.escape(term.strip())
        for term in os.environ.get("SANITIZATION_FORBIDDEN_TERMS", "").split(",")
        if term.strip()
    ]
    if extra_terms:
        patterns["forbidden_term"] = re.compile("|".join(extra_terms), re.IGNORECASE)
    return patterns


class TestRepositorySanitization(unittest.TestCase):
    def test_no_forbidden_patterns_in_repo_files(self) -> None:
        patterns = _build_forbidden_patterns()
        files = _iter_repo_text_files()
        self.assertGreater(len(files), 0, "Expected at least one repository file to scan.")

        violations: list[str] = []
        for file_path in files:
            content = file_path.read_text(encoding="utf-8")
            rel = file_path.relative_to(REPO_ROOT).as_posix()
            for name, regex in patterns.items():
                for match in regex.finditer(content):
                    line_no = content.count("\n", 0, match.start()) + 1
                    violations.append(f"{rel}:{line_no} matched {name}: {match.group(0)!r}")

        self.assertEqual(
            violations,
            [],
            "Sanitization check failed:\n" + "\n".join(violations),
        )


if __name__ == "__main__":
    unittest.main()
