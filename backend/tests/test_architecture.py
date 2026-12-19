"""Architecture rules from CLAUDE.md, checked on the source code.

`app/ai/` and `app/preprocessing/` hold plain Python logic that the API, the
background worker and the evaluation runner all use. They must not import
FastAPI or the API layer.
"""

import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / "app"
FORBIDDEN = ("fastapi", "starlette", "app.api")


def imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


@pytest.mark.parametrize("package", ["agents", "ai", "guardrails", "preprocessing"])
def test_plain_python_packages_do_not_import_the_web_layer(package):
    files = sorted((APP / package).rglob("*.py"))
    assert files, f"app/{package} has no Python files"

    offenders = [
        f"{path.relative_to(APP)} imports {module}"
        for path in files
        for module in imported_modules(path)
        if any(module == name or module.startswith(name + ".") for name in FORBIDDEN)
    ]

    assert offenders == []
