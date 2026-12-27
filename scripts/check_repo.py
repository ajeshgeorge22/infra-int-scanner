"""Repository checks: broken links, credentials, unfinished code. Needs only Python: python scripts/check_repo.py"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
SKIP = {
    ".git", ".venv", "node_modules", "dist", ".tools", ".demo", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "playwright-report", "test-results", "e2e-screenshots",
}  # fmt: skip
TEXT = {
    ".py", ".ts", ".tsx", ".js", ".json", ".yaml", ".yml", ".md", ".sh", ".ps1", ".css", ".html", ".conf", ".toml",
    ".tf", ".txt", ".example", ".mako", "",
}  # fmt: skip
SECRETS = {
    "private key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----\s*\n[A-Za-z0-9+/=]{20}",
    "API key": r"\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_-]{24,}|gh[pousr]_[A-Za-z0-9]{30,}|AKIA[A-Z0-9]{16})\b",
    "token": r"\beyJ[\w-]{30,}\.[\w-]{30,}\.[\w-]{20,}",
    "filled secret": r"(?m)^(?:APP_SECRET_KEY|POSTGRES_PASSWORD|OPENAI_API_KEY|ANTHROPIC_API_KEY)=\S+",
}
UNFINISHED = (
    r"\b(?:TODO|FIXME|XXX|HACK)\b|raise NotImplementedError|(?i:lorem ipsum|coming soon|not implemented yet)"
)


def files() -> list[Path]:
    found = []
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        ignored = SKIP.intersection(relative.parts) or path.name in (".env", "package-lock.json", "LICENSE")
        if path.is_file() and not ignored and path.suffix in TEXT:
            found.append(path)
    return found


def anchors(text: str) -> set[str]:
    headings = re.findall(r"(?m)^#{1,6}\s+(.+)$", re.sub(r"(?s)```.*?```", "", text))
    return {re.sub(r"[^\w\- ]", "", h.lower()).strip().replace(" ", "-") for h in headings}


def broken_links(path: Path, text: str) -> list[str]:
    problems = []
    for target in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"(?s)```.*?```", "", text)):
        if re.match(r"[a-z]+:", target):
            continue
        name, _, anchor = unquote(target).partition("#")
        file = (path.parent / name).resolve() if name else path
        if not file.exists():
            problems.append(f"broken link to {target}")
        elif anchor and file.suffix == ".md" and anchor not in anchors(file.read_text(encoding="utf-8")):
            problems.append(f"broken anchor {target}")
    return problems


def main() -> int:
    problems = []
    checked = files()
    for path in checked:
        name = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if path.suffix == ".md":
            problems += [f"{name}: {p}" for p in broken_links(path, text)]
        # Tests contain made-up credentials on purpose, to prove that redaction works.
        if "tests" not in path.parts:
            problems += [
                f"{name}: looks like a {kind}" for kind, rule in SECRETS.items() if re.search(rule, text)
            ]
        if path != Path(__file__).resolve() and re.search(UNFINISHED, text):
            problems.append(f"{name}: unfinished code or text")
    print("\n".join(problems) or f"{len(checked)} files checked, no problems found")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
