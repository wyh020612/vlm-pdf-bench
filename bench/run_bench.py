#!/usr/bin/env python3
"""
VLM PDF→Markdown benchmark.

For each (model, sample):
  1. Render PDF pages to PNG (200 dpi) — cached on disk between runs
  2. Send all pages in ONE chat.completions call with a fixed Markdown-conversion prompt
  3. Persist:
       - markdown output → assets/results/<model>/<sample_id>.md
       - timing + token usage → bench/results.json (per-record append)
       - error stack if any

Run with:
  python run_bench.py [--only model_substring] [--sample sample_id] [--dry-run]
"""
from __future__ import annotations
import argparse, base64, json, os, sys, time, traceback
from pathlib import Path

# Load .env
ENV = Path(__file__).resolve().parents[1] / ".env"
for line in ENV.read_text().splitlines():
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

from openai import OpenAI

ROOT = Path(__file__).resolve().parents[1]
PDF_DIR = ROOT / "assets" / "test_pdfs"
RESULTS_DIR = ROOT / "assets" / "results"
PAGE_CACHE = ROOT / "assets" / "page_cache"
RESULTS_JSON = ROOT / "bench" / "results.json"

PAGE_CACHE.mkdir(parents=True, exist_ok=True)
RESULTS_DIR.mkdir(parents=True, exist_ok=True)

PROMPT = (
    "Convert this entire PDF document to clean Markdown. Faithfully include:\n"
    "- All headings, paragraphs, lists\n"
    "- Tables in pipe-table format\n"
    "- Formulas in LaTeX (use $...$ for inline, $$...$$ for display)\n"
    "- For each chart/figure, add a short text description in italics like *(Chart: ...)*\n"
    "- Preserve the original language. Do not translate.\n"
    "- Do not add any commentary or wrap markers — output the Markdown directly.\n"
)

# --- load manifest -----------------------------------------------------------
MANIFEST = json.loads((PDF_DIR / "manifest.json").read_text())
SAMPLES = MANIFEST["samples"]
MODELS = MANIFEST["models_under_test"]


# --- page render (cached) ---------------------------------------------------
MAX_PAYLOAD_MB = 40  # provider-side limit ~50MB, leave headroom


def render_pages(pdf: Path) -> list[Path]:
    """
    Render PDF pages to JPEG. Auto-downscales if total payload would exceed
    ~40MB (OpenAI's hard limit is 50MB across all images in one request).

    JPEG vs PNG: a single text-heavy page can be 200KB JPEG vs 1-2MB PNG —
    the visual fidelity for OCR/parsing is identical at q=85.
    """
    cache_dir = PAGE_CACHE / pdf.stem
    import subprocess

    # First-pass render at 150 DPI
    if not (cache_dir.exists() and any(cache_dir.glob("page-*.jpg"))):
        cache_dir.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["pdftoppm", "-r", "150", "-jpeg", "-jpegopt", "quality=85,optimize=y",
             str(pdf), str(cache_dir / "page")],
            check=True,
        )

    pages = sorted(cache_dir.glob("page-*.jpg"))
    total = sum(p.stat().st_size for p in pages)
    # If the *base64* payload would exceed limit, downscale.
    # base64 expands ~1.34x, so 40MB target ⇒ raw cap ≈ 30MB.
    raw_cap = MAX_PAYLOAD_MB * 1024 * 1024 / 1.34
    if total > raw_cap:
        # Re-render at 100 DPI
        print(f"  payload {total/1024/1024:.1f}MB > cap, re-rendering at 100 dpi")
        for p in pages:
            p.unlink()
        subprocess.run(
            ["pdftoppm", "-r", "100", "-jpeg", "-jpegopt", "quality=80,optimize=y",
             str(pdf), str(cache_dir / "page")],
            check=True,
        )
        pages = sorted(cache_dir.glob("page-*.jpg"))
        total = sum(p.stat().st_size for p in pages)
        print(f"  after downscale: {total/1024/1024:.1f}MB")
    return pages


def encode_image(p: Path) -> str:
    return f"data:image/jpeg;base64,{base64.b64encode(p.read_bytes()).decode()}"


