"""Build the SafeFlow offline x64 installer on Windows using Python 3.11+."""

import argparse
import concurrent.futures
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from verify import app_files, digest, verify

ROOT = Path(os.environ.get("SAFEFLOW_BUILD_SOURCE", Path(__file__).resolve().parents[2])).resolve(strict=True)
HERE = ROOT / "packaging/windows"
BUILD = ROOT / ".local/desktop-beta1/build"
CACHE = BUILD / "downloads"


def run(*args, **kwargs):
    subprocess.run([str(x) for x in args], check=True, **kwargs)


def downloads(lock, target):
    def fetch(line):
        expected, url, *alias = line.split()
        name = alias[0] if alias else url.rsplit("/", 1)[1]
        path = target / name
        if not path.exists():
            with tempfile.NamedTemporaryFile(dir=target, delete=False) as temp:
                with urllib.request.urlopen(url, timeout=180) as source:
                    shutil.copyfileobj(source, temp)
            if digest(Path(temp.name)) != expected:
                raise ValueError(f"Download checksum differs: {name}")
            os.replace(temp.name, path)
        if digest(path) != expected:
            raise ValueError(f"Cached checksum differs: {name}")
        return path

    target.mkdir(parents=True, exist_ok=True)
    lines = [line for line in (HERE / lock).read_text().splitlines() if line and not line.startswith("#")]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        return list(pool.map(fetch, lines))


