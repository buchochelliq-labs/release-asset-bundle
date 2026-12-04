"""Print one version's section of docs/changelog.md: the GitHub release's
notes (rab.yml's `notes`, run with the version as its argument). Fails when
the changelog has no section for that version, or an empty one."""

from pathlib import Path
import re
import sys

CHANGELOG = Path(__file__).resolve().parent.parent / "docs" / "changelog.md"


def section(text, version):
    """The body of `### v<version>`, up to the next heading of its level or
    above; None when there is no such section."""
    heading = re.search(rf"^### v{re.escape(version)}[ \t]*$", text, re.M)
    if not heading:
        return None
    rest = text[heading.end():]
    end = re.search(r"^#{1,3} ", rest, re.M)
    return (rest[:end.start()] if end else rest).strip()


def main(argv):
    if len(argv) != 2:
        sys.exit("usage: changelog_section.py VERSION (e.g. 2.4.5)")
    version = argv[1].removeprefix("v")
    body = section(CHANGELOG.read_text(encoding="utf-8"), version)
    if body is None:
        sys.exit(f"{CHANGELOG.name} has no `### v{version}` section")
    if not body:
        sys.exit(f"{CHANGELOG.name}'s `### v{version}` section is empty")
    print(body)


if __name__ == "__main__":
    main(sys.argv)
