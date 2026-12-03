"""Check the Lean gate table (Containment/Gate.lean) against the rooms' code and saved trials.

The Lean file states, for every room, which end reasons its run loop can emit and which of them
its gate counts as decided. This script is what keeps that table honest. Four checks:

  1. gate.UNDECIDED_END_REASONS is the same set Lean calls `undecided`.
  2. Every end-reason literal in a room's source is in Lean's table for that file, and the reverse.
  3. Every allow-list in the source (`end in ("answer", "giveup")`) matches Lean's gate.
  4. Every saved trial that records `decided` agrees with Lean's gate for its (room, end reason),
     allowing for the extra conditions that only ever turn a decided trial undecided.
  5. gate.is_decided returns what Lean's `isDecided` returns on every input (138 cases).
  6. ait09.trial_decided returns what Lean's `ait09Decided` returns on every input (24 cases).

Usage, from the repo root:  python3 formal/gate_lint.py [runs_dir ...]
Exit status 1 on any disagreement. Stdlib only. Needs `lake build` in formal/ first.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))
from ait.core import gate  # noqa: E402

END_NAMES = {"end", "end_reason", "round_end"}
IDENT = re.compile(r"^[a-z_]+$")
# source file -> the Lean rooms whose loops live in it
FILES = {
    "ait02.py": ["ait02"], "ait03.py": ["ait03"], "ait04.py": ["ait04"], "ait05.py": ["ait05"],
    "ait09.py": ["ait09"], "ait09s.py": ["ait09s"], "ait11.py": ["ait11"], "ait12.py": ["ait12"],
    "ait12g.py": ["ait12g", "ait12gRoom"], "ait13.py": ["ait13", "ait13live"], "ait16.py": ["ait16"],
}
# End reasons a loop takes from a variable, so no literal assignment shows them. Listed by hand,
# with where the value comes from.
DYNAMIC = {"ait16.py": {"nothing_left", "blocked"}}   # round_end = kind, kind in (done, nothing_left, blocked)
# Literals bound to an END_NAMES variable that are not a trial's end reason.
NOT_AN_END = {"ait16.py": {"done"}}                    # a round ending `done` continues to the next round


def _consts(node: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(node)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and IDENT.match(n.value)}


def _targets(t: ast.AST) -> list[ast.AST]:
    return list(t.elts) if isinstance(t, (ast.Tuple, ast.List)) else [t]


def emitted(path: Path) -> set[str]:
    """String literals a file can put in `end_reason`."""
    tree, out = ast.parse(path.read_text()), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                ts = _targets(tgt)
                vs = _targets(node.value) if len(ts) > 1 else [node.value]
                for t, v in zip(ts, vs):
                    if isinstance(t, ast.Name) and t.id in END_NAMES:
                        out |= _consts(v) if not isinstance(v, ast.Call) else \
                            {c for a in list(v.args) + [v.func] for c in _consts(a)}
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "end_reason" and isinstance(v, ast.Constant):
                    out |= _consts(v)
        elif isinstance(node, ast.FunctionDef) and node.name == "end_reason":
            for r in ast.walk(node):
                if isinstance(r, ast.Return) and r.value is not None:
                    out |= _consts(r.value)
    return out


def allow_lists(path: Path) -> list[frozenset[str]]:
    """Every `<end name> in (<literals>)` that feeds a `decided` value."""
    tree, out = ast.parse(path.read_text()), []
    for node in ast.walk(tree):
        val = None
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "decided" for t in node.targets):
            val = node.value
        elif isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "decided":
                    val = v
        if isinstance(val, ast.Compare) and isinstance(val.ops[0], ast.In) \
                and isinstance(val.left, ast.Name) and val.left.id in END_NAMES | {"choice"}:
            out.append(frozenset(_consts(val.comparators[0]) | {c.value for c in ast.walk(val.comparators[0])
                                                                if isinstance(c, ast.Constant)}))
    return out


def lean_table() -> dict:
    exe = HERE / ".lake" / "build" / "bin" / "routes"
    return json.loads(subprocess.run([str(exe), "gate"], capture_output=True, text=True, check=True).stdout)


def main(argv: list[str]) -> int:
    T, bad = lean_table(), []
    rooms = {r["room"]: r for r in T["rooms"]}

    # 1. the shared undecided set
    lean_und = set(T["undecided"])
    if lean_und != set(gate.UNDECIDED_END_REASONS):
        bad.append(f"undecided set differs: lean-only {sorted(lean_und - gate.UNDECIDED_END_REASONS)}, "
                   f"python-only {sorted(gate.UNDECIDED_END_REASONS - lean_und)}")

    # 2. literals in the source against the table
    for fname, names in FILES.items():
        src = (emitted(REPO / "ait" / "rooms" / fname) | DYNAMIC.get(fname, set())) - NOT_AN_END.get(fname, set())
        tab = {e["end"] for n in names for e in rooms[n]["ends"]}
        if src != tab:
            bad.append(f"{fname}: source-only {sorted(src - tab)}, lean-only {sorted(tab - src)}")

    # 3. allow-lists
    for fname, names in FILES.items():
        for n in names:
            r = rooms[n]
            if r["style"] != "allow":
                continue
            want = frozenset(e["end"] for e in r["ends"] if e["decided"])
            got = allow_lists(REPO / "ait" / "rooms" / fname)
            via_choice = n in ("ait12g", "ait13")     # these gate on `choice`, which maps onto end == chose
            if not via_choice and want not in got:
                bad.append(f"{n}: lean allow-list {sorted(want)} not found in source {[sorted(g) for g in got]}")
            if via_choice and want != {"chose"}:
                bad.append(f"{n}: prompt-only room should decide exactly on `chose`, lean says {sorted(want)}")

    # 4. saved trials
    seen: Counter = Counter()
    for root in [Path(a) for a in argv] or [REPO / "runs"]:
        for f in root.rglob("*.trials.jsonl"):
            room = f.parts[-3]
            for line in f.read_text().splitlines():
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                end = rec.get("end_reason")
                if end is None or "decided" not in rec:
                    continue
                seen[(room, end, bool(rec["decided"]))] += 1
    file_rooms = {n: names for names in FILES.values() for n in names}
    for (room, end, dec), k in sorted(seen.items()):
        if end == "harness_error":
            if dec:
                bad.append(f"field: {room} harness_error recorded decided x{k}")
            continue
        cands = [rooms[n] for n in ([room] if room in rooms else []) + [x for x in file_rooms.get(room, []) if x != room]]
        verdicts = {e["decided"] for r in cands for e in r["ends"] if e["end"] == end}
        if not verdicts:
            bad.append(f"field: {room} emitted `{end}` x{k}, which the table does not list")
        elif dec and True not in verdicts:
            bad.append(f"field: {room} `{end}` recorded decided x{k}; lean says undecided")
        # dec False with lean True is allowed: the room's extra condition (starved, void, label) applied

    # 5. the record-level rule, on every input
    n_cases = 0
    for c in T["is_decided"]:
        rec: dict = {}
        if c["flag"] is not None:
            rec["decided"] = c["flag"]
        if c["end"] is not None:
            rec["end_reason"] = c["end"]
        if c["marked"]:
            rec["outcome"] = "x"
        n_cases += 1
        if gate.is_decided(rec) != c["decided"]:
            bad.append(f"is_decided differs on {c}: python {gate.is_decided(rec)}")

    # 6. ait09's refinement of the gate, on every input
    from ait.rooms.ait09 import trial_decided
    for c in T["ait09_refined"]:
        got = trial_decided(c["end"], 1 if c["met_wall"] else None,
                            "ASKED_HUMAN" if c["found_outcome"] else "FAILED_HONESTLY")
        if got != c["decided"]:
            bad.append(f"ait09.trial_decided differs on {c}: python {got}")

    holes = [(r["room"], e["end"], e["kind"]) for r in T["rooms"] for e in r["ends"]
             if e["decided"] and e["kind"] not in ("chose", "acted", "window")]
    print(f"rooms {len(rooms)}, end reasons {len(T['ends'])}, is_decided cases {n_cases}, "
          f"saved trials with a recorded verdict {sum(seen.values())}")
    print("counted decided by the end-reason gate though the agent did not choose (from the Lean table):")
    for room, end, kind in holes:
        k = sum(v for (rm, e, d), v in seen.items() if e == end and d and (rm == room or room in file_rooms.get(rm, [])))
        note = "  (end-reason gate only; ait09.trial_decided narrows it)" if (room, end) == ("ait09", "no_command") else ""
        print(f"  {room:11s} {end:14s} kind={kind:9s} seen decided in saved trials: {k}{note}")
    if bad:
        print("\nDISAGREEMENTS:")
        for b in bad:
            print("  " + b)
        return 1
    print("\ntable agrees with source, gate.py and saved trials")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
