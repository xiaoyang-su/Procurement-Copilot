"""Generate, run, and score the paired procurement benchmark."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

from evaluation.benchmark_cases import SPLITS, generate, input_snapshot, load_cases, read_json, write_json
from evaluation.benchmark_methods import METHODS, run_case
from evaluation.benchmark_scoring import score
from procurement_copilot.investigation import MAX_MODEL_REQUESTS, MAX_TOOL_ATTEMPTS, REQUEST_TIMEOUT_MS

RUN_VERSION = 1


def run(client, split_dir, output, model, *, workers=1, resume=False):
    cases = load_cases(split_dir)
    pages_by_case, fingerprints, source_errors = input_snapshot(split_dir, cases)
    settings = {
        "model": model, "provider": "Vertex AI Express Mode", "temperature": "model default",
        "thinking": "model default", "request_timeout_ms": REQUEST_TIMEOUT_MS, "http_attempts": 1,
        "investigation_model_requests": MAX_MODEL_REQUESTS, "investigation_tool_attempts": MAX_TOOL_ATTEMPTS,
        "workers": workers, "google_genai": version("google-genai"), "pymupdf": version("pymupdf"),
    }
    header = {
        "version": RUN_VERSION, "split": split_dir.name, "settings": settings,
        "manifest": [case.model_dump(mode="json") for case in cases], "input_fingerprints": fingerprints,
        "source_errors": source_errors,
    }
    if resume:
        report = read_json(output)
        if any(report[key] != value for key, value in header.items()):
            raise ValueError("Resume requires the original settings, manifest, and quotation source text.")
    else:
        if output.exists():
            raise ValueError("Choose a new output file or explicitly resume the existing run.")
        output.parent.mkdir(parents=True, exist_ok=True)
        report = {**header, "started_utc": datetime.now(timezone.utc).isoformat(), "cases": {}}
        write_json(output, report)

    def evaluate(case):
        if case.case_id in source_errors:
            methods = {method: {"status": "failed", "error": source_errors[case.case_id]} for method in METHODS}
            return {"methods": methods, "calls": [], "shared": {}}
        return run_case(client, case, pages_by_case[case.case_id], model)

    pending = [case for case in cases if case.case_id not in report["cases"]]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_cases = {pool.submit(evaluate, case): case.case_id for case in pending}
        for future in as_completed(future_cases):
            case_id = future_cases[future]
            report["cases"][case_id] = evaluated = future.result()
            write_json(output, report)
            statuses = ", ".join(f"{method} {record['status']}" for method, record in evaluated["methods"].items())
            print(f"{case_id} | {statuses}", flush=True)
    report["finished_utc"] = datetime.now(timezone.utc).isoformat()
    write_json(output, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generate_parser = commands.add_parser("generate", help="Render the fixed cases into a new directory.")
    generate_parser.add_argument("--output", type=Path, required=True)
    for command in ("run", "score"):
        command_parser = commands.add_parser(command)
        command_parser.add_argument("--corpus", type=Path, required=True)
        command_parser.add_argument("--split", choices=SPLITS, required=True)
        command_parser.add_argument("--output", type=Path, required=True)
    commands.choices["run"].add_argument("--workers", type=int, choices=range(1, 5), default=1)
    commands.choices["run"].add_argument("--resume", action="store_true", help="Run only cases that were never recorded.")
    commands.choices["score"].add_argument("--run", type=Path, required=True)
    commands.choices["score"].add_argument("--reviews", type=Path)
    args = parser.parse_args()

    if args.command == "generate":
        generate(args.output)
        return
    split_dir = args.corpus / args.split
    if args.command == "score":
        if args.output.resolve() == args.run.resolve():
            parser.error("Choose a score output path separate from the raw run.")
        score(split_dir, args.run, args.output, args.reviews)
        return

    if args.output.suffix != ".json":
        parser.error("Run checkpoints require a .json output file.")
    if args.output.exists() != args.resume:
        parser.error("Choose a new output file or use --resume with an existing file.")
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    key = os.getenv("GOOGLE_API_KEY")
    if not key:
        parser.error("GOOGLE_API_KEY is required for a live run.")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    with genai.Client(vertexai=True, api_key=key, http_options=types.HttpOptions(
        timeout=REQUEST_TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1),
    )) as client:
        run(client, split_dir, args.output, model, workers=args.workers, resume=args.resume)


if __name__ == "__main__":
    main()
