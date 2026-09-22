"""Choosing what goes on the resume, and recording why.

Selection is the only place tailoring happens. It reads a posting's extracted
requirements, scores every bullet in the master file by tag overlap, and returns
an ordered selection plus the reason each line was kept or dropped. Nothing
downstream is allowed to add text, so this module's output is the complete
description of the resume that will be rendered.

Two decisions worth stating.

Priority contributes a floor rather than a multiplier alone, so a posting whose
extraction came back thin still produces a sensible resume: with no tag matches
at all the ordering falls back to the priority the user assigned, which is the
resume he would have written by hand.

The page budget is enforced twice. Here it is a line estimate, which is a
heuristic and is occasionally wrong. After rendering, the real page count comes
out of the PDF, and the caller re-selects against a smaller budget if the
estimate was optimistic. Trusting the estimate alone is how a bullet silently
falls off page two.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

from shortlist.schema.canonical import JobPosting
from shortlist.schema.requirements import Requirements
from shortlist.tailor.master import Bullet, MasterResume, Role, SkillGroup, SummaryVariant

# What a tag match is worth, by where it appeared in the posting.
WEIGHT_REQUIRED = 1.0
WEIGHT_PREFERRED = 0.6
WEIGHT_DOMAIN = 0.8
WEIGHT_TECH_STACK = 0.4

PRIORITY_WEIGHT: dict[int, float] = {1: 1.0, 2: 0.85, 3: 0.7}
PRIORITY_FLOOR: dict[int, float] = {1: 1.2, 2: 0.6, 3: 0.0}

# Layout constants, shared with the renderer so the estimate and the render
# cannot disagree about how much fits.
# Calibrated against rendered output rather than guessed. A US Letter page at
# these margins and this font holds 47 text lines; the per-item figures are the
# measured cost of a heading, a role header and the space after a bullet. The
# estimate is only ever a starting point: the tailoring service renders, counts
# the real pages, and adjusts, because a character count cannot know where a
# page break will land.
CHARS_PER_BULLET_LINE = 108
CHARS_PER_SUMMARY_LINE = 112
CHARS_PER_SKILL_LINE = 104
LINES_PER_PAGE = 47.0
HEADER_LINES = 5.0
# Summary, skills, experience, education. A projects section makes it five,
# which Selection counts for itself rather than assuming.
BASE_SECTION_COUNT = 4
SECTION_HEADING_LINES = 1.8
ROLE_HEADER_LINES = 1.8
BULLET_SPACING_LINES = 0.18
DEFAULT_MAX_PAGES = 2


@dataclass(frozen=True, slots=True)
class PostingSignal:
    """Everything about a posting that selection is allowed to look at.

    Built from the normalized requirement lists, which are canonical skill ids
    by the time they land here. Comparing a bullet tag to a raw description
    string would match almost nothing, and would do it silently.
    """

    required_skills: frozenset[str] = frozenset()
    preferred_skills: frozenset[str] = frozenset()
    domain_tags: frozenset[str] = frozenset()
    tech_stack: frozenset[str] = frozenset()
    title_normalized: str = ""
    company: str = ""

    @classmethod
    def from_requirements(
        cls,
        requirements: Requirements | None,
        *,
        title_normalized: str = "",
        company: str = "",
    ) -> PostingSignal:
        if requirements is None:
            return cls(title_normalized=title_normalized, company=company)
        return cls(
            required_skills=frozenset(s.casefold() for s in requirements.required_skills),
            preferred_skills=frozenset(s.casefold() for s in requirements.preferred_skills),
            domain_tags=frozenset(t.casefold() for t in requirements.domain_tags),
            tech_stack=frozenset(t.casefold() for t in requirements.tech_stack),
            title_normalized=title_normalized,
            company=company,
        )

    @classmethod
    def from_posting(cls, posting: JobPosting) -> PostingSignal:
        return cls.from_requirements(
            posting.requirements,
            title_normalized=posting.title_normalized,
            company=posting.company,
        )

    @property
    def all_tags(self) -> frozenset[str]:
        return self.required_skills | self.preferred_skills | self.domain_tags | self.tech_stack

    @property
    def named_requirements(self) -> frozenset[str]:
        """The tags worth reporting back as unmatched.

        Required skills, preferred skills and domain tags are normalized against
        the controlled vocabulary before they reach here. ``tech_stack`` is not:
        it deliberately keeps the terms the vocabulary did not recognise, which
        is how that file grows, and those terms are words like "run" and "lake"
        as often as they are technologies. Reporting them as gaps on the
        resume would turn a useful list into noise.
        """
        return self.required_skills | self.preferred_skills | self.domain_tags

    @property
    def is_empty(self) -> bool:
        return not self.all_tags

    def match(self, tags: frozenset[str]) -> tuple[float, tuple[str, ...]]:
        """Weighted overlap, plus the tags that produced it.

        A tag counted once even when the posting lists it in two places. The
        highest weight wins, because a skill that is both required and in the
        tech stack is one skill, not two.
        """
        if not tags:
            return 0.0, ()
        total = 0.0
        matched: list[str] = []
        for tag in sorted(tags):
            weight = 0.0
            if tag in self.required_skills:
                weight = WEIGHT_REQUIRED
            elif tag in self.domain_tags:
                weight = WEIGHT_DOMAIN
            elif tag in self.preferred_skills:
                weight = WEIGHT_PREFERRED
            elif tag in self.tech_stack:
                weight = WEIGHT_TECH_STACK
            if weight > 0.0:
                total += weight
                matched.append(tag)
        return total, tuple(matched)


@dataclass(frozen=True, slots=True)
class BulletChoice:
    bullet_id: str
    role_id: str
    text: str
    score: float
    match_score: float
    priority: int
    matched_tags: tuple[str, ...]
    locked: bool
    kept: bool
    reason: str

    @property
    def estimated_lines(self) -> float:
        return _lines_for(self.text, CHARS_PER_BULLET_LINE) + BULLET_SPACING_LINES


@dataclass(frozen=True, slots=True)
class RoleSelection:
    role_id: str
    header: str
    clients: str | None
    kept: tuple[BulletChoice, ...]
    dropped: tuple[BulletChoice, ...]
    # Carried from the master file so the renderer can put projects under their
    # own heading without going back to look it up.
    kind: str = "role"
    link: str | None = None

    @property
    def estimated_lines(self) -> float:
        base = ROLE_HEADER_LINES + (1.0 if self.clients else 0.0)
        return base + sum(b.estimated_lines for b in self.kept)


@dataclass(frozen=True, slots=True)
class SkillGroupSelection:
    name: str
    items: tuple[str, ...]
    matched_items: tuple[str, ...]
    matched_tags: frozenset[str]
    match_score: float

    @property
    def rendered_line(self) -> str:
        return f"{self.name}: {', '.join(self.items)}"

    @property
    def estimated_lines(self) -> float:
        return _lines_for(self.rendered_line, CHARS_PER_SKILL_LINE)


@dataclass(frozen=True, slots=True)
class VariantChoice:
    variant_id: str
    text: str
    score: float
    matched_tags: tuple[str, ...]
    reason: str

    @property
    def estimated_lines(self) -> float:
        return _lines_for(self.text, CHARS_PER_SUMMARY_LINE)


@dataclass(frozen=True, slots=True)
class Selection:
    """The complete description of one tailored resume."""

    summary: VariantChoice
    roles: tuple[RoleSelection, ...]
    skills: tuple[SkillGroupSelection, ...]
    line_budget: float
    matched_tags: tuple[str, ...] = ()
    unmatched_posting_tags: tuple[str, ...] = ()
    considered_variants: tuple[VariantChoice, ...] = field(default=())
    # Projects the master file holds that this resume does not show, with the
    # reason, so the tailoring diff can say which and why rather than leaving
    # a reader to notice one is missing.
    omitted_projects: tuple[tuple[str, str], ...] = ()

    @property
    def section_count(self) -> int:
        """How many section headings this resume will have.

        The fit loop turns a line budget into a page count, and a heading it did
        not count for is a line of drift per render. Projects are optional, so
        this is measured rather than assumed.
        """
        has_projects = any(role.kind == "project" for role in self.roles)
        return BASE_SECTION_COUNT + (1 if has_projects else 0)

    @property
    def positions(self) -> tuple[RoleSelection, ...]:
        return tuple(r for r in self.roles if r.kind != "project")

    @property
    def projects(self) -> tuple[RoleSelection, ...]:
        return tuple(r for r in self.roles if r.kind == "project")

    @property
    def render_order(self) -> tuple[RoleSelection, ...]:
        """Positions then projects, which is the order the document is written in.

        The renderer emits two sections and the PDF readback walks the bullets
        forward with a single cursor, so anything deriving an expected order has
        to use this rather than the order the file happens to list things in. A
        project sitting between two jobs in the YAML made the readback report
        every bullet after it as out of order, and the bug was in the disagreement
        rather than in either half.
        """
        return self.positions + self.projects

    @property
    def kept_bullets(self) -> tuple[BulletChoice, ...]:
        return tuple(b for role in self.render_order for b in role.kept)

    @property
    def dropped_bullets(self) -> tuple[BulletChoice, ...]:
        return tuple(b for role in self.render_order for b in role.dropped)

    @property
    def estimated_lines(self) -> float:
        return (
            HEADER_LINES
            + self.section_count * SECTION_HEADING_LINES
            + self.summary.estimated_lines
            + sum(g.estimated_lines for g in self.skills)
            + sum(r.estimated_lines for r in self.roles)
        )

    @property
    def fits(self) -> bool:
        return self.estimated_lines <= self.line_budget


def _lines_for(text: str, chars_per_line: int) -> float:
    if not text:
        return 0.0
    return float(max(1, math.ceil(len(text) / chars_per_line)))


def score_bullet(bullet: Bullet, signal: PostingSignal) -> tuple[float, tuple[str, ...]]:
    match_score, matched = signal.match(bullet.tag_set)
    weight = PRIORITY_WEIGHT.get(bullet.priority, 0.7)
    floor = PRIORITY_FLOOR.get(bullet.priority, 0.0)
    return match_score * weight + floor, matched


def choose_variant(
    master: MasterResume, signal: PostingSignal
) -> tuple[VariantChoice, tuple[VariantChoice, ...]]:
    """Pick exactly one summary. Never blend two, because the blend is new prose."""
    scored: list[VariantChoice] = []
    for variant in master.summary_variants:
        score, matched = signal.match(variant.tag_set)
        reason = (
            f"matched {len(matched)} posting tags: {', '.join(matched)}"
            if matched
            else "no tag overlap with the posting"
        )
        scored.append(
            VariantChoice(
                variant_id=variant.id,
                text=variant.text,
                score=score,
                matched_tags=matched,
                reason=reason,
            )
        )

    ordered = sorted(scored, key=lambda v: (-v.score, v.variant_id))
    best = ordered[0]
    if best.score <= 0.0:
        fallback = _as_choice(master.default_variant, signal)
        chosen = replace(
            fallback,
            reason=(
                "no summary variant overlapped the posting tags, so the default variant "
                f"{master.default_variant.id!r} was used"
            ),
        )
        return chosen, tuple(ordered)

    runner_up = ordered[1] if len(ordered) > 1 else None
    margin = f", ahead of {runner_up.variant_id} at {runner_up.score:.1f}" if runner_up else ""
    chosen = replace(
        best,
        reason=f"highest tag overlap at {best.score:.1f}{margin}: {', '.join(best.matched_tags)}",
    )
    return chosen, tuple(ordered)


def _as_choice(variant: SummaryVariant, signal: PostingSignal) -> VariantChoice:
    score, matched = signal.match(variant.tag_set)
    return VariantChoice(
        variant_id=variant.id,
        text=variant.text,
        score=score,
        matched_tags=matched,
        reason="",
    )


def order_skills(master: MasterResume, signal: PostingSignal) -> tuple[SkillGroupSelection, ...]:
    """Reorder groups and the items inside them so matched skills read first.

    Nothing is added and nothing is removed. A recruiter scanning the first line
    of each group should see the words the posting used, and an ATS keyword
    parser does not care about order at all, which is why this is presentation
    rather than a scoring lever.
    """
    selections: list[tuple[int, SkillGroupSelection]] = []
    for index, group in enumerate(master.skills):
        scored_items: list[tuple[float, int, str, bool]] = []
        group_score = 0.0
        group_tags: set[str] = set()
        for item_index, item in enumerate(group.items):
            score, matched = signal.match(item.tag_set)
            group_score += score
            group_tags.update(matched)
            scored_items.append((score, item_index, item.name, bool(matched)))
        ordered_items = sorted(scored_items, key=lambda t: (-t[0], t[1]))
        selections.append(
            (
                index,
                SkillGroupSelection(
                    name=group.name,
                    items=tuple(name for _, _, name, _ in ordered_items),
                    matched_items=tuple(name for _, _, name, hit in ordered_items if hit),
                    matched_tags=frozenset(group_tags),
                    match_score=group_score,
                ),
            )
        )

    ordered = sorted(selections, key=lambda pair: (-pair[1].match_score, pair[0]))
    return tuple(selection for _, selection in ordered)


def _select_role(
    role: Role, signal: PostingSignal, *, allowance: int
) -> tuple[RoleSelection, list[BulletChoice]]:
    locked = set(role.locked_bullets)
    scored: list[BulletChoice] = []
    for bullet in role.bullets:
        score, matched = score_bullet(bullet, signal)
        scored.append(
            BulletChoice(
                bullet_id=bullet.id,
                role_id=role.id,
                text=bullet.text,
                score=score,
                match_score=score - PRIORITY_FLOOR.get(bullet.priority, 0.0),
                priority=bullet.priority,
                matched_tags=matched,
                locked=bullet.id in locked,
                kept=False,
                reason="",
            )
        )

    file_order = {bullet.id: i for i, bullet in enumerate(role.bullets)}
    ranked = sorted(scored, key=lambda b: (not b.locked, -b.score, file_order[b.bullet_id]))
    cap = max(role.min_bullets, min(role.max_bullets, allowance))
    cap = max(cap, len(locked))

    kept: list[BulletChoice] = []
    spare: list[BulletChoice] = []
    for choice in ranked:
        if len(kept) < cap or choice.locked:
            kept.append(replace(choice, kept=True, reason=_keep_reason(choice)))
        else:
            spare.append(choice)

    # Restore file order among the kept bullets. The user wrote them in the order
    # he wants them read; ranking decides membership, not sequence.
    kept.sort(key=lambda b: file_order[b.bullet_id])
    dropped = [
        replace(c, kept=False, reason=_drop_reason(c, cap))
        for c in sorted(spare, key=lambda b: -b.score)
    ]
    selection = RoleSelection(
        role_id=role.id,
        header=role.header_line(),
        clients=role.clients,
        kind=role.kind,
        link=role.link,
        kept=tuple(kept),
        dropped=tuple(dropped),
    )
    trimmable = [b for b in kept if not b.locked]
    trimmable.sort(key=lambda b: (b.score, -file_order[b.bullet_id]))
    return selection, trimmable


def _keep_reason(choice: BulletChoice) -> str:
    if choice.locked and not choice.matched_tags:
        return "locked bullet, always included"
    if choice.locked:
        return f"locked bullet; also matched {', '.join(choice.matched_tags)}"
    if choice.matched_tags:
        return f"matched {', '.join(choice.matched_tags)}"
    return f"no tag overlap; kept on priority {choice.priority}"


def _drop_reason(choice: BulletChoice, cap: int) -> str:
    if choice.matched_tags:
        return (
            f"matched {', '.join(choice.matched_tags)} but ranked below the top {cap} for this role"
        )
    return f"no tag overlap with the posting, priority {choice.priority}"


def select(
    master: MasterResume,
    signal: PostingSignal,
    *,
    max_pages: int = DEFAULT_MAX_PAGES,
    line_budget: float | None = None,
    bullet_allowance: int | None = None,
) -> Selection:
    """Build one complete selection for one posting.

    ``line_budget`` overrides the page count and is what the fit loop drives:
    after measuring a rendered PDF it knows how many lines it actually has, which
    is a finer instrument than a page count and is the unit the trimming works
    in. ``bullet_allowance`` caps the bullets per role below the role's own
    maximum, for a caller that wants a deliberately short resume.
    """
    budget = float(line_budget) if line_budget is not None else float(max_pages) * LINES_PER_PAGE
    allowance = (
        bullet_allowance
        if bullet_allowance is not None
        else max(r.max_bullets for r in master.experience)
    )

    summary, considered = choose_variant(master, signal)
    skills = order_skills(master, signal)

    roles: list[RoleSelection] = []
    trimmable: list[BulletChoice] = []
    for role in master.experience:
        selection, role_trimmable = _select_role(role, signal, allowance=allowance)
        roles.append(selection)
        trimmable.extend(role_trimmable)

    kept_roles, omitted = _choose_projects(tuple(roles), master.max_projects)
    shown = {role.role_id for role in kept_roles}
    trimmable = [b for b in trimmable if b.role_id in shown]

    result = _assemble(
        summary,
        kept_roles,
        skills,
        budget=budget,
        signal=signal,
        considered=considered,
        omitted=omitted,
    )

    # Trim the weakest unlocked bullet until the estimate fits. Weakest first,
    # and never below a role's stated minimum, so a role cannot be emptied out
    # by a posting that happens to match nothing it contains.
    trimmable.sort(key=lambda b: b.score)
    while not result.fits and trimmable:
        victim = trimmable.pop(0)
        trimmed = _drop_bullet(result.roles, victim, master)
        if trimmed is None:
            continue
        result = _assemble(
            summary,
            trimmed,
            skills,
            budget=budget,
            signal=signal,
            considered=considered,
            omitted=omitted,
        )
    return result


def _choose_projects(
    roles: tuple[RoleSelection, ...], max_projects: int
) -> tuple[tuple[RoleSelection, ...], tuple[tuple[str, str], ...]]:
    """Keep every position, and the projects that best fit this posting.

    A project's relevance is the sum of its kept bullets' match scores, which
    is the same evidence the bullets were chosen on. Ties fall to file order,
    so two projects the posting cares equally little about come out in the
    order he wrote them rather than an order that changes between runs.

    Positions are never dropped here. A job is a fact about the career and
    leaving one out is the kind of editing a person does, not a tailoring
    engine.
    """
    projects = [r for r in roles if r.kind == "project"]
    if len(projects) <= max_projects:
        return roles, ()

    order = {r.role_id: i for i, r in enumerate(roles)}
    relevance = {r.role_id: sum(b.match_score for b in r.kept) for r in projects}
    ranked = sorted(projects, key=lambda r: (-relevance[r.role_id], order[r.role_id]))
    chosen = {r.role_id for r in ranked[:max_projects]}

    kept = tuple(r for r in roles if r.kind != "project" or r.role_id in chosen)
    weakest_shown = min(relevance[r] for r in chosen) if chosen else 0.0
    omitted = tuple(
        (
            r.role_id,
            f"left off: matched this posting at {relevance[r.role_id]:.2f}, below the "
            f"{weakest_shown:.2f} of the weakest project shown, with max_projects at "
            f"{max_projects}",
        )
        for r in ranked[max_projects:]
    )
    return kept, omitted


def _drop_bullet(
    roles: tuple[RoleSelection, ...], victim: BulletChoice, master: MasterResume
) -> tuple[RoleSelection, ...] | None:
    out: list[RoleSelection] = []
    changed = False
    for role in roles:
        if role.role_id != victim.role_id:
            out.append(role)
            continue
        source = master.role(role.role_id)
        minimum = source.min_bullets if source else 1
        if len(role.kept) <= minimum:
            return None
        kept = tuple(b for b in role.kept if b.bullet_id != victim.bullet_id)
        if len(kept) == len(role.kept):
            return None
        dropped = (
            *role.dropped,
            replace(victim, kept=False, reason="cut to hold the two page budget"),
        )
        out.append(replace(role, kept=kept, dropped=dropped))
        changed = True
    return tuple(out) if changed else None


def _assemble(
    summary: VariantChoice,
    roles: tuple[RoleSelection, ...],
    skills: tuple[SkillGroupSelection, ...],
    *,
    budget: float,
    signal: PostingSignal,
    considered: tuple[VariantChoice, ...],
    omitted: tuple[tuple[str, str], ...] = (),
) -> Selection:
    matched: set[str] = set(summary.matched_tags)
    for role in roles:
        for bullet in role.kept:
            matched.update(bullet.matched_tags)
    for group in skills:
        matched.update(group.matched_tags)
    unmatched = sorted(signal.named_requirements - matched)
    return Selection(
        summary=summary,
        roles=roles,
        skills=skills,
        line_budget=budget,
        matched_tags=tuple(sorted(matched)),
        unmatched_posting_tags=tuple(unmatched),
        considered_variants=considered,
        omitted_projects=omitted,
    )


def group_names(master: MasterResume) -> tuple[str, ...]:
    return tuple(group.name for group in master.skills)


def rendered_skill_groups(master: MasterResume) -> tuple[SkillGroup, ...]:
    return master.skills