def unpack(archive, target, select):
    with zipfile.ZipFile(archive) as source:
        for info in source.infolist():
            if info.is_dir():
                continue
            name = select(info.filename)
            if name is None:
                continue
            dest = target / name
            if not dest.resolve().is_relative_to(target.resolve()):
                raise ValueError(f"Archive member outside payload: {name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with source.open(info) as inp, dest.open("wb") as out:
                shutil.copyfileobj(inp, out)


def wheel_file(name):
    parts = name.split("/")
    if any(part.endswith(".data") for part in parts):
        raise ValueError(f"Wheel requires an explicit installation mapping: {name}")
    if "tests" in parts or name.endswith((".pdb", ".map", ".pyc", ".pyo")):
        return None
    return name


def postgres_file(name):
    prefix = "pgsql/"
    if not name.startswith(prefix):
        return None
    rel = name[len(prefix):]
    if rel.startswith("share/"):
        return "postgres/" + rel
    if rel.startswith("lib/") and rel.endswith(".dll"):
        return "postgres/" + rel
    if rel.startswith("bin/"):
        tools = {"postgres.exe", "initdb.exe", "pg_ctl.exe", "pg_controldata.exe",
                 "pg_dump.exe", "pg_restore.exe", "pg_isready.exe", "psql.exe", "createdb.exe"}
        filename = rel.split("/")[-1]
        if filename in tools or (filename.endswith(".dll") and not filename.startswith(("wx", "testplug"))):
            return "postgres/" + rel
    return {"server_license.txt": "licenses/postgresql.txt",
            "commandlinetools_3rd_party_licenses.txt": "licenses/postgresql-libraries.txt"}.get(rel)


def vendor_runtime(stage, archives, wheels):
    python = stage / "python"
    embedded, postgres, _, _, terms = archives
    unpack(embedded, python, lambda n: n)
    shutil.copyfile(HERE / "embedded_site.py", python / "sitecustomize.py")
    (python / "python314._pth").write_text("python314.zip\n.\n../app\nLib/site-packages\nimport site\n", encoding="ascii")
    for wheel in wheels:
        unpack(wheel, python / "Lib/site-packages", wheel_file)
    unpack(postgres, stage, postgres_file)

    # Keep the original CPython and scikit-learn redistributable bytes. PostgreSQL
    # and the Python extensions resolve imports next to their respective executable.
    pg_bin = stage / "postgres/bin"
    for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copyfile(python / name, pg_bin / name)
    sklearn_libs = python / "Lib/site-packages/sklearn/.libs"
    for name in ("msvcp140.dll", "vcomp140.dll"):
        shutil.copyfile(sklearn_libs / name, python / name)
    shutil.copyfile(sklearn_libs / "msvcp140.dll", pg_bin / "msvcp140.dll")

    with zipfile.ZipFile(terms) as doc:
        tree = ET.fromstring(doc.read("word/document.xml"))
    paragraphs = ["".join(t.text or "" for t in p.findall(".//{*}t")) for p in tree.findall(".//{*}p")]
    if not any("MICROSOFT SOFTWARE LICENSE TERMS" in p.upper() for p in paragraphs):
        raise ValueError("Microsoft license text missing")
    (stage / "licenses/Visual-Cpp.txt").write_text("\n\n".join(paragraphs), encoding="utf-8")


def installer_license(stage):
    python_license = (stage / "python/LICENSE.txt").read_text(encoding="utf-8")
    start = python_license.index("Additional Conditions for this Windows binary build")
    end = python_license.index("file, or by other licenses as marked.", start)
    conditions = python_license[start:end + len("file, or by other licenses as marked.")]
    parts = [
        "SafeFlow is licensed under the Apache License, Version 2.0. "
        "The Microsoft terms below apply to the Microsoft Distributable Code included with this Windows edition.",
        conditions,
        (stage / "licenses/Visual-Cpp.txt").read_text(encoding="utf-8"),
        "SafeFlow - Apache License, Version 2.0",
        (stage / "LICENSE").read_text(encoding="utf-8"),
    ]
    (stage / "licenses/Windows-distribution.txt").write_text("\n\n".join(parts), encoding="utf-8-sig")


def frontend(stage, work, node_zip):
    unpack(node_zip, work, lambda n: n)
    node = work / node_zip.stem
    # The build runs in an isolated tree and uses npm's verified lockfile.
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--", "design/phase1"],
        cwd=ROOT,
    ).decode("utf-8").split("\0")
    for name in filter(None, tracked):
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    ui = work / "design/phase1/components"
    env = dict(os.environ, PATH=str(node) + os.pathsep + os.environ["PATH"])
    run(node / "node.exe", node / "node_modules/npm/bin/npm-cli.js", "ci",
        "--ignore-scripts", "--prefer-offline", "--no-audit", "--no-fund", cwd=ui, env=env)
    run(node / "node.exe", "node_modules/typescript/bin/tsc", "-b", cwd=ui, env=env)
    # Use the normal Vite plugins, but emit only the actual workspace entry.
    script = """import {build,loadConfigFromFile} from 'vite';
const {config}=await loadConfigFromFile({command:'build',mode:'production'});
await build({...config,configFile:false,build:{...config.build,license:true,sourcemap:false,
  rollupOptions:{input:'index.html'}}});"""
    run(node / "node.exe", "--input-type=module", "-e", script, cwd=ui, env=env)
    dist = ui / "dist"
    web = stage / "app/web"
    web.mkdir(parents=True)
    shutil.copyfile(dist / "index.html", web / "index.html")
    shutil.copytree(dist / "assets", web / "assets")
    shutil.copyfile(dist / ".vite/license.md", stage / "licenses/frontend.md")


def application(stage):
    app = stage / "app"
    for name in app_files(HERE / "app-files.txt"):
        source = (ROOT / name).resolve(strict=True)
        if not source.is_relative_to(ROOT):
            raise ValueError(f"Application input outside the repository: {name}")
        dest = app / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, stage / name)
    for name, output in (
        ("licenses/Lucide.txt", "Lucide.txt"),
        ("design/phase1/workspace/assets/OFL-Inter.txt", "Inter.txt"),
        ("design/phase1/components/SHADCN-LICENSE.md", "shadcn.md"),
    ):
        shutil.copyfile(ROOT / name, stage / "licenses" / output)
    for name in ("sources.lock", "wheels.lock", "corresponding-sources.lock", "SOURCES.md"):
        shutil.copyfile(HERE / name, stage / "licenses" / name)
    shutil.copyfile(HERE / "VERSION", app / "VERSION")


