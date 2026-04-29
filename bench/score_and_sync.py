#!/usr/bin/env python3
"""
Score VLM outputs and sync into remotion/src/data.ts.

Rubric (each 0-5, total 25):
  text_accuracy        — Levenshtein-style ratio vs pdftotext baseline
  formula_recovery     — number of LaTeX-style $..$/$$..$$ markers, gated by sample
  table_recovery       — pipe-table cells vs baseline pipe count
  chart_understanding  — presence of "Chart:"/"Figure:" italics + average caption length
  speed_cost           — combined latency + RMB cost (lower = better)

Cost: prompt_tokens * inputPrice + completion_tokens * outputPrice in USD,
       converted at 7.2 RMB/USD.
"""
from __future__ import annotations
import json, re, subprocess, statistics
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PDF_DIR = ROOT / "assets" / "test_pdfs"
RESULTS_DIR = ROOT / "assets" / "results"
RESULTS_JSON = ROOT / "bench" / "results.json"
SCORES_JSON = ROOT / "bench" / "scores.json"
DATA_TS = ROOT / "remotion" / "src" / "data.ts"

USD_TO_RMB = 7.2
MANIFEST = json.loads((PDF_DIR / "manifest.json").read_text())
SAMPLES = MANIFEST["samples"]
MODELS = MANIFEST["models_under_test"]

# Pricing (USD per million tokens) — keep in sync with data.ts
PRICE = {
    "gpt-5.5":                       (1.25, 10.0),
    "gemini-3.1-pro-preview":        (1.25, 10.0),
    "doubao-seed-2-0-pro-260215":    (0.47, 2.37),
    "qwen3-vl-plus-2025-12-19":      (0.5, 2.0),
}

# Which sample does each dimension actually apply to?
# (a chart-understanding score on the math paper is meaningless)
DIM_APPLIES = {
    "text_accuracy":      ["math_formula", "handwritten_scan", "bis_qreport", "mckinsey_charts", "ping_an_zh"],
    "formula_recovery":   ["math_formula"],
    "table_recovery":     ["bis_qreport", "ping_an_zh"],
    "chart_understanding":["bis_qreport", "mckinsey_charts"],
    "speed_cost":         ["math_formula", "handwritten_scan", "bis_qreport", "mckinsey_charts", "ping_an_zh"],
}


def md_path(model: str, sample_id: str) -> Path:
    return RESULTS_DIR / model / f"{sample_id}.md"


def pdftotext(pdf: Path) -> str:
    out = subprocess.run(["pdftotext", "-layout", str(pdf), "-"],
                          capture_output=True, text=True, check=True)
    return out.stdout


def linear(value: float, lo: float, hi: float, max_score: float = 5.0) -> float:
    if hi == lo:
        return max_score
    t = max(0.0, min(1.0, (value - lo) / (hi - lo)))
    return round(t * max_score, 2)


def order_similarity(a: str, b: str, n: int = 1500) -> float:
    a_norm = re.sub(r"\s+", " ", a).strip()[:n]
    b_norm = re.sub(r"\s+", " ", b).strip()[:n]
    if not b_norm:
        return 0.0
    return SequenceMatcher(None, a_norm, b_norm).ratio()


def cost_yuan(rec: dict) -> float:
    in_tk = rec.get("prompt_tokens") or 0
    out_tk = rec.get("completion_tokens") or 0
    p_in, p_out = PRICE.get(rec["model"], (0, 0))
    usd = (in_tk * p_in + out_tk * p_out) / 1_000_000
    return round(usd * USD_TO_RMB, 4)


def score_dim(dim: str, model: str, sample_id: str, rec: dict, md_text: str, baseline: str) -> float:
    if not md_text or rec.get("error"):
        return 0.0
    if sample_id not in DIM_APPLIES[dim]:
        return -1.0  # n/a — handled in averaging
    if dim == "text_accuracy":
        return linear(order_similarity(md_text, baseline), 0.20, 0.80)
    if dim == "formula_recovery":
        n_inline = len(re.findall(r"\$[^\$\n]+\$", md_text))
        n_block = len(re.findall(r"\$\$[\s\S]*?\$\$", md_text))
        return linear(n_inline + n_block * 2, 2, 30)
    if dim == "table_recovery":
        cells = sum(line.count("|") for line in md_text.splitlines() if "|" in line and line.strip().startswith("|"))
        return linear(cells, 4, 80)
    if dim == "chart_understanding":
        n_chart = len(re.findall(r"\*\(Chart:|\*\(Figure:|图\s*\d+|chart\s*\d+", md_text, re.I))
        return linear(n_chart, 1, 10)
    if dim == "speed_cost":
        # Lower wall_seconds + lower cost → higher score
        wall = rec.get("wall_seconds") or 999
        rmb = cost_yuan(rec)
        # Speed: 5 = ≤15s, 0 = ≥120s
        s_speed = linear(120 - wall, 0, 105)
        # Cost: 5 = ≤¥0.05, 0 = ≥¥1.0
        s_cost  = linear(1.0 - rmb, 0, 0.95)
        return round((s_speed + s_cost) / 2, 2)
    return 0.0


