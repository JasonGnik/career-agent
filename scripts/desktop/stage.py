"""Stage a relocatable, production-only Python runtime and the static web build."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / "desktop/stage"
WINDOWS = os.name == "nt"
EXECUTABLE = Path("python.exe" if WINDOWS else "bin/python3.12")
PACKAGES = Path("Lib/site-packages" if WINDOWS else "lib/python3.12/site-packages")
GOOGLE_SERVICES = {"gmail.v1.json", "drive.v3.json", "docs.v1.json"}


def exclude_packages(directory, files):
    if Path(directory).parts[-2:] == ("playwright", "driver"):
        return {"node", "node.exe"}
    if Path(directory).parts[-3:] == ("googleapiclient", "discovery_cache", "documents"):
        return set(files) - GOOGLE_SERVICES
    return {"__pycache__", "uv_cache.json", "direct_url.json"}


def stage_python(target, scratch):
    env = scratch / "venv"
    subprocess.run(
        ["uv", "sync", "--managed-python", "--python", "3.12", "--locked", "--no-dev",
         "--no-editable", "--refresh-package", "career-agent", "--link-mode", "copy"],
        cwd=ROOT / "backend", env={**os.environ, "UV_PROJECT_ENVIRONMENT": str(env)}, check=True,
    )
    interpreter = env / ("Scripts/python.exe" if WINDOWS else "bin/python")
    base = Path(subprocess.check_output(
        [interpreter, "-I", "-c", "import sys; print(sys.base_prefix)"], text=True,
    ).strip())
    shutil.copytree(base, target, symlinks=True, ignore=shutil.ignore_patterns(
        "site-packages", "__pycache__", "include", "libs", "share", "bin", "Scripts",
        "ensurepip", "idlelib", "tkinter", "_tkinter.*", "libtcl*", "tk9*", "tcl9*", "itcl*", "thread3*", "pkgconfig",
    ))
    if not WINDOWS:
        (target / "bin").mkdir()
        shutil.copy2(base / EXECUTABLE, target / EXECUTABLE)
        for config in (target / PACKAGES.parent).glob("_sysconfigdata_*.py"):
            config.write_text(config.read_text().replace(str(base), "/usr/local"))

    packages = target / PACKAGES
    shutil.copytree(env / PACKAGES, packages, ignore=exclude_packages)
    data_root = (packages / "career_agent/config.py").parents[3]
    shutil.copytree(ROOT / "agents", data_root / "agents")
    rubrics = data_root / "evals/rubrics"
    rubrics.mkdir(parents=True)
    for path in (ROOT / "evals/rubrics").glob("*.yaml"):
        shutil.copy2(path, rubrics)

    subprocess.run(
        [target / EXECUTABLE, "-I", "-B", "-X", "utf8", "-c",
         "import career_agent.api, career_agent.worker, playwright, uvicorn; "
         "from career_agent.rubrics.catalog import definitions; definitions('posting')"],
        cwd=scratch, env={**os.environ, "CAREER_DATA_DIR": str(scratch / "data")}, check=True,
    )


def main():
    web = ROOT / "web/out"
    if not (web / "index.html").is_file():
        raise SystemExit("Build web/ with NEXT_PUBLIC_CAREER_DESKTOP=1 first.")
    STAGE.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        runtime = scratch / "python"
        stage_python(runtime, scratch)
        if STAGE.exists():
            shutil.rmtree(STAGE)
        STAGE.mkdir()
        shutil.move(runtime, STAGE / "python")
        shutil.copytree(web, STAGE / "web")
        shutil.copy2(ROOT / "NOTICE", STAGE)
    print("Staged", STAGE)


if __name__ == "__main__":
    main()