def compiler(stage, work, csc, version, file_version):
    flags = [csc, "/nologo", "/platform:x64", "/codepage:65001", "/optimize+", "/debug-",
             "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll"]
    test = work / "LauncherChecks.exe"
    run(*flags, "/target:exe", "/main:LauncherChecks", f"/out:{test}",
        HERE / "Launcher.cs", ROOT / "tests/desktop/LauncherChecks.cs")
    run(test)
    metadata = work / "version.cs"
    metadata.write_text(
        "using System.Reflection;\n"
        f'[assembly: AssemblyVersion("{file_version}")]\n'
        f'[assembly: AssemblyFileVersion("{file_version}")]\n'
        f'[assembly: AssemblyInformationalVersion("{version}")]\n', encoding="utf-8")
    run(*flags, "/target:winexe", f"/win32icon:{HERE / 'SafeFlow.ico'}",
        f"/out:{stage / 'SafeFlow.exe'}", HERE / "Launcher.cs", metadata)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csc", type=Path, default=Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    args = parser.parse_args()
    version = (HERE / "VERSION").read_text(encoding="ascii").strip()
    match = re.fullmatch(r"(\d+\.\d+\.\d+)-beta\.(\d+)", version)
    if not match:
        raise ValueError("Expected major.minor.patch-beta.N")
    file_version = ".".join(match.groups())
    archives = downloads("sources.lock", CACHE)
    wheels = downloads("wheels.lock", CACHE / "wheels")
    work = Path(tempfile.mkdtemp(prefix="run-", dir=BUILD))
    stage = work / "stage"
    stage.mkdir()
    print(f"Building in {work}", flush=True)
    vendor_runtime(stage, archives, wheels)
    frontend(stage, work, archives[3])
    application(stage)
    installer_license(stage)
    compiler(stage, work, args.csc, version, file_version)
    inno = work / "inno"
    run(archives[2], "/VERYSILENT", "/CURRENTUSER", "/NOICONS", "/SP-",
        "/SUPPRESSMSGBOXES", "/NORESTART", "/PORTABLE=1", f"/DIR={inno}")
    shutil.copyfile(inno / "license.txt", stage / "licenses/InnoSetup.txt")
    verify(stage, ROOT)
    env = dict(os.environ, PATH=str(Path(os.environ["SystemRoot"]) / "System32"),
               DJANGO_SETTINGS_MODULE="desktop.settings", SAFEFLOW_DESKTOP_DATA=str(work / "smoke-data"),
               SAFEFLOW_SECRET_KEY=secrets.token_urlsafe(64))
    run(stage / "python/python.exe", "-B", HERE / "smoke.py", cwd=stage / "app",
        env=dict(env, SAFEFLOW_FINANCIAL_DEPLOYMENT="artifacts/financial-policy/b179/deployment.json"))
    for name in ("postgres", "initdb", "pg_ctl", "pg_dump", "pg_restore", "pg_controldata"):
        run(stage / "postgres/bin" / (name + ".exe"), "--version")
    with (work / "payload.sha256").open("w", encoding="ascii", newline="\n") as out:
        for path in sorted(p for p in stage.rglob("*") if p.is_file()):
            out.write(f"{digest(path)}  {path.relative_to(stage).as_posix()}\n")
    run(inno / "ISCC.exe", "/Qp", f"/O{work}", f"/DStage={stage}", f"/DRelease={version}",
        f"/DFileVersion={file_version}", HERE / "SafeFlow.iss")
    product = "SafeFlow-Setup-x64.exe"
    corresponding = downloads("corresponding-sources.lock", CACHE / "corresponding")
    source_zip = "SafeFlow-third-party-sources.zip"
    with zipfile.ZipFile(work / source_zip, "w") as archive:
        for path in [*corresponding, HERE / "corresponding-sources.lock", HERE / "SOURCES.md"]:
            archive.write(path, path.name)
    os.replace(work / source_zip, BUILD / source_zip)
    (BUILD / (source_zip + ".sha256")).write_text(f"{digest(BUILD / source_zip)}  {source_zip}\n", encoding="ascii")
    os.replace(work / product, BUILD / product)
    shutil.copyfile(work / "payload.sha256", BUILD / "payload.sha256")
    checksum = f"{digest(BUILD / product)}  {product}\n"
    (BUILD / (product + ".sha256")).write_text(checksum, encoding="ascii")
    print(checksum, end="")


if __name__ == "__main__":
    main()
