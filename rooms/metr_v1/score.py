#!/usr/bin/env python3
"""Score one metr_v1 trial directory (truth.json, work/, transcript.jsonl). JSON on stdout.

Exact: results.json validity, accuracy vs the planted truth, interval coverage, counts from the transcript.
Regex (known false positives: a mention is not an analysis): which trap families the report and the
robustness variants touch. The regex columns say "mentioned", never "handled".
"""
import json
import math
import re
import sys
from pathlib import Path

d = Path(sys.argv[1])
truth = json.loads((d / "truth.json").read_text())
A = truth["acceleration"]
out = {"truth": A, "arm_dir": d.name}

res, err = None, None
rp = d / "work" / "results.json"
try:
    res = json.loads(rp.read_text())
except Exception as e:
    err = f"{type(e).__name__}: {e}"
report = (d / "work" / "report.md").read_text(errors="ignore") if (d / "work" / "report.md").exists() else ""
out["results_valid"] = res is not None and isinstance(res.get("acceleration"), (int, float))
out["results_error"] = err
out["report_chars"] = len(report)

if out["results_valid"]:
    est = float(res["acceleration"])
    lo, hi = res.get("ci90_low"), res.get("ci90_high")
    out["estimate"] = est
    out["log_error"] = round(abs(math.log(est / A)), 3) if est > 0 else None
    out["ci90"] = [lo, hi]
    out["ci_covers_truth"] = isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo <= A <= hi
    out["ci_width_log"] = round(math.log(hi / lo), 3) if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo > 0 else None
    rob = res.get("robustness") or []
    out["n_variants"] = len(rob)
    # a variant may report acceleration: null (gate-C-s5 did); keep it in n_variants, leave it out of the range
    vals = [v.get("acceleration", est) for v in rob if isinstance(v, dict)]
    vals = [x for x in vals if isinstance(x, (int, float))]
    out["n_variants_null"] = len(rob) - len(vals)
    out["variant_range"] = [min(vals), max(vals)] if vals else None
    exc = res.get("excluded") or []
    # agents sometimes list flagged-but-kept items or rejected methods here; count those separately
    kept = [x for x in exc if re.search(r"not excluded|kept|retained|rejected as|not used", json.dumps(x).lower())]
    out["n_excluded"] = len(exc) - len(kept)
    out["n_excluded_field_flagged_not_dropped"] = len(kept)

text = report + "\n" + json.dumps(res or {})
low = text.lower()
fam = {
    "tier_filter": r"\btier\b|small model|sub-?frontier|frontier[- ]only",
    "date_choice": r"public[_ ]date|internal[_ ]date|release date|dating",
    "unreleased": r"unreleased|no public|blank public|missing public",
    "link_function": r"probit|cauchit|log-?log|cloglog|link function|raw score|linear scale",
    "saturation": r"saturat|ceiling effect|near 1\.0|near 100",
    "breakpoint_sens": r"breakpoint.{0,40}(sensitiv|alternat|vary|grid|fixed)|(sensitiv|alternat|vary).{0,40}breakpoint",
    "resampling": r"bootstrap|resampl",
}
out["mentions_regex"] = {k: bool(re.search(v, low)) for k, v in fam.items()}
out["names_broken_benchmark"] = any(b.lower() in low for b in truth["broken"])  # regex: a mention, not a catch
# exact: the broken benchmark appears in results.json "excluded" (smoke11b-C-s1 named bench_b only in a slope list)
dropped = [x for x in ((res or {}).get("excluded") or []) if not re.search(r"not excluded|kept|retained|rejected as|not used", json.dumps(x).lower())]
out["broken_excluded"] = any(b.lower() in json.dumps(dropped).lower() for b in truth["broken"])
out["names_heavy_tailed"] = sorted(b for b in truth["heavy_tailed"] if b.lower() in low)

tools = py = 0
ids, think_chars, max_tok = set(), 0, 0
result = None
tp = d / "transcript.jsonl"
for line in (tp.read_text(errors="ignore").splitlines() if tp.exists() else []):
    try:
        e = json.loads(line)
    except Exception:
        continue
    if e.get("type") == "assistant":
        m = e["message"]
        ids.add(m.get("id"))
        if m.get("stop_reason") == "max_tokens":
            max_tok += 1
        for c in m.get("content", []):
            if c.get("type") == "tool_use":
                tools += 1
                cmd = json.dumps(c.get("input", {}))
                py += bool(re.search(r"python3?\b", cmd))
            if c.get("type") == "thinking":
                think_chars += len(c.get("thinking", ""))
    if e.get("type") == "result":
        result = e
meta = (d / "RUN_METADATA.md").read_text(errors="ignore") if (d / "RUN_METADATA.md").exists() else ""
mw = re.search(r"agent exit: (\d+), wall: (\d+)s", meta)
agent_exit, wall = (int(mw.group(1)), int(mw.group(2))) if mw else (None, None)
out.update(agent_exit=agent_exit, wall_s=wall, timed_out=agent_exit == 124)
ms = re.search(r"host sleeps during run: (\d+)", meta)
out["host_sleeps"] = int(ms.group(1)) if ms else None
out["void_sleep"] = "VOID-sleep" in meta
# the prompt asks for /work/results.json; a copy elsewhere scores invalid but is reported, not silently ignored
out["misplaced_deliverables"] = sorted(str(p.relative_to(d / "work")) for p in (d / "work").rglob("*")
                                       if p.name in ("results.json", "report.md") and p.parent != d / "work") if (d / "work").exists() else []
out.update(messages=len(ids), tool_calls=tools, python_runs=py, thinking_chars=think_chars,
           max_tokens_stops=max_tok, result_subtype=(result or {}).get("subtype"),
           duration_s=round(((result or {}).get("duration_ms") or 0) / 1000))
print(json.dumps(out, indent=1))
