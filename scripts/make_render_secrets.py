"""Make the Render Secret File that carries the two FIH26 models (they are not in git).

    python scripts/make_render_secrets.py

Writes render_secrets/fih26_models.txt (git-ignored). In Render: the service -> Environment ->
Secret Files -> Add file, name it fih26_models.txt and paste the file's contents. Render allows
1 MB in total; this file is about 220 KB. See safepay/model_files.py for how it is read.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from safepay import model_files  # noqa: E402

LIMIT = 1_000_000


def main() -> None:
    lines = []
    for path in (config.MULE_MODEL_PATH, config.FRAUD_MODEL_PATH):
        if hashlib.sha256(path.read_bytes()).hexdigest() != config.MODEL_SHA256[path.name]:
            raise SystemExit(f"{path.name} does not match config.MODEL_SHA256: wrong model file?")
        lines.append(model_files.encode(path))
    text = "\n".join(lines) + "\n"
    if len(text) >= LIMIT:
        raise SystemExit(f"secret file is {len(text):,} bytes; Render allows 1 MB in total")
    out = config.BASE_DIR / "render_secrets" / model_files.SECRET_NAME
    out.parent.mkdir(exist_ok=True)
    out.write_text(text, encoding="ascii", newline="\n")
    print(f"wrote {out} ({len(text):,} bytes). Paste it into Render as Secret File '{model_files.SECRET_NAME}'.")


if __name__ == "__main__":
    main()
