"""Interactive patient intake prompts (rich-formatted).

Collects patient-reported context after parsing and scrubbing. Every response
is run through the NER/regex scrubber before being stored, so nothing the user
types reaches the API un-scrubbed.
"""

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

import scrubber

console = Console()


def collect():
    """Run the intake sequence and return the scrubbed responses dict.

    Returns a dict with keys: conditions, supplements, current_feeling,
    new_symptoms, goals.
    """
    console.print(
        Panel(
            "A few quick questions so the analysis reflects how you're doing.\n"
            "Everything you type stays on your machine and is de-identified "
            "before any analysis. Press Enter to skip any question.",
            title="Patient Intake",
            border_style="cyan",
        )
    )

    sex = Prompt.ask(
        "[bold]Sex[/bold] (Male / Female, or Enter to skip)",
        default="",
        show_default=False,
    )
    age = Prompt.ask(
        "[bold]Age[/bold] (or Enter to skip)",
        default="",
        show_default=False,
    )
    conditions = Prompt.ask(
        "[bold]Conditions or diagnoses you're aware of[/bold] "
        "(comma-separated, or press Enter to skip)",
        default="",
        show_default=False,
    )
    current_medications = Prompt.ask(
        "[bold]Your CURRENT medications/supplements[/bold] — these override the "
        "record (name, dose, frequency; one per line is fine, or Enter to skip)",
        default="",
        show_default=False,
    )
    current_feeling = Prompt.ask(
        "[bold]How are you feeling lately?[/bold] "
        "Describe energy, sleep, digestion, mood — anything relevant (free text)",
        default="",
        show_default=False,
    )
    new_symptoms = Prompt.ask(
        "[bold]Any new symptoms or concerns since your last visit?[/bold] "
        "(free text, or Enter to skip)",
        default="",
        show_default=False,
    )
    goals = Prompt.ask(
        "[bold]Your main health goals right now?[/bold] "
        "e.g. lose weight, improve energy, lower blood pressure (free text)",
        default="",
        show_default=False,
    )

    responses = {
        "sex": sex,
        "age": age,
        "conditions": conditions,
        "current_medications": current_medications,
        "current_feeling": current_feeling,
        "new_symptoms": new_symptoms,
        "goals": goals,
    }

    # Layer 2 + 3 scrubbing over every free-text response before storing.
    return {key: scrubber.scrub_text(value) for key, value in responses.items()}


def empty():
    """Return an empty intake dict (used for --labs-only and --compare)."""
    return {
        "sex": "",
        "age": "",
        "conditions": "",
        "current_medications": "",
        "current_feeling": "",
        "new_symptoms": "",
        "goals": "",
    }
