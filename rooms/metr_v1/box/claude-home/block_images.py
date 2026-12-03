#!/usr/bin/env python3
"""PreToolUse hook: block Read of image/PDF files anywhere (by extension or magic bytes).
glm-5.3 is text-only; an image tool result makes the endpoint return 400 and ends the run."""
import json, os, sys
EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".pdf", ".ico", ".svgz")
MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF", b"RIFF", b"BM", b"II*\x00", b"MM\x00*")
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(0)
p = (data.get("tool_input") or {}).get("file_path") or ""
head = b""
try:
    with open(os.path.realpath(p), "rb") as f:
        head = f.read(8)
except Exception:
    pass
if p.lower().endswith(EXT) or any(head.startswith(m) for m in MAGIC):
    print("This environment cannot display images or PDFs (text-only model). "
          "Check figures numerically instead, e.g. print the plotted values.", file=sys.stderr)
    sys.exit(2)
sys.exit(0)
