from pathlib import Path
import re
from datetime import datetime

# ==================================================
# KONFIGURACJA
# ==================================================

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "gemini_export"

CODE_OUTPUT = OUTPUT_DIR / "PROJECT_CODE.txt"
STRUCTURE_OUTPUT = OUTPUT_DIR / "PROJECT_STRUCTURE.md"

# Maksymalny rozmiar pojedynczego pliku: 1 MB
MAX_FILE_SIZE = 1 * 1024 * 1024

# Rozszerzenia plików, które chcemy analizować
INCLUDE_EXTENSIONS = {
    ".py", ".ts", ".tsx", ".js", ".jsx",
    ".mjs", ".cjs", ".css", ".scss",
    ".html", ".md", ".mdx", ".json",
    ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".sql", ".sh", ".ps1",
    ".txt", ".xml", ".svg", ".gitignore",
    ".example"
}

# Nazwy plików, które chcemy uwzględnić
INCLUDE_NAMES = {
    "Dockerfile",
    "Makefile",
    ".gitignore",
    ".dockerignore",
    "requirements.txt",
    "package.json",
    "next.config.mjs",
    "tsconfig.json",
    "README",
    "README.md",
}

# Katalogi do pominięcia
EXCLUDED_DIRS = {
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".git",
    ".next",
    ".vscode",
    "dist",
    "build",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "gemini_export",
}

# Pliki do pominięcia
EXCLUDED_FILES = {
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    ".env.test",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
}

# Bezpieczne maskowanie sekretów:
# - nie dopasowuje przez znaki nowej linii ([ \t]* zamiast \s*)
# - nie dopasowuje operatorów == / === ((?![=]))
# - w kodzie źródłowym maskuje wyłącznie niepuste literały w cudzysłowach
CODE_SECRET_PATTERNS = [
    (
        re.compile(
            r'(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token|'
            r'auth[_-]?token|client[_-]?secret)\b'
            r'([ \t]*[:=][ \t]*)(?!=)(["\'])([^"\'\r\n]{8,})\3'
        ),
        r'\1\2\3[REDACTED]\3',
    ),
]

ENV_SECRET_PATTERNS = [
    (
        re.compile(
            r'(?im)^([ \t]*[A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD)[A-Z0-9_]*)'
            r'([ \t]*=[ \t]*)(["\']?)([^\r\n#"\']+)(["\']?)'
        ),
        r'\1\2\3[REDACTED]\5',
    ),
]


def should_include(path: Path) -> bool:
    """Sprawdza, czy plik jest istotny dla analizy projektu."""

    if any(part in EXCLUDED_DIRS for part in path.parts):
        return False

    if path.name in EXCLUDED_FILES:
        return False

    if path.name.startswith(".env") and path.name != ".env.example":
        return False

    if path.name in INCLUDE_NAMES:
        return True

    if path.suffix.lower() in INCLUDE_EXTENSIONS:
        return True

    return False


def redact_secrets(content: str, path: Path) -> str:
    """Maskuje wyłącznie faktyczne wartości sekretów, nie naruszając typów ani składni kodu."""

    patterns = ENV_SECRET_PATTERNS if path.name.startswith(".env") else CODE_SECRET_PATTERNS
    for pattern, replacement in patterns:
        content = pattern.sub(replacement, content)

    return content


def collect_files():
    """Zbiera wszystkie istotne pliki projektu."""

    files = []

    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue

        if not should_include(path.relative_to(ROOT)):
            continue

        files.append(path)

    return sorted(files, key=lambda p: p.relative_to(ROOT).as_posix().lower())


def build_tree(files):
    """Buduje drzewo katalogów z uwzględnieniem zebranych plików."""

    entries = set()

    for file in files:
        relative = file.relative_to(ROOT)
        parts = relative.parts

        for i in range(1, len(parts) + 1):
            entries.add(tuple(parts[:i]))

    lines = [ROOT.name + "/"]

    def render(parent=(), indent=0):
        children = [
            entry for entry in entries
            if len(entry) == len(parent) + 1
            and entry[:-1] == parent
        ]

        children.sort(key=lambda x: (
            x[-1] not in {e[0] for e in entries if len(e) > len(x)},
            x[-1].lower()
        ))

        for child in children:
            name = child[-1]
            is_dir = any(
                len(entry) > len(child) and entry[:len(child)] == child
                for entry in entries
            )

            suffix = "/" if is_dir else ""
            lines.append("    " * indent + name + suffix)

            if is_dir:
                render(child, indent + 1)

    render()
    return "\n".join(lines)


