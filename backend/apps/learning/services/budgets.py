"""How much a workspace and a user may keep. More learned text is not better: stale or wrong notes
are followed as readily as good ones and crowd out the task, so each scope has hard limits and the
way to add past one is to retire or merge something first.

The checks only look at what a change adds. A change that does not grow a total is never refused,
so retiring, merging and shortening always work, even when the user's own edits put a scope over."""

# The harness injects the first 16,000 characters of AGENTS.md; more would never be seen.
AGENTS_MD_MAX = 16_000
# About ten pages of notes per scope: enough for a job's lasting facts, few enough that a search
# still finds the right one and the reviewer can read them all.
NOTES_MAX_COUNT = 40
NOTES_MAX_CHARS = 40_000
# Each skill's description is listed to the agent every turn, so the count is what costs context.
SKILLS_MAX = 20

# (what it counts, unit, what to do) for each budget, for the messages below.
_WORDS = {
    "notes_count": ("notes", "notes", "Retire or merge notes"),
    "notes_chars": ("notes", "characters", "Retire, merge or shorten notes"),
    "skills": ("skills", "skills", "Retire or merge skills"),
    "agents_md": ("AGENTS.md", "characters", "Shorten AGENTS.md"),
}


def _measures(kind: str, items: dict[str, str | None]) -> list[tuple[str, int, int]]:
    """(budget, size, limit) for one kind's items in one scope."""
    if kind == "note":
        return [("notes_count", len(items), NOTES_MAX_COUNT), ("notes_chars", sum(len(t or "") for t in items.values()), NOTES_MAX_CHARS)]
    if kind == "skill":
        return [("skills", len(items), SKILLS_MAX)]
    return [("agents_md", sum(len(t or "") for t in items.values()), AGENTS_MD_MAX)]


def over(kind: str, scope: str, items: dict[str, str | None], drop: list[str], add: tuple[str, str] | None) -> dict | None:
    """The first budget the change takes over its limit, as {budget, scope, used, after, limit}, or
    None. `items` is what the scope keeps of this kind now, by name; the change removes `drop` and
    then writes `add` (name, text), which replaces an item of the same name."""
    after = {k: v for k, v in items.items() if k not in drop}
    if add is not None:
        after[add[0]] = add[1]
    for (budget, used, limit), (_, size, _) in zip(_measures(kind, items), _measures(kind, after)):
        if size > limit and size > used:
            return {"budget": budget, "scope": scope, "used": used, "after": size, "limit": limit}
    return None


def usage(kind: str, items: dict[str, str | None]) -> dict[str, dict]:
    """{budget: {used, limit}} for one kind's items in one scope."""
    return {budget: {"used": size, "limit": limit} for budget, size, limit in _measures(kind, items)}


def message(found: dict, doing: str = "Accepting this", then: str = "then accept it again") -> str:
    what, unit, fix = _WORDS[found["budget"]]
    whose = "your notes and skills for every workspace" if found["scope"] == "user" else "this workspace"
    return (
        f"{doing} would take the {what} kept for {whose} to {found['after']:,} {unit}, over the limit of {found['limit']:,}. "
        f"{fix} first, {then}."
    )