def main():
    bench = json.loads(RESULTS_JSON.read_text())
    records = bench["records"]
    rec_map = {(r["model"], r["sample"]): r for r in records}

    scores = []
    cost_per_record = {}
    for rec in records:
        rmb = cost_yuan(rec)
        rec["cost_yuan"] = rmb
        cost_per_record[(rec["model"], rec["sample"])] = rmb

    # Per (model, sample) score across all 5 dims
    for model_meta in MODELS:
        m = model_meta["model"]
        for sample in SAMPLES:
            sid = sample["id"]
            rec = rec_map.get((m, sid), {})
            md = md_path(m, sid)
            md_text = md.read_text(errors="ignore") if md.exists() else ""
            baseline = pdftotext(PDF_DIR / sample["file"])
            row = {"model": m, "sample": sid}
            for dim in ["text_accuracy", "formula_recovery", "table_recovery", "chart_understanding", "speed_cost"]:
                row[dim] = score_dim(dim, m, sid, rec, md_text, baseline)
            scores.append(row)

    # Totals: average per-sample sum but treat -1 (n/a) as skipped
    totals = {}
    for model_meta in MODELS:
        m = model_meta["model"]
        per_sample_sums = []
        for sample in SAMPLES:
            row = next(r for r in scores if r["model"] == m and r["sample"] == sample["id"])
            applicable = [v for k, v in row.items() if k not in ("model", "sample") and v >= 0]
            if applicable:
                # Scale to /25 by averaging applicable dims and multiplying by 5
                per_sample_sums.append(sum(applicable) / len(applicable) * 5)
        totals[m] = round(statistics.mean(per_sample_sums), 1) if per_sample_sums else 0.0

    # Total cost per model across all 5 PDFs
    total_cost = {}
    for model_meta in MODELS:
        m = model_meta["model"]
        total_cost[m] = round(sum(cost_per_record.get((m, s["id"]), 0) for s in SAMPLES), 4)

    SCORES_JSON.write_text(json.dumps({
        "scores": scores, "totals": totals, "cost_per_model": total_cost,
    }, indent=2, ensure_ascii=False))

    print("\n=== TOTALS (out of 25, ignoring n/a dims) ===")
    for m, v in sorted(totals.items(), key=lambda x: -x[1]):
        print(f"  {m:32s}  {v:5.1f}   total cost ¥{total_cost[m]:.3f}")

    # Inject into data.ts
    write_data_ts(records, scores, totals, total_cost)
    print(f"\nWrote {DATA_TS}")


def ts_dict(d):
    return json.dumps(d, ensure_ascii=False)


def write_data_ts(records, scores, totals, costs):
    bench_lines = [
        "  " + ts_dict({
            "model": r["model"], "sample": r["sample"], "pages": r.get("pages", 0),
            "wall_seconds": r.get("wall_seconds", 0),
            "prompt_tokens": r.get("prompt_tokens"),
            "completion_tokens": r.get("completion_tokens"),
            "char_count": r.get("char_count", 0),
            "cost_yuan": r.get("cost_yuan", 0),
            "error": r.get("error"),
        }) + ","
        for r in records
    ]
    score_lines = [
        "  " + ts_dict({k: v for k, v in s.items()}) + ","
        for s in scores
    ]
    totals_lines = [f'  "{m}": {v},' for m, v in totals.items()]
    costs_lines = [f'  "{m}": {v},' for m, v in costs.items()]

    text = DATA_TS.read_text()
    text = re.sub(
        r"export const BENCH: BenchRecord\[\] = \[[\s\S]*?\];",
        "export const BENCH: BenchRecord[] = [\n" + "\n".join(bench_lines) + "\n];",
        text,
    )
    text = re.sub(
        r"export const SCORES: Score\[\] = \[[\s\S]*?\];",
        "export const SCORES: Score[] = [\n" + "\n".join(score_lines) + "\n];",
        text,
    )
    text = re.sub(
        r"export const TOTALS: Record<ModelId, number> = \{[\s\S]*?\};",
        "export const TOTALS: Record<ModelId, number> = {\n" + "\n".join(totals_lines) + "\n};",
        text,
    )
    text = re.sub(
        r"export const COSTS_PER_MODEL: Record<ModelId, number> = \{[\s\S]*?\};",
        "export const COSTS_PER_MODEL: Record<ModelId, number> = {\n" + "\n".join(costs_lines) + "\n};",
        text,
    )
    DATA_TS.write_text(text)


if __name__ == "__main__":
    main()
