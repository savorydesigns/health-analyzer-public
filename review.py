"""Privacy review gate.

After parsing + scrubbing and before anything is sent to the Anthropic API,
this writes the exact de-identified payload to a file the user can open, read,
and edit. The tool re-reads the file when the user continues, so any manual
redactions they make are honored. The user can also abort here so nothing is
sent.
"""

import json
import os
import subprocess
import sys

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

console = Console()

REVIEW_FILE = "scrubbed_review.txt"


def _open_in_editor(path):
    """Open the review file in the OS default editor/viewer. Best-effort."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606 — opens in default app on Windows
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:
        return False


class ReviewAborted(Exception):
    """Raised when the user cancels at the privacy-review gate."""


def _prompt_loop(label):
    """Show instructions and loop until the user sends or quits.

    Returns the final (possibly hand-edited) file contents. Raises
    ReviewAborted if the user quits.
    """
    path = os.path.abspath(REVIEW_FILE)
    with open(REVIEW_FILE, encoding="utf-8") as fh:
        current = fh.read()

    opened = _open_in_editor(path)
    open_note = (
        "It has been opened in your default editor."
        if opened
        else "Open it in any text editor."
    )

    console.print(
        Panel(
            f"The de-identified {label} below is what will be sent to Claude.\n"
            f"It contains [bold]{current.count('[REDACTED]')}[/bold] [REDACTED] "
            f"marker(s) and nothing has been sent yet.\n\n"
            f"Saved to:\n  [bold]{path}[/bold]\n"
            f"{open_note}\n\n"
            "Check it for any personal information that should not leave your "
            "machine. You can edit or delete anything in it and save — your "
            "changes will be used.",
            title="Privacy review — nothing sent yet",
            border_style="yellow",
        )
    )

    while True:
        choice = Prompt.ask(
            "[bold]s[/bold]=send to Claude  [bold]r[/bold]=I edited the file, re-check  "
            "[bold]q[/bold]=cancel",
            choices=["s", "r", "q"],
            default="s",
        )
        if choice == "q":
            raise ReviewAborted()
        # Re-read so manual edits are always honored, for both 's' and 'r'.
        with open(REVIEW_FILE, encoding="utf-8") as fh:
            current = fh.read()
        if choice == "r":
            console.print(
                f"Re-read file — now {current.count('[REDACTED]')} [REDACTED] "
                "marker(s)."
            )
            continue
        return current


def review_text(scrubbed_text):
    """Let the user review/edit de-identified free text. Returns final text."""
    with open(REVIEW_FILE, "w", encoding="utf-8") as fh:
        fh.write(scrubbed_text)
    return _prompt_loop("record text")


def review_record(record):
    """Let the user review/edit a de-identified structured record.

    The record is shown as formatted JSON. After editing, it is parsed back; if
    the edit is not valid JSON, the user is asked to fix it or cancel.
    """
    with open(REVIEW_FILE, "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2)
    while True:
        edited = _prompt_loop("record data (JSON)")
        try:
            return json.loads(edited)
        except json.JSONDecodeError as exc:
            console.print(
                f"[red]That file is no longer valid JSON[/red] ({exc}). "
                "Fix the syntax and choose 'r', or 'q' to cancel."
            )


def cleanup():
    """Remove the review file so de-identified data does not linger on disk."""
    try:
        os.remove(REVIEW_FILE)
    except OSError:
        pass
