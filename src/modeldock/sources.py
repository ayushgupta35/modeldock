from __future__ import annotations

import hashlib
import shutil
import urllib.parse
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .errors import ModelDockError


@dataclass(frozen=True)
class ModelSource:
    kind: str
    value: str

    @classmethod
    def parse(cls, raw: str) -> "ModelSource":
        if ":" not in raw:
            raise ModelDockError("model source must use ollama:<tag> or hf:<owner/repo>")
        kind, value = raw.split(":", 1)
        kind = kind.lower().strip()
        value = value.strip()
        if kind not in {"ollama", "hf"} or not value or ".." in value:
            raise ModelDockError("invalid model source; use ollama:<tag> or hf:<owner/repo>")
        if kind == "ollama" and any(char.isspace() for char in value):
            raise ModelDockError("Ollama tags cannot contain whitespace")
        if kind == "hf" and "/" not in value:
            raise ModelDockError("Hugging Face source must include owner/repo")
        return cls(kind, value)


@dataclass(frozen=True)
class ResourceFit:
    bytes: int
    free_disk: int
    available_memory: int
    fits: bool
    reason: str


def resource_fit(size: int, destination: Path) -> ResourceFit:
    disk = shutil.disk_usage(destination.parent if destination.parent.exists() else Path.cwd())
    available_memory = 0
    try:
        import resource

        available_memory = max(0, resource.getrlimit(resource.RLIMIT_AS)[0])
    except (ImportError, ValueError):
        pass
    if size <= 0:
        return ResourceFit(size, disk.free, available_memory, False, "artifact size is unknown")
    if size > int(disk.free * 0.8):
        return ResourceFit(size, disk.free, available_memory, False, "artifact would consume most free disk")
    return ResourceFit(size, disk.free, available_memory, True, "disk headroom is sufficient")


def hf_resolve_url(repo: str, filename: str, revision: str = "main") -> str:
    if not filename or filename.startswith("/") or ".." in Path(filename).parts:
        raise ModelDockError("Hugging Face filename must be a relative file path")
    encoded_repo = "/".join(urllib.parse.quote(part, safe="") for part in repo.split("/"))
    encoded_file = "/".join(urllib.parse.quote(part, safe="") for part in filename.split("/"))
    return f"https://huggingface.co/{encoded_repo}/resolve/{urllib.parse.quote(revision, safe='')}/{encoded_file}?download=true"


def download_hf(repo: str, filename: str, destination: Path, revision: str = "main") -> tuple[Path, int, str]:
    url = hf_resolve_url(repo, filename, revision)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            size = int(response.headers.get("Content-Length", "0"))
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise ModelDockError("could not inspect the requested Hugging Face artifact") from exc
    fit = resource_fit(size, destination)
    if not fit.fits:
        raise ModelDockError(f"refusing Hugging Face download: {fit.reason}")
    temporary = destination.with_suffix(destination.suffix + ".part")
    digest = hashlib.sha256()
    total = 0
    try:
        with urllib.request.urlopen(urllib.request.Request(url), timeout=60) as response, temporary.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
                digest.update(chunk)
                total += len(chunk)
        temporary.replace(destination)
    except (OSError, urllib.error.URLError) as exc:
        temporary.unlink(missing_ok=True)
        raise ModelDockError("Hugging Face download failed; partial artifact was removed") from exc
    return destination, total, digest.hexdigest()
