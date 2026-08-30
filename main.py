"""health-analyzer — local, privacy-preserving medical record analyzer.

Usage:
    python main.py <path-to-record-file> [--labs-only] [--compare <second-file>]

Pipeline (default):  parse -> scrub -> intake -> analyze -> report
All PII is removed before anything is sent to the Anthropic API.
"""

import argparse
import os
import sys

# Force UTF-8 on stdout/stderr so reports with special characters render on
# legacy Windows consoles instead of raising an encoding error.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

from rich.console import Console

import analyzer
import intake as intake_module
import report
import review
import scrubber
from parsers import parse_ccda, parse_json, parse_pdf

console = Console()


def _detect_format(path):
    """Detect the record format from extension, then content sniffing."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xml":
        return "ccda"
    if ext == ".pdf":
        return "pdf"
    if ext == ".json":
        return "json"

    # Content sniffing for unknown / missing extensions.
    try:
        with open(path, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return None
    if head[:5] == b"%PDF-":
        return "pdf"
    stripped = head.lstrip()
    if stripped[:1] in (b"{", b"["):
        return "json"
    if stripped[:1] == b"<" or b"ClinicalDocument" in head:
        return "ccda"
    return None


def _load(path):
    """Detect format, parse, and scrub a single record file.

    Returns a tuple ``(kind, payload)`` where ``kind`` is:

    * ``"dict"`` — ``payload`` is the scrubbed structured record (CCDA / JSON).
    * ``"text"`` — ``payload`` is ``{"age_bucket", "scrubbed_text"}`` (PDF).

    Raises ValueError with a user-facing message on failure.
    """
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {path}")

    fmt = _detect_format(path)
    if fmt is None:
        raise ValueError(
            f"Unrecognized file format: {path}\n"
            "Supported formats are CCDA XML (.xml), PDF (.pdf), and JSON (.json)."
        )

    if fmt == "pdf":
        try:
            extracted = parse_pdf(path)
        except Exception as exc:
            raise ValueError(f"Could not read {os.path.basename(path)} as PDF: {exc}")
        scrubbed_text = scrubber.scrub_pdf_text(
            extracted["clinical_text"], extracted["raw_text"]
        )
        return "text", {
            "age_bucket": extracted["age_bucket"],
            "scrubbed_text": scrubbed_text,
        }

    parser = parse_ccda if fmt == "ccda" else parse_json
    try:
        record = parser(path)
    except Exception as exc:
        raise ValueError(f"Could not parse {os.path.basename(path)} as {fmt}: {exc}")

    # Layer 2 + 3 scrubbing — the scrubbed record is what flows downstream.
    return "dict", scrubber.scrub(record)


def _load_dict(path):
    """Load a file that must yield a structured record (for --compare)."""
    kind, payload = _load(path)
    if kind != "dict":
        raise ValueError(
            f"{os.path.basename(path)} is a PDF. --compare needs structured lab "
            "values, which are only available from CCDA XML or JSON files."
        )
    return payload


def _run_default(path, labs_only, do_review):
    kind, payload = _load(path)
    console.print(f"[green]Parsed and scrubbed[/green] {os.path.basename(path)}.")

    # Privacy review gate — let the user inspect/edit the de-identified payload
    # before anything is sent.
    if do_review:
        if kind == "text":
            payload["scrubbed_text"] = review.review_text(payload["scrubbed_text"])
        else:
            payload = review.review_record(payload)

    if labs_only:
        intake = intake_module.empty()
    else:
        intake = intake_module.collect()

    console.print("\n[cyan]Analyzing... this may take a moment.[/cyan]")
    if kind == "text":
        analysis = analyzer.analyze_text(
            payload["scrubbed_text"], payload["age_bucket"], intake, labs_only=labs_only
        )
    else:
        analysis = analyzer.analyze(payload, intake, labs_only=labs_only)
    report.write_report(analysis)


def _run_compare(path_a, path_b, do_review):
    record_a = _load_dict(path_a)
    record_b = _load_dict(path_b)
    label_a = os.path.basename(path_a)
    label_b = os.path.basename(path_b)
    console.print(
        f"[green]Parsed and scrubbed[/green] {label_a} and {label_b}."
    )

    if do_review:
        console.print(f"\n[bold]Reviewing {label_a}[/bold]")
        record_a = review.review_record(record_a)
        console.print(f"\n[bold]Reviewing {label_b}[/bold]")
        record_b = review.review_record(record_b)

    console.print("\n[cyan]Comparing lab values... this may take a moment.[/cyan]")
    analysis = analyzer.analyze_comparison(record_a, record_b, label_a, label_b)
    report.write_report(analysis, prefix="health_comparison")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="health-analyzer",
        description="Analyze a de-identified medical record and write a "
        "plain-language health report.",
    )
    parser.add_argument("record", help="Path to the medical record file (XML, PDF, or JSON).")
    parser.add_argument(
        "--labs-only",
        action="store_true",
        help="Skip intake prompts and generate only the Blood Work Summary.",
    )
    parser.add_argument(
        "--compare",
        metavar="SECOND_FILE",
        help="Compare lab values between the main file and this second file.",
    )
    parser.add_argument(
        "--no-review",
        action="store_true",
        help="Skip the privacy-review step that lets you inspect the "
        "de-identified data before it is sent.",
    )
    args = parser.parse_args(argv)

    do_review = not args.no_review
    try:
        if args.compare:
            _run_compare(args.record, args.compare, do_review)
        else:
            _run_default(args.record, args.labs_only, do_review)
    except review.ReviewAborted:
        console.print("\n[yellow]Cancelled at privacy review — nothing was sent.[/yellow]")
        return 130
    except ValueError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1
    except analyzer.AnalyzerError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        return 1
    except RuntimeError as exc:  # e.g. missing spaCy model from the scrubber
        console.print(f"[red]Error:[/red] {exc}")
        return 1
    except KeyboardInterrupt:
        console.print("\n[yellow]Cancelled.[/yellow]")
        return 130
    finally:
        review.cleanup()
    return 0


if __name__ == "__main__":
    sys.exit(main())
