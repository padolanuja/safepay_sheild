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
import re
from pathlib import Path

import config

log = logging.getLogger("safepay.model_files")
SECRET_NAME = "fih26_models.txt"


# What happened at start-up, for /api/health (no file contents, only names and reasons).
STATUS: dict = {"secret_file": None, "searched": [], "restored": [], "errors": []}


def _candidates() -> list[Path]:
    env = os.environ.get("SAFEPAY_MODELS_SECRET")
    return ([Path(env)] if env else []) + [Path("/etc/secrets") / SECRET_NAME, config.BASE_DIR / SECRET_NAME]


SECRETS_DIR = Path("/etc/secrets")


def _secret_file() -> Path | None:
    """The named file first; otherwise any secret file that holds the models (a slightly different name,
    e.g. without .txt or with a trailing space, still works)."""
    for p in _candidates():
        if p.is_file():
            return p
    try:
        others = sorted(x for x in SECRETS_DIR.rglob("*") if x.is_file() and x.stat().st_size < 2_000_000)
    except OSError:
        return None
    for x in others:
        try:
            if parse(x.read_text(encoding="utf-8", errors="replace")):
                return x
        except OSError:
            continue
    return None


def secret_names() -> list[str]:
    """File names (never contents) in Render's secret-files folder, for /api/health."""
    try:
        return sorted(f"{x.relative_to(SECRETS_DIR)} ({'dir' if x.is_dir() else f'{x.stat().st_size} bytes'})"
                      for x in SECRETS_DIR.rglob("*"))
    except OSError:
        return []


def encode(path: Path) -> str:
    raw = path.read_bytes()
    packed = base64.b64encode(lzma.compress(raw, preset=9 | lzma.PRESET_EXTREME)).decode("ascii")
    return f"{path.name} {hashlib.sha256(raw).hexdigest()} {packed}"


def parse(text: str) -> dict[str, tuple[str, str]]:
    """{file name: (sha256, base64)}. Tolerant of pasted text: all whitespace is dropped first (a web form
    may wrap long lines, add CRLF, a BOM or blank lines), then the text is split on the known file names,
    which can't occur inside base64 (it has no "_" or ".")."""
    s = re.sub(r"\s+", "", text.replace("\ufeff", ""))
    found = sorted((s.find(n), n) for n in config.MODEL_SHA256 if s.find(n) >= 0)
    out = {}
    for i, (pos, name) in enumerate(found):
        end = found[i + 1][0] if i + 1 < len(found) else len(s)
        body = s[pos + len(name):end]
        out[name] = (body[:64].lower(), body[64:])
    return out


def restore() -> list[str]:
    """Write any missing model from the Secret File. Returns the names written."""
    targets = {config.MULE_MODEL_PATH.name: config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH.name: config.FRAUD_MODEL_PATH}
    missing = {n: p for n, p in targets.items() if not p.exists()}
    STATUS.update(secret_file=None, searched=[str(p) for p in _candidates()], restored=[], errors=[])
    if not missing:
        return []
    src = _secret_file()
    if src is None:
        STATUS["errors"].append(f"no {SECRET_NAME} found; files in {SECRETS_DIR}: {secret_names() or 'none'}")
        log.warning("models missing and no %s secret file found: %s", SECRET_NAME, sorted(missing))
        return []
    STATUS["secret_file"] = str(src)
    try:
        records = parse(src.read_text(encoding="utf-8", errors="replace"))
    except OSError as e:
        STATUS["errors"].append(f"cannot read {src}: {e}")
        return []
    written = []
    for name, dest in missing.items():
        if name not in records:
            STATUS["errors"].append(f"{name}: not in {SECRET_NAME}")
            continue
        sha, packed = records[name]
        try:
            raw = lzma.decompress(base64.b64decode(packed, validate=False))
        except Exception as e:               # truncated or damaged paste
            STATUS["errors"].append(f"{name}: cannot decode ({type(e).__name__}; {len(packed):,} base64 characters)")
            continue
        digest = hashlib.sha256(raw).hexdigest()
        if digest != sha or digest != config.MODEL_SHA256.get(name):
            STATUS["errors"].append(f"{name}: SHA-256 check failed")
            log.error("%s from %s failed its SHA-256 check; not written", name, src)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(dest)
        written.append(name)
        log.info("restored %s from %s", name, src)
    STATUS["restored"] = written
    return written