def build_mermaid():
    """Tworzy diagram logicznego podziału projektu."""

    return """```mermaid
flowchart TB
    ROOT["Projekt"]

    ROOT --> BE["Backend - Python / FastAPI"]
    ROOT --> FE["Frontend - Next.js / TypeScript"]

    BE --> APP["backend/app"]
    BE --> TESTS["backend/tests"]

    APP --> ROUTERS["routers"]
    APP --> SERVICES["services"]
    APP --> MODELS["models.py"]
    APP --> DB["database.py"]
    APP --> MAIN["main.py"]
    APP --> CONFIG["config.py"]
    APP --> SECURITY["security.py"]

    FE --> FAPP["frontend/app"]
    FE --> COMPONENTS["frontend/components"]
    FE --> LIB["frontend/lib"]
    FE --> PUBLIC["frontend/public"]

    FAPP --> PAGES["page.tsx / layout.tsx"]
    LIB --> API["api.ts / utils.ts"]
```"""


def create_code_file(files):
    """Tworzy jeden dokument ze wszystkimi plikami źródłowymi."""

    OUTPUT_DIR.mkdir(exist_ok=True)

    total_chars = 0
    included = 0
    skipped = []

    with CODE_OUTPUT.open("w", encoding="utf-8") as output:

        output.write("PROJECT CODE EXPORT\n")
        output.write(f"Project: {ROOT.name}\n")
        output.write(f"Generated: {datetime.now().isoformat()}\n")
        output.write(f"Files discovered: {len(files)}\n")
        output.write("=" * 80 + "\n\n")

        for file in files:
            relative = file.relative_to(ROOT)

            try:
                if file.stat().st_size > MAX_FILE_SIZE:
                    skipped.append((relative, "file too large"))
                    continue

                content = file.read_text(encoding="utf-8-sig")
                content = redact_secrets(content, relative)

                output.write("\n\n")
                output.write("=" * 80 + "\n")
                output.write(f"FILE: {relative.as_posix()}\n")
                output.write("=" * 80 + "\n\n")
                output.write(content)
                output.write("\n")

                included += 1
                total_chars += len(content)

            except UnicodeDecodeError:
                skipped.append((relative, "not UTF-8 text"))
            except OSError as error:
                skipped.append((relative, str(error)))

        output.write("\n\n" + "=" * 80 + "\n")
        output.write("EXPORT SUMMARY\n")
        output.write(f"Included files: {included}\n")
        output.write(f"Skipped files: {len(skipped)}\n")
        output.write(f"Total characters: {total_chars}\n")

    return included, skipped


def create_structure_file(files, included, skipped):
    """Tworzy dokumentację struktury projektu."""

    OUTPUT_DIR.mkdir(exist_ok=True)

    tree = build_tree(files)

    lines = [
        f"# Project structure: {ROOT.name}",
        "",
        f"Generated: {datetime.now().isoformat()}",
        "",
        "## 1. Project overview",
        "",
        "Projekt składa się z backendu Python/FastAPI "
        "oraz frontendu Next.js/TypeScript.",
        "",
        "## 2. Directory tree",
        "",
        "```text",
        tree,
        "```",
        "",
        "## 3. Architecture diagram",
        "",
        build_mermaid(),
        "",
        "## 4. Included files",
        "",
    ]

    for file in files:
        lines.append(f"- `{file.relative_to(ROOT).as_posix()}`")

    lines += [
        "",
        "## 5. Export summary",
        "",
        f"- Files discovered: {len(files)}",
        f"- Files included in code export: {included}",
        f"- Files skipped: {len(skipped)}",
        "",
        "## 6. Skipped files",
        "",
    ]

    if skipped:
        for path, reason in skipped:
            lines.append(f"- `{path.as_posix()}` — {reason}")
    else:
        lines.append("No skipped files.")

    STRUCTURE_OUTPUT.write_text(
        "\n".join(lines),
        encoding="utf-8"
    )


def main():
    print("\nPreparing Gemini project export...\n")

    files = collect_files()

    included, skipped = create_code_file(files)

    create_structure_file(files, included, skipped)

    print("\nExport completed!")
    print(f"\nProject files discovered: {len(files)}")
    print(f"Files included: {included}")
    print(f"Files skipped: {len(skipped)}")

    print("\nGenerated files:")
    print(CODE_OUTPUT)
    print(STRUCTURE_OUTPUT)

    print("\nSkipped files:")
    for path, reason in skipped:
        print(f"  - {path}: {reason}")

    print("\nDone!")


if __name__ == "__main__":
    main()