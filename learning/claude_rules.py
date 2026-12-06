"""Path-scoped rule files: parsing the frontmatter and resolving which apply.

A monolithic instruction file pays its full token cost on every task, including
the ones it has nothing to say about. `.claude/rules/` splits it up and attaches a
glob to each piece, so a rule about Terraform loads when you touch Terraform and
stays out of the way otherwise.

The glob is what makes this different from a directory-level instruction file.
`**/*.test.tsx` follows a convention across the whole tree; a per-directory file
only covers one place, and conventions rarely respect directory boundaries.

The parser reads exactly the subset of YAML this needs -- a ``paths`` list of
strings -- and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch

_DELIMITER = "---"


@dataclass(frozen=True, slots=True)
class RuleFile:
    """One rule file: which paths it applies to, and what it says."""

    path: str
    globs: tuple[str, ...]
    body: str

    @property
    def is_scoped(self) -> bool:
        """False for a rule that applies everywhere."""
        return bool(self.globs)

    def matches(self, target: str) -> bool:
        """Whether this rule applies when editing ``target``.

        An unscoped rule matches everything -- an absent ``paths`` key means
        "always", not "never".
        """
        if not self.globs:
            return True
        return any(_glob_matches(target, pattern) for pattern in self.globs)


def _glob_matches(target: str, pattern: str) -> bool:
    """Match a path against a glob, treating ``**`` as spanning separators.

    ``fnmatch`` already lets ``*`` cross ``/``, which is wrong for a single star
    but right for a double one. Normalising ``**/`` to ``*`` before matching
    keeps ``src/**/*.py`` working without a full glob engine.
    """
    normalised = pattern.replace("**/", "*").replace("**", "*")
    return fnmatch(target, normalised)


def parse_rule_frontmatter(text: str, *, path: str) -> RuleFile:
    """Parse a rule file into its globs and body.

    A file with no frontmatter is a valid, unscoped rule -- so the absence of a
    delimiter is not an error.

    Raises:
        ValueError: if the frontmatter block is opened but never closed.
    """
    lines = text.splitlines()
    if not lines or lines[0].strip() != _DELIMITER:
        return RuleFile(path=path, globs=(), body=text.strip())

    try:
        closing = next(
            index
            for index, line in enumerate(lines[1:], start=1)
            if line.strip() == _DELIMITER
        )
    except StopIteration:
        raise ValueError(
            f"{path}: frontmatter opened with '---' but never closed."
        ) from None

    globs = _parse_paths(lines[1:closing])
    body = "\n".join(lines[closing + 1 :]).strip()
    return RuleFile(path=path, globs=globs, body=body)


def _parse_paths(frontmatter: list[str]) -> tuple[str, ...]:
    """Extract the ``paths`` list, in either inline or block form."""
    globs: list[str] = []
    in_paths = False

    for raw in frontmatter:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        if stripped.startswith("paths:"):
            in_paths = True
            remainder = stripped[len("paths:") :].strip()
            if remainder.startswith("[") and remainder.endswith("]"):
                globs.extend(
                    _unquote(item)
                    for item in remainder[1:-1].split(",")
                    if item.strip()
                )
                in_paths = False
            continue

        if in_paths:
            if stripped.startswith("- "):
                globs.append(_unquote(stripped[2:]))
            else:
                # A sibling key ends the list.
                in_paths = False

    return tuple(glob for glob in globs if glob)


def _unquote(value: str) -> str:
    """Strip surrounding quotes and whitespace from a scalar."""
    return value.strip().strip("\"'").strip()


def rules_for(target: str, rules: tuple[RuleFile, ...]) -> tuple[RuleFile, ...]:
    """Return the rules that load when editing ``target``.

    This is what "loads conditionally" actually means: the rules whose globs
    match, in declaration order.
    """
    return tuple(rule for rule in rules if rule.matches(target))


__all__ = ["RuleFile", "parse_rule_frontmatter", "rules_for"]