# --- one bench run -----------------------------------------------------------
def run_one(model_meta: dict, sample: dict, dry_run: bool = False) -> dict:
    pdf = PDF_DIR / sample["file"]
    pages = render_pages(pdf)
    print(f"  rendered {len(pages)} pages", flush=True)

    if dry_run:
        return {"dry_run": True, "pages": len(pages)}

    api_key_env = {
        "OpenAI": "OPENAI_API_KEY",
        "Google": "GOOGLE_API_KEY",
        "ByteDance": "ARK_API_KEY",
        "Alibaba": "DASHSCOPE_API_KEY",
    }[model_meta["provider"]]
    client = OpenAI(api_key=os.environ[api_key_env], base_url=model_meta["base_url"])

    content = [{"type": "text", "text": PROMPT}]
    for p in pages:
        content.append({"type": "image_url", "image_url": {"url": encode_image(p)}})

    kwargs = {
        "model": model_meta["model"],
        "messages": [{"role": "user", "content": content}],
        model_meta.get("token_param", "max_tokens"): 16000,
    }

    t0 = time.time()
    err = None
    md_text = ""
    usage = None
    try:
        resp = client.chat.completions.create(**kwargs)
        md_text = resp.choices[0].message.content or ""
        usage = resp.usage
    except Exception as e:
        err = f"{type(e).__name__}: {str(e)[:300]}"
        traceback.print_exc()
    dt = time.time() - t0

    return {
        "model": model_meta["model"],
        "provider": model_meta["provider"],
        "sample": sample["id"],
        "pages": len(pages),
        "wall_seconds": round(dt, 2),
        "char_count": len(md_text),
        "prompt_tokens": getattr(usage, "prompt_tokens", None) if usage else None,
        "completion_tokens": getattr(usage, "completion_tokens", None) if usage else None,
        "total_tokens": getattr(usage, "total_tokens", None) if usage else None,
        "error": err,
        "markdown": md_text,
    }


def save(rec: dict):
    """Persist record + write its markdown."""
    if rec.get("markdown"):
        d = RESULTS_DIR / rec["model"]
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{rec['sample']}.md").write_text(rec["markdown"])

    # Append to results.json
    if RESULTS_JSON.exists():
        all_data = json.loads(RESULTS_JSON.read_text())
    else:
        all_data = {"records": []}
    # Drop any prior record for same (model, sample)
    all_data["records"] = [
        r for r in all_data["records"]
        if not (r["model"] == rec["model"] and r["sample"] == rec["sample"])
    ]
    rec_min = {k: v for k, v in rec.items() if k != "markdown"}
    all_data["records"].append(rec_min)
    all_data["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    RESULTS_JSON.write_text(json.dumps(all_data, indent=2, ensure_ascii=False))


# --- main --------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="run only models containing this substring")
    ap.add_argument("--sample", help="run only this sample id")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-done", action="store_true",
                    help="skip (model, sample) pairs already in results.json without error")
    args = ap.parse_args()

    done_pairs = set()
    if args.skip_done and RESULTS_JSON.exists():
        prior = json.loads(RESULTS_JSON.read_text())
        for r in prior.get("records", []):
            if not r.get("error") and r.get("char_count", 0) > 0:
                done_pairs.add((r["model"], r["sample"]))

    models = [m for m in MODELS if not args.only or args.only in m["model"]]
    samples = [s for s in SAMPLES if not args.sample or args.sample == s["id"]]
    print(f"Will run {len(models)} models × {len(samples)} samples = {len(models)*len(samples)} tasks")

    for m in models:
        for s in samples:
            label = f"{m['provider']:10s} {m['model']:32s} | {s['id']:18s}"
            if (m["model"], s["id"]) in done_pairs:
                print(f"[skip] {label} (already in results.json)", flush=True)
                continue
            print(f"\n[run] {label}", flush=True)
            try:
                rec = run_one(m, s, dry_run=args.dry_run)
            except Exception as e:
                rec = {"model": m["model"], "sample": s["id"], "error": str(e)}
            if not args.dry_run:
                save(rec)
            err = rec.get("error")
            print(
                f"[done] {label} | {rec.get('wall_seconds','?')}s | "
                f"out={rec.get('char_count',0):>5} | "
                f"in_tk={rec.get('prompt_tokens')} out_tk={rec.get('completion_tokens')} | "
                f"err={err}",
                flush=True,
            )


if __name__ == "__main__":
    main()
