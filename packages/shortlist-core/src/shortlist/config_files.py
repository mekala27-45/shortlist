"""Reading the three config files that are about a person rather than a system.

``config/candidate.yaml``, ``config/profile.yaml``, ``config/master_resume.yaml``
and ``config/approved_answers.yaml`` hold a home address, a phone number, an
email, a salary range and a whole resume. They are gitignored and each ships as
a ``.example.yaml``.

That means the first thing a stranger who clones this repository hits is a
missing file, and the default for a missing file is a FileNotFoundError naming
a path they have never heard of. This turns it into the sentence that fixes it.
"""

from __future__ import annotations

from pathlib import Path


class MissingPrivateConfigError(FileNotFoundError):
    """A file that is about you, that only you can write."""


def read_private_config(path: Path) -> str:
    """The file's text, or an error that says how to create it."""
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        example = path.with_suffix("").with_suffix(".example.yaml")
        if path.name.endswith(".yaml"):
            example = path.parent / f"{path.name[: -len('.yaml')]}.example.yaml"
        if not example.exists():
            raise
        msg = (
            f"{path} does not exist yet.\n\n"
            f"It is one of four files that hold your own details rather than any part "
            f"of this system, so it is gitignored and ships as an example. Copy it and "
            f"fill it in:\n\n"
            f"    cp {example} {path}\n\n"
            f"What you write there stays on your machine and cannot reach a commit. "
            f"Then 'shortlist check-profile' will tell you what is still missing."
        )
        raise MissingPrivateConfigError(msg) from None
