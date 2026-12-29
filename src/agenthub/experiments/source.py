"""Pinned public xRouteBench files. Only prepare can access the network."""

from hashlib import file_digest
from pathlib import Path
from shutil import copyfileobj
from urllib.request import urlopen

REVISION = "ea4b6e1b29d9a734f55f0a637baf326bad6aa681"
BASE = f"https://huggingface.co/datasets/ulab-ai/xRouteBench/resolve/{REVISION}/llmrouter_generic"
SHA256 = {
    "train": "6ae53d6b619396271e345a242bd32c253fc9796a45a75d3c122ad74843f8a7ef",
    "test": "cc7f33f03298c734c1f4b3c380d8d9b84dc8723eb0d08f850de033d2645778f4",
}


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def ensure_files(folder: Path, *, offline: bool) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for split, expected in SHA256.items():
        path = folder / f"{split}.parquet"
        if path.exists():
            if checksum(path) != expected:
                raise ValueError(f"Checksum mismatch in {path}. Move it aside before fetching again.")
            continue
        if offline:
            raise FileNotFoundError(f"{path} missing. Run prepare without --offline once.")
        partial = path.with_suffix(".partial")
        try:
            with urlopen(f"{BASE}/{path.name}", timeout=120) as response, partial.open("wb") as out:
                copyfileobj(response, out)
            if checksum(partial) != expected:
                raise ValueError(f"Unexpected checksum for {path.name}")
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
