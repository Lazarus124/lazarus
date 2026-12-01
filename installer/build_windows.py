"""Genera el instalador NSIS en Windows reutilizando un runtime autocontenido verificado.

No usa el Python del sistema como runtime de la aplicación ni incluye datos del usuario.
Uso: python installer/build_windows.py --runtime-dir RUTA --makensis RUTA
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_ITEMS = ("app.py", "launcher.py", "config.toml", "README.md", "lazarus", "views", "data", ".streamlit", "static")


def include_file(path: Path) -> bool:
    return (not any(p in {"__pycache__", "tests", ".pytest_cache", ".git"} for p in path.parts)
            and path.suffix.lower() not in {".pyc", ".pdb", ".db", ".log"} and path.name != ".env")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-dir", required=True, type=Path)
    parser.add_argument("--makensis", required=True, type=Path)
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Este build requiere Windows; desde Linux usa installer/build.sh.")
    runtime, makensis = args.runtime_dir.resolve(strict=True), args.makensis.resolve(strict=True)
    python = runtime / "python.exe"
    if not python.is_file() or not (runtime / "pythonw.exe").is_file():
        parser.error("El runtime debe incluir python.exe y pythonw.exe.")
    # Comprueba las dependencias de producción antes de comprimir el runtime.
    check = (
        "import sys,struct,importlib.metadata; from packaging.requirements import Requirement; "
        "from pathlib import Path; assert sys.version_info >= (3,10) and struct.calcsize('P') == 8; "
        "requirements=[Requirement(line) for line in Path(sys.argv[1]).read_text().splitlines() "
        "if line.strip() and not line.startswith('#')]; "
        "[None if importlib.metadata.version(r.name) in r.specifier else "
        "sys.exit('Dependencia incompatible: '+str(r)) for r in requirements "
        "if r.name != 'pytest' and (r.marker is None or r.marker.evaluate())]; "
        "import streamlit,firecrawl,pdfplumber,docx,pandas,altair,httpx,dotenv; "
        "print('Runtime verificado:',sys.version.split()[0],flush=True)"
    )
    subprocess.run([str(python), "-I", "-c", check, str(ROOT / "requirements.txt")], check=True)
    version = re.search(r'__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"',
                        (ROOT / "lazarus" / "__init__.py").read_text(encoding="utf-8")).group(1)
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    output = dist / f"Lazarus-Setup-{version}.exe"
    if output.exists():
        raise FileExistsError(f"El instalador ya existe; no se reemplaza: {output}")
    with tempfile.TemporaryDirectory(prefix="lazarus-build-", dir=dist) as workdir:
        work = Path(workdir)
        payload = work / "payload.zip"
        print("Comprimiendo el runtime y la aplicación...", flush=True)
        with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(runtime.rglob("*")):
                relative = path.relative_to(runtime)
                if path.is_file() and include_file(relative):
                    archive.write(path, (Path("python") / relative).as_posix())
            for name in APP_ITEMS:
                source = ROOT / name
                paths = [source] if source.is_file() else sorted(source.rglob("*"))
                if not source.exists():
                    raise FileNotFoundError(source)
                for path in paths:
                    relative = path.relative_to(ROOT)
                    if path.is_file() and include_file(relative):
                        archive.write(path, (Path("app") / relative).as_posix())
        with zipfile.ZipFile(payload) as archive:
            if bad := archive.testzip():
                raise ValueError(f"Archivo corrupto dentro del payload: {bad}")
            required = {"python/python.exe", "python/pythonw.exe", "app/app.py", "app/launcher.py",
                        "app/views/1_CV.py", "app/views/2_Buscar.py", "app/lazarus/search_filters.py"}
            if not required <= set(archive.namelist()) or not any(n.startswith("app/static/fonts/") for n in archive.namelist()):
                raise ValueError("Faltan archivos necesarios de Lazarus en el payload.")
            for name in archive.namelist():
                if name.startswith("app/"):
                    archive.extract(name, work / "qa")
        qa = work / "qa"
        smoke = (
            "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]); "
            "from lazarus import __version__,config,ui; from lazarus.services import Lazarus; "
            "from lazarus.search_filters import location_matches; "
            "app=Lazarus(config.load(data_dir=Path(sys.argv[2]))); "
            "assert __version__ == sys.argv[3]; "
            "assert location_matches(['CABA'],None,'Capital Federal'); "
            "assert any(d['kind']=='agency' for d in app.list_domains()); app.db.close(); "
            "print('Aplicación empaquetada verificada:',__version__,flush=True)"
        )
        subprocess.run([str(python), "-I", "-c", smoke, str(qa / "app"), str(qa / "data"), version], check=True)
        temporary_output = work / output.name
        subprocess.run([str(makensis), "/V2", f"/DVERSION={version}", f"/DPAYLOAD={payload}",
                        f"/DOUTFILE={temporary_output}", "lazarus.nsi"], cwd=ROOT / "installer", check=True)
        with temporary_output.open("rb") as executable:
            if executable.read(2) != b"MZ":
                raise ValueError("NSIS no generó un ejecutable de Windows.")
        temporary_output.rename(output)
    with output.open("rb") as executable:
        digest = hashlib.sha256()
        for chunk in iter(lambda: executable.read(1024 * 1024), b""):
            digest.update(chunk)
    output.with_suffix(".exe.sha256").write_text(f"{digest.hexdigest()}  {output.name}\n", encoding="ascii")
    print(f"Instalador sin firma: {output} ({output.stat().st_size / 1024**2:.1f} MiB)", flush=True)


if __name__ == "__main__":
    main()
