"""Stage a minimal Vercel source bundle outside the checkout. Never copy .env or Git metadata."""
from pathlib import Path
from shutil import copy2
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parents[2]


def package():
    ui = ROOT / "frontend" / "dist"
    if not (ui / "index.html").is_file():
        raise SystemExit("Run npm run build --prefix frontend first")
    target = Path(mkdtemp(prefix="twiggy-genie-"))
    for name in ("main.py", "vercel.json"):
        copy2(ROOT / "deployment" / name, target / name)
    (target / ".python-version").write_text("3.14\n", encoding="ascii")
    copy2(ROOT / "backend" / "requirements.txt", target)
    for folder, dest, allowed in (
        (ROOT / "backend" / "app", "twiggy", {".py"}),
        (ui, "public", {".html", ".js", ".css", ".svg", ".woff2"}),
    ):
        for src in folder.rglob("*"):
            if src.is_file() and src.suffix in allowed and not src.is_symlink():
                path = target / dest / src.relative_to(folder)
                path.parent.mkdir(parents=True, exist_ok=True)
                copy2(src, path)
    return target


if __name__ == "__main__":
    print(package())
