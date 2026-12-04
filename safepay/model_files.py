"""Restore the two FIH26 model files from a Render Secret File.

The .joblib models are not in git. On Render they are supplied as one text Secret File,
fih26_models.txt (made by scripts/make_render_secrets.py): each line is

    <file name> <sha256 of the original bytes> <base64 of the xz-compressed bytes>

Render puts Secret Files in /etc/secrets/ and, for native services, also in the service's
root directory. At start-up, any model missing from models/ is decoded from that file, checked
against config.MODEL_SHA256 (the fingerprint must match exactly) and written to models/. Nothing
happens when the models are already present (local runs and tests).
"""
from __future__ import annotations

import base64
import hashlib
import logging
import lzma
import os
from pathlib import Path

import config

log = logging.getLogger("safepay.model_files")
SECRET_NAME = "fih26_models.txt"


def _secret_file() -> Path | None:
    env = os.environ.get("SAFEPAY_MODELS_SECRET")
    for p in ([Path(env)] if env else []) + [Path("/etc/secrets") / SECRET_NAME, config.BASE_DIR / SECRET_NAME]:
        if p.is_file():
            return p
    return None


def encode(path: Path) -> str:
    raw = path.read_bytes()
    packed = base64.b64encode(lzma.compress(raw, preset=9 | lzma.PRESET_EXTREME)).decode("ascii")
    return f"{path.name} {hashlib.sha256(raw).hexdigest()} {packed}"


def restore() -> list[str]:
    """Write any missing model from the Secret File. Returns the names written."""
    targets = {config.MULE_MODEL_PATH.name: config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH.name: config.FRAUD_MODEL_PATH}
    missing = {n: p for n, p in targets.items() if not p.exists()}
    if not missing:
        return []
    src = _secret_file()
    if src is None:
        log.warning("models missing and no %s secret file found: %s", SECRET_NAME, sorted(missing))
        return []
    written = []
    for line in src.read_text(encoding="ascii").splitlines():
        parts = line.split()
        if len(parts) != 3 or parts[0] not in missing:
            continue
        name, sha, packed = parts
        raw = lzma.decompress(base64.b64decode(packed))
        digest = hashlib.sha256(raw).hexdigest()
        if digest != sha or digest != config.MODEL_SHA256.get(name):
            log.error("%s from %s failed its SHA-256 check; not written", name, src)
            continue
        dest = missing[name]
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(dest)
        written.append(name)
        log.info("restored %s from %s", name, src)
    return written
