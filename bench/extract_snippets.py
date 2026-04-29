#!/usr/bin/env python3
"""Extract real markdown snippets from each VLM's outputs into snippets.ts."""
from __future__ import annotations
import json, re, subprocess, textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDF_DIR = ROOT / "assets" / "test_pdfs"
RESULTS_DIR = ROOT / "assets" / "results"
SNIPPETS_TS = ROOT / "remotion" / "src" / "snippets.ts"

MANIFEST = json.loads((PDF_DIR / "manifest.json").read_text())
SAMPLES = MANIFEST["samples"]
MODELS = [m["model"] for m in MANIFEST["models_under_test"]]

MAX_CHARS = 520
MAX_LINES = 14


def trim(text: str) -> str:
    text = text.lstrip("\n﻿ ").rstrip()
    if "\n" not in text[:200]:
        text = textwrap.fill(text, width=80)
    lines = text.splitlines()[:MAX_LINES]
    out = "\n".join(lines)
    if len(out) > MAX_CHARS:
        out = out[:MAX_CHARS]
        for cut in (out.rfind("\n"), out.rfind("。"), out.rfind("."), out.rfind(", ")):
            if cut > MAX_CHARS - 120:
                out = out[:cut]
                break
    return out + ("\n…" if len(text) > len(out) else "")


def baseline(pdf: Path) -> str:
    p = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                        capture_output=True, text=True, check=True)
    return trim(p.stdout)


def js_str(s: str) -> str:
    return "`" + s.replace("\\", "\\\\").replace("`", "\\`").replace("${", "\\${") + "`"


def main():
    out: dict[str, dict[str, str]] = {}
    for sample in SAMPLES:
        sid = sample["id"]
        out[sid] = {"baseline": baseline(PDF_DIR / sample["file"])}
        for m in MODELS:
            mp = RESULTS_DIR / m / f"{sid}.md"
            out[sid][m] = trim(mp.read_text(errors="ignore")) if mp.exists() else "(没有输出)"

    lines = [
        "/**",
        " * Real markdown snippets extracted by bench/extract_snippets.py.",
        " * `baseline` is `pdftotext -layout` of the same PDF.",
        " */",
        "import type { SampleId, ModelId } from './data';",
        "",
        "export type SnippetSet = Record<ModelId | 'baseline', string>;",
        "",
        "export const SNIPPETS: Record<SampleId, SnippetSet> = {",
    ]
    for sid, by_m in out.items():
        lines.append(f"  {sid}: {{")
        for k, v in by_m.items():
            key = '"' + k + '"'
            lines.append(f"    {key}: {js_str(v)},")
        lines.append("  },")
    lines.append("};")

    SNIPPETS_TS.write_text("\n".join(lines))
    print(f"Wrote {SNIPPETS_TS}")
    for sid in out:
        for m, snip in out[sid].items():
            print(f"  {sid:18s} {m:32s} {len(snip):>4} chars")


if __name__ == "__main__":
    main()
