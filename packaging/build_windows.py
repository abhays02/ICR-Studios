"""Build an allowlisted one-folder Windows bundle, never a workspace snapshot."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
# Brand icon: generated once from packaging/nayen-mark.svg (conversion steps are
# documented in that file's header). Never commit unverified binary blobs, so
# the .ico is optional and picked up automatically when present.
ICON = ROOT / "packaging/nayen.ico"
sys.path.insert(0, str(ROOT))
from backend.app.paddle_ocr import FILES, MODEL_ID, REVISION


def model_resources():
    directory = ROOT / "var/windows-model"
    directory.mkdir(parents=True, exist_ok=True)
    upstream = f"https://huggingface.co/{MODEL_ID}/resolve/{REVISION}"
    assets = {name: (f"{upstream}/{name}", digest) for name, digest in FILES.items()}
    assets["README.md"] = (f"{upstream}/README.md",
                           "e83dd03e515a2d064eaba8ec82248f21dbf6a0813550bafe4c70ee2f6e8fdf2a")
    assets["LICENSE.txt"] = ("https://www.apache.org/licenses/LICENSE-2.0.txt",
                             "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30")
    for name, (url, digest) in assets.items():
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            with urlopen(url, timeout=60) as response:
                data = response.read(8 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise SystemExit(f"Unexpected PP-OCRv6 release file: {name}")
            path.write_bytes(data)
        yield path, "models/paddle-ocr"


def resource_files():
    files = [(ROOT / "packaging/windows.yaml", "config")]
    for directory, patterns in (
        ("data/templates", ("*.json",)),
        ("data/schemas", ("*.json",)),
        ("data/samples", ("manifest.json", "*.png", "*.ground_truth.json", "LICENSE-CC0.txt")),
        ("studio/dist", ("**/*",)),
    ):
        for pattern in patterns:
            files.extend((path, str(path.parent.relative_to(ROOT)))
                         for path in sorted((ROOT / directory).glob(pattern)) if path.is_file())
    return files


def main():
    if sys.platform != "win32":
        raise SystemExit("Build on Windows; cross-compilation is not supported")
    if not (ROOT / "studio/dist/index.html").is_file():
        raise SystemExit("Build the offline Studio first")
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
        "--name", "ICR-Studio", "--noupx", "--console", "--paths", str(ROOT),
        "--distpath", str(ROOT / "dist"), "--workpath", str(ROOT / "var/windows-build"),
        "--specpath", str(ROOT / "var/windows-spec"),
        "--hidden-import", "uvicorn.logging", "--hidden-import", "uvicorn.loops.asyncio",
        "--hidden-import", "uvicorn.protocols.http.h11_impl",
        "--hidden-import", "uvicorn.lifespan.on",
        "--hidden-import", "sqlalchemy.dialects.sqlite",
        "--collect-all", "pypdfium2", "--collect-all", "pypdfium2_raw",
        "--copy-metadata", "onnxruntime",
        "--copy-metadata", "Pillow", "--copy-metadata", "pypdfium2",
        "--exclude-module", "torch", "--exclude-module", "transformers",
        "--exclude-module", "pytest", "--exclude-module", "tkinter",
    ]
    if ICON.is_file():
        command.extend(("--icon", str(ICON)))
    for source, destination in [*resource_files(), *model_resources()]:
        command.extend(("--add-data", f"{source}{os.pathsep}{destination}"))
    command.append(str(ROOT / "packaging/windows_entry.py"))
    subprocess.run(command, cwd=ROOT, check=True)
    bundle = ROOT / "dist/ICR-Studio"
    for source, name in (("RUN-STUDIO.cmd", "RUN-STUDIO.cmd"), ("WINDOWS-README.txt", "README.txt")):
        shutil.copyfile(ROOT / "packaging" / source, bundle / name)
    files = sorted(path for path in bundle.rglob("*") if path.is_file())
    forbidden = {"web_demo", ".git", "var", ".env", "windows-secrets.json", "secrets.env",
                 "icr.sqlite3", "torch", "transformers"}
    for path in files:
        relative = path.relative_to(bundle)
        unexpected_onnx = path.suffix == ".onnx" and relative.as_posix() != "_internal/models/paddle-ocr/inference.onnx"
        if forbidden.intersection(relative.parts) or path.suffix in {".safetensors", ".pt", ".pth"} or unexpected_onnx:
            raise SystemExit("Forbidden workspace, model or secret artifact in bundle")
    manifest = {"format": 1,
                "brand": "NAYEN v1 Studio — ICR Studios (Indra perception + Laya decisions)",
                "purpose": "Unsigned Windows offline CPU OCR and manual review preview",
                "files": {path.relative_to(bundle).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                          for path in files}}
    (bundle / "bundle-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
