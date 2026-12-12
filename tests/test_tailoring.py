"""The tailoring engine, and the boundary it is not allowed to cross.

``test_tailoring_never_invents_content`` is the reason this file exists. Every
other test here supports it: the corpus builder gives it real postings, the
splitter tests make sure the comparison it performs is meaningful, and the
mutation tests prove it fails when it should, which is the only way to know a
guard is doing anything at all.

If someone later adds a "rephrase this bullet for the job" feature, these fail.
That is the point, and it is worth saying out loud in the file rather than only
in a commit message, because the next person to look at a red build here will be
tempted to loosen the assertion rather than delete the feature.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import pytest
import yaml

from shortlist.adapters.aggregators import (
    ArbeitnowAdapter,
    HimalayasAdapter,
    RemoteOkAdapter,
    RemotiveAdapter,
)
from shortlist.adapters.ats import (
    AshbyAdapter,
    AtsTarget,
    GreenhouseAdapter,
    LeverAdapter,
    RecruiteeAdapter,
    SmartRecruitersAdapter,
    WorkableAdapter,
)
from shortlist.extract.normalize import normalize_requirements
from shortlist.extract.providers import VocabularyExtractor
from shortlist.extract.vocabulary import SkillVocabulary, load_vocabulary
from shortlist.normalize.posting import normalize_posting
from shortlist.schema.canonical import JobPosting
from shortlist.schema.enums import SourceTier
from shortlist.schema.raw import RawPosting
from shortlist.settings import Settings
from shortlist.tailor import pdf as pdf_module
from shortlist.tailor.ats import scan_docx
from shortlist.tailor.master import MasterResume, load_master_resume
from shortlist.tailor.pdf import (
    convert_to_pdf,
    find_soffice,
    invented_sentences,
    profile_url,
    read_pdf,
    reflow,
    stream_mismatch,
    validate_pdf,
)
from shortlist.tailor.render_docx import identity_lines_for, render_resume
from shortlist.tailor.select import PostingSignal, select
from shortlist.tailor.sentences import normalize_line, sentence_key, split_sentences
from shortlist.tailor.service import TailoringError, TailoringService, selection_text
from shortlist.testing import ReplayTransport
from tests.conftest import private_config

CONFIG = Path("config")
MASTER = private_config("master_resume")
GOLDEN = Path("tests/golden/scorer_golden_set.yaml")
NOW = datetime(2026, 9, 14, 12, tzinfo=UTC)
CORPUS_FLOOR = 50
GOLDEN_ENTRIES: list[dict[str, Any]] = []

needs_libreoffice = pytest.mark.skipif(
    find_soffice() is None, reason="LibreOffice is required to produce a PDF"
)


# --- corpus ---------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
def golden_entries() -> list[dict[str, Any]]:
    """Read the golden set once, synchronously.

    The corpus fixture is async, and reading a file inside a coroutine blocks
    the loop. It does not matter much in a test, and the lint that catches it is
    the same lint that keeps it from happening in the pipeline.
    """
    GOLDEN_ENTRIES[:] = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))["postings"]
    return GOLDEN_ENTRIES


@pytest.fixture(scope="module")
def master() -> MasterResume:
    return load_master_resume(MASTER)


@pytest.fixture(scope="module")
def vocabulary() -> SkillVocabulary:
    return load_vocabulary(CONFIG / "skills.yaml")


async def _from_golden(vocabulary: SkillVocabulary) -> list[JobPosting]:
    extractor = VocabularyExtractor(vocabulary)
    out: list[JobPosting] = []
    for entry in GOLDEN_ENTRIES:
        raw = RawPosting(
            adapter="golden",
            source_tier=SourceTier.ATS,
            fetched_at=NOW,
            company=entry["company"],
            title=entry["title"],
            apply_url=f"https://boards.greenhouse.io/golden/jobs/{entry['id']}",
            location_raw=entry["location"],
            description_raw=entry["description"],
            posted_at=NOW - timedelta(days=int(entry.get("posted_days_ago", 1))),
        )
        posting = normalize_posting(raw, now=NOW)
        posting.requirements = await _extract(extractor, posting, vocabulary)
        out.append(posting)
    return out


async def _extract(
    extractor: VocabularyExtractor, posting: JobPosting, vocabulary: SkillVocabulary
) -> Any:
    output = await extractor.extract(
        title=posting.title,
        company=posting.company_raw,
        location=posting.location.display,
        description=posting.description_raw,
    )
    return normalize_requirements(output.requirements, vocabulary)


async def _from_fixtures(
    settings: Settings, transport: ReplayTransport, vocabulary: SkillVocabulary
) -> list[JobPosting]:
    """Every posting the recorded fixtures carry, normalized and extracted.

    Real responses in shape and in content, which is what makes the corpus
    something other than a handful of strings written to make a test pass.
    """
    adapters: list[Any] = [
        GreenhouseAdapter(
            [AtsTarget("Anthropic", "anthropic"), AtsTarget("Databricks", "databricks")],
            settings=settings,
            transport=transport,
        ),
        LeverAdapter([AtsTarget("Scale AI", "scale")], settings=settings, transport=transport),
        AshbyAdapter([AtsTarget("Ramp", "ramp")], settings=settings, transport=transport),
        WorkableAdapter([AtsTarget("Tecton", "tecton")], settings=settings, transport=transport),
        RecruiteeAdapter([AtsTarget("Chalk", "chalk")], settings=settings, transport=transport),
        SmartRecruitersAdapter(
            [AtsTarget("Verizon", "verizon")], settings=settings, transport=transport
        ),
        RemotiveAdapter(settings=settings, transport=transport),
        RemoteOkAdapter(settings=settings, transport=transport),
        ArbeitnowAdapter(settings=settings, transport=transport),
        HimalayasAdapter(settings=settings, transport=transport),
    ]
    extractor = VocabularyExtractor(vocabulary)
    out: list[JobPosting] = []
    seen: set[str] = set()
    for adapter in adapters:
        result = await adapter.fetch()
        for raw in result.postings:
            posting = normalize_posting(raw, now=NOW)
            if str(posting.id) in seen:
                continue
            seen.add(str(posting.id))
            posting.requirements = await _extract(extractor, posting, vocabulary)
            out.append(posting)
    return out


@pytest.fixture
async def corpus(
    settings: Settings, transport: ReplayTransport, vocabulary: SkillVocabulary
) -> list[JobPosting]:
    postings = await _from_golden(vocabulary) + await _from_fixtures(
        settings, transport, vocabulary
    )
    assert len(postings) >= CORPUS_FLOOR, (
        f"the no-invention test is specified against 50 real postings and the corpus built "
        f"{len(postings)}. Do not lower the floor; add fixtures."
    )
    return postings


# --- the boundary ---------------------------------------------------------


@needs_libreoffice
async def test_tailoring_never_invents_content(
    corpus: list[JobPosting], master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    """Every sentence on every generated resume came out of the master file.

    Checked two independent ways on every document, because one check can be
    satisfied by a renderer that lies to itself. ``stream_mismatch`` compares the
    finished PDF against what the renderer recorded writing; ``invented_sentences``
    ignores the renderer entirely and compares the PDF against the master file.
    A rephrasing feature would have to defeat both.
    """
    service = TailoringService(master, vocabulary, artifact_dir=tmp_path)
    checked = 0
    for posting in corpus:
        result = service.tailor(posting, out_dir=tmp_path / str(posting.id))
        pdf_text = read_pdf(result.pdf_path)

        divergence = stream_mismatch(pdf_text, result.manifest)
        assert divergence is None, f"{posting.company} {posting.title!r}: {divergence}"

        invented = invented_sentences(pdf_text, master, result.selection)
        assert not invented, (
            f"{posting.company} {posting.title!r} produced sentences that are not in "
            f"{MASTER}: {list(invented)[:3]}"
        )
        assert result.validation.ok, result.validation.failure_report()
        checked += 1

    assert checked >= CORPUS_FLOOR


@needs_libreoffice
async def test_the_no_invention_guard_fails_when_a_bullet_is_rephrased(
    corpus: list[JobPosting], master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    """A guard nobody has seen fail is a guard nobody should trust.

    The mutation is exactly the feature the constraint exists to prevent: a
    bullet rewritten to mention the posting's own words. It changes no number
    and reads perfectly well, which is why it has to be caught mechanically.
    """
    posting = corpus[0]
    selection = select(master, PostingSignal.from_posting(posting))

    first_role = selection.roles[0]
    original = first_role.kept[0]
    rephrased = replace(
        original,
        text=original.text.replace("Built and operate", "Designed, built and now operate"),
    )
    assert rephrased.text != original.text, "the mutation must actually change the text"
    mutated_role = replace(first_role, kept=(rephrased, *first_role.kept[1:]))
    mutated = replace(selection, roles=(mutated_role, *selection.roles[1:]))

    docx = tmp_path / "mutated.docx"
    manifest = render_resume(mutated, identity_lines_for(master), docx)
    pdf = convert_to_pdf(docx, tmp_path)
    pdf_text = read_pdf(pdf)

    # The renderer recorded what it wrote, so the stream check agrees with it.
    assert stream_mismatch(pdf_text, manifest) is None
    # The master file did not change, so the independent check catches it.
    assert invented_sentences(pdf_text, master, mutated), (
        "a rephrased bullet reached the PDF and the guard did not notice"
    )


@needs_libreoffice
async def test_a_dropped_bullet_is_caught_rather_than_shipped(
    corpus: list[JobPosting], master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    """The other failure mode: content that silently goes missing.

    A page break bug that eats a bullet leaves a resume that still looks
    finished. Validation compares against the selection rather than against the
    document, so a missing bullet is a failure rather than a shorter resume.
    """
    posting = corpus[0]
    service = TailoringService(master, vocabulary, artifact_dir=tmp_path)
    result = service.tailor(posting, out_dir=tmp_path / "ok")

    role = result.selection.roles[0]
    claimed = replace(role, kept=(*role.kept, role.dropped[0]))
    overclaiming = replace(result.selection, roles=(claimed, *result.selection.roles[1:]))

    validation = validate_pdf(result.pdf_path, overclaiming, result.manifest, master)
    assert not validation.ok
    assert role.dropped[0].bullet_id in validation.missing_bullets


# --- master file validation ----------------------------------------------


def test_the_master_file_holds_more_than_fits_on_two_pages(master: MasterResume) -> None:
    per_role_cap = sum(role.max_bullets for role in master.experience)
    assert len(master.all_bullets) > per_role_cap, (
        "the master file must hold more bullets than any one resume can show, or there is "
        "nothing for tailoring to choose between"
    )
    assert len(master.all_bullets) >= 30


def test_an_em_dash_in_the_master_file_is_rejected_at_load(tmp_path: Path) -> None:
    source = yaml.safe_load(MASTER.read_text(encoding="utf-8"))
    source["experience"][0]["bullets"][0]["text"] = (
        "Built and operate the ML platform \u2014 on Azure Databricks, Delta Lake and MLflow."
    )
    path = tmp_path / "master.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    with pytest.raises(ValueError, match="dash"):
        load_master_resume(path, validate_tags=False)


def test_a_typo_in_a_tag_is_rejected_rather_than_silently_matching_nothing(
    tmp_path: Path, settings: Settings
) -> None:
    source = yaml.safe_load(MASTER.read_text(encoding="utf-8"))
    source["experience"][0]["bullets"][0]["tags"] = ["mlopz"]
    path = tmp_path / "master.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    with pytest.raises(ValueError, match="mlopz"):
        load_master_resume(path, settings=settings)


def test_locking_a_bullet_that_does_not_exist_is_rejected(tmp_path: Path) -> None:
    source = yaml.safe_load(MASTER.read_text(encoding="utf-8"))
    source["experience"][0]["locked_bullets"] = ["wmt-does-not-exist"]
    path = tmp_path / "master.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    with pytest.raises(ValueError, match="wmt-does-not-exist"):
        load_master_resume(path, validate_tags=False)


def test_repeated_bullet_ids_are_rejected_because_provenance_keys_on_them(tmp_path: Path) -> None:
    source = yaml.safe_load(MASTER.read_text(encoding="utf-8"))
    # Montclair locks nothing, so the only rule this can trip is the global one.
    source["experience"][3]["bullets"][0]["id"] = source["experience"][0]["bullets"][0]["id"]
    path = tmp_path / "master.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_master_resume(path, validate_tags=False)


def test_exactly_one_summary_variant_is_the_default(master: MasterResume) -> None:
    assert sum(1 for v in master.summary_variants if v.default) == 1
    assert master.default_variant.id == "platform"


# --- selection ------------------------------------------------------------


def test_a_locked_bullet_survives_a_posting_that_matches_nothing_in_it(
    master: MasterResume,
) -> None:
    """Locked means locked within its role, and every position is always shown.

    A project can be left off a resume that has no use for it, and its locked
    bullet goes with it: locking a bullet pins it to its project, it does not
    pin the project to the page. A position is never left off.
    """
    selection = select(master, PostingSignal(domain_tags=frozenset({"robotics"})))
    kept = {b.bullet_id for b in selection.kept_bullets}
    shown = {role.role_id for role in selection.roles}

    for role in master.experience:
        if role.kind != "project":
            assert role.id in shown, f"position {role.id} was left off"
        if role.id in shown:
            for locked in role.locked_bullets:
                assert locked in kept, f"{locked} is locked in a shown role and was dropped"


def test_only_the_most_relevant_projects_are_shown(master: MasterResume) -> None:
    """Five projects in the file, three on any one resume, chosen by the posting."""
    projects = [r for r in master.experience if r.kind == "project"]
    if len(projects) <= master.max_projects:
        pytest.skip("this master file holds no more projects than fit")

    evaluation = select(master, PostingSignal(domain_tags=frozenset({"llm_eval", "agent_eval"})))
    analytics = select(
        master,
        PostingSignal(required_skills=frozenset({"dbt", "sql", "data_modeling", "data_quality"})),
    )
    for selection in (evaluation, analytics):
        assert len(selection.projects) == master.max_projects
        assert len(selection.omitted_projects) == len(projects) - master.max_projects
        for _role_id, reason in selection.omitted_projects:
            assert "left off" in reason and "max_projects" in reason

    # And the choice depends on the posting: two different postings, two
    # different sets, or the selection is decoration.
    assert {r.role_id for r in evaluation.projects} != {r.role_id for r in analytics.projects}


def test_the_summary_variant_follows_the_posting(master: MasterResume) -> None:
    pricing = select(master, PostingSignal(domain_tags=frozenset({"pricing", "retail"})))
    evaluation = select(master, PostingSignal(domain_tags=frozenset({"llm_eval", "agent_eval"})))
    platform = select(master, PostingSignal(domain_tags=frozenset({"mlops", "platform"})))
    assert pricing.summary.variant_id == "pricing"
    assert evaluation.summary.variant_id == "evaluation"
    assert platform.summary.variant_id == "platform"


def test_a_posting_with_no_extracted_tags_falls_back_to_the_default_variant(
    master: MasterResume,
) -> None:
    selection = select(master, PostingSignal())
    assert selection.summary.variant_id == master.default_variant.id
    assert "default" in selection.summary.reason


def test_skills_are_reordered_and_never_added_to(master: MasterResume) -> None:
    signal = PostingSignal(required_skills=frozenset({"kubernetes", "terraform", "docker"}))
    selection = select(master, signal)

    rendered = {name for group in selection.skills for name in group.items}
    assert rendered == set(master.allowed_skill_items()), "reordering must not add or drop a skill"

    for group in master.skills:
        chosen = next(g for g in selection.skills if g.name == group.name)
        assert sorted(chosen.items) == sorted(item.name for item in group.items)

    first = selection.skills[0]
    assert first.name == "MLOps and Deployment"
    assert first.items[0] in {"Docker", "Kubernetes", "Terraform"}


def test_every_kept_bullet_carries_a_reason(master: MasterResume) -> None:
    selection = select(master, PostingSignal(required_skills=frozenset({"python"})))
    for bullet in selection.kept_bullets:
        assert bullet.reason
    for bullet in selection.dropped_bullets:
        assert bullet.reason


def test_bullets_render_in_the_order_the_user_wrote_them(master: MasterResume) -> None:
    """Ranking decides membership. The file decides sequence.

    A resume reordered by match score reads as a machine wrote it, because the
    strongest bullet for a keyword is rarely the one a person would open with.
    """
    selection = select(master, PostingSignal(required_skills=frozenset({"power_bi", "tableau"})))
    for role_selection in selection.roles:
        source = master.role(role_selection.role_id)
        assert source is not None
        order = [b.id for b in source.bullets]
        kept = [b.bullet_id for b in role_selection.kept]
        assert kept == sorted(kept, key=order.index)


def test_a_tighter_budget_drops_the_weakest_bullet_first(master: MasterResume) -> None:
    signal = PostingSignal(required_skills=frozenset({"python", "spark"}))
    roomy = select(master, signal, line_budget=400.0)
    tight = select(master, signal, line_budget=70.0)

    assert len(tight.kept_bullets) < len(roomy.kept_bullets)
    dropped = {b.bullet_id for b in roomy.kept_bullets} - {b.bullet_id for b in tight.kept_bullets}
    assert dropped, "a tighter budget must actually drop something"

    # Within a role, and not across the file. Selection is per role: each one
    # keeps its own best down to its own min_bullets, so a weak bullet kept to
    # satisfy a one-bullet minimum in a short entry legitimately scores below a
    # strong one dropped from a role that ran out of slots. Comparing globally
    # asserts a property the selector has never had, and it only passed while
    # every role happened to be long enough to hide the difference.
    for role in tight.roles:
        kept = [b.score for b in role.kept if not b.locked]
        source = master.role(role.role_id)
        assert source is not None
        floor = min(source.min_bullets, len(source.bullets))
        if len(role.kept) <= floor or not kept:
            continue
        gone = [
            b.score
            for b in next(r for r in roomy.roles if r.role_id == role.role_id).kept
            if b.bullet_id in dropped
        ]
        if gone:
            assert min(kept) >= max(gone) - 1e-9, (
                f"{role.role_id} dropped a stronger bullet than one it kept"
            )


def test_a_role_is_never_emptied_by_the_page_budget(master: MasterResume) -> None:
    selection = select(master, PostingSignal(), line_budget=30.0)
    for role_selection in selection.roles:
        source = master.role(role_selection.role_id)
        assert source is not None
        assert len(role_selection.kept) >= min(source.min_bullets, len(source.bullets))


# --- sentence handling ----------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Lifted sell-through by 4.6%. Next one.", 2),
        ("Drove $5.5M in revenue and $2.3M after.", 1),
        ("MS in Data Science. Held a 99.9% SLA.", 2),
        ("Worked across the U.S. and shipped it.", 1),
        ("Processing 50TB+ datasets for Fortune 500 clients.", 1),
    ],
)
def test_the_splitter_does_not_break_numbers_or_abbreviations(text: str, expected: int) -> None:
    assert len(split_sentences(text)) == expected


def test_normalization_folds_what_a_pdf_does_to_text() -> None:
    assert normalize_line("red‑teaming now") == "red-teaming now"
    assert normalize_line("•  Built the thing") == "Built the thing"
    assert sentence_key("Built the thing.") == sentence_key("built   the thing")


def test_reflow_rejoins_a_word_broken_across_a_line() -> None:
    assert "red-teaming" in reflow("adversarial prompting, red-\nteaming, LLM-as-a-judge")
    assert "one two" in reflow("one\ntwo")


def test_every_master_sentence_survives_a_round_trip(master: MasterResume) -> None:
    """The comparison the guard makes has to be stable on the input it is given.

    A splitter that turns one master bullet into fragments would make the guard
    pass for the wrong reason, so the sentences are re-split from the joined
    text and have to come back unchanged.
    """
    for bullet in master.all_bullets:
        sentences = split_sentences(bullet.text)
        rejoined = " ".join(sentences)
        assert split_sentences(rejoined) == sentences


# --- rendering and validation --------------------------------------------


@needs_libreoffice
def test_the_rendered_pdf_has_selectable_text_and_fits_two_pages(
    master: MasterResume, tmp_path: Path
) -> None:
    selection = select(master, PostingSignal(domain_tags=frozenset({"mlops"})))
    docx = tmp_path / "r.docx"
    manifest = render_resume(selection, identity_lines_for(master), docx)
    pdf = convert_to_pdf(docx, tmp_path)
    validation = validate_pdf(pdf, selection, manifest, master)

    assert validation.characters > 2000, "an ATS cannot read a PDF with no text layer"
    assert validation.page_count <= 2
    assert validation.ok, validation.failure_report()


# --- ATS structure ------------------------------------------------------------


def test_the_rendered_docx_passes_the_ats_structural_scan(
    master: MasterResume, tmp_path: Path
) -> None:
    """The renderer promises none of the constructs a parser trips on. Check it."""
    selection = select(master, PostingSignal(domain_tags=frozenset({"mlops"})))
    docx = tmp_path / "r.docx"
    render_resume(selection, identity_lines_for(master), docx)

    scan = scan_docx(docx)
    assert scan.clean, [f"{i.kind}: {i.detail}" for i in scan.issues]
    assert scan.fonts == ("Calibri",), scan.fonts
    assert scan.paragraphs > 20


def test_role_dates_use_a_hyphen_a_parser_can_split_on(master: MasterResume) -> None:
    """ "November 2024 to Present" reads as one string to several parsers."""
    for role in master.experience:
        if role.kind == "project":
            continue
        line = role.date_range()
        assert " - " in line, line
        assert " to " not in line, line
        assert "\u2013" not in line and "\u2014" not in line, line


@pytest.mark.parametrize(
    ("defect", "kind"),
    [
        ("table", "tables"),
        ("image", "images"),
        ("header", "header_content"),
        ("footer", "footer_content"),
        ("columns", "columns"),
        ("bullet", "decorative_bullet"),
        ("tab", "tab_alignment"),
        ("to_dates", "date_range_wording"),
        ("dash_dates", "date_range_dash"),
        ("font", "mixed_fonts"),
    ],
)
def test_the_ats_scan_catches_each_defect_when_it_is_planted(
    master: MasterResume, tmp_path: Path, defect: str, kind: str
) -> None:
    """A gate needs a test that breaks something on purpose.

    Asserting the clean document passes would pass while the scan checked for
    nothing at all. Each case plants one construct a parser fails on and asserts
    the scan names it, so every branch of the scan is known to fire.
    """
    from docx import Document
    from docx.enum.section import WD_SECTION_START
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches

    selection = select(master, PostingSignal(domain_tags=frozenset({"mlops"})))
    docx = tmp_path / "r.docx"
    render_resume(selection, identity_lines_for(master), docx)
    document = Document(str(docx))

    if defect == "table":
        document.add_table(rows=1, cols=2)
    elif defect == "image":
        # One white pixel, the smallest PNG that is still a PNG.
        png = tmp_path / "dot.png"
        png.write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
                "0000000d49444154789c6360f8cfc00000030001007bfa4b7e0000000049454e44ae426082"
            )
        )
        document.add_picture(str(png), width=Inches(0.2))
    elif defect == "header":
        document.sections[0].header.paragraphs[0].text = "Ajay Mekala, (555) 010-4477"
    elif defect == "footer":
        document.sections[0].footer.paragraphs[0].text = "Page 1"
    elif defect == "columns":
        section = document.sections[0]
        section.start_type = WD_SECTION_START.CONTINUOUS
        cols = OxmlElement("w:cols")
        cols.set(qn("w:num"), "2")
        section._sectPr.append(cols)
    elif defect == "bullet":
        document.add_paragraph("\u27a2 Led the migration")
    elif defect == "tab":
        document.add_paragraph("Software Engineer\tJuly 2021")
    elif defect == "to_dates":
        document.add_paragraph("Software Engineer | Harbour | March 2023 to July 2024")
    elif defect == "dash_dates":
        document.add_paragraph("Software Engineer | Harbour | March 2023 \u2013 July 2024")
    elif defect == "font":
        run = document.add_paragraph().add_run("pasted from somewhere else")
        run.font.name = "Arial"
        rpr = run._r.get_or_add_rPr()
        rpr.get_or_add_rFonts().set(qn("w:ascii"), "Arial")

    planted = tmp_path / "planted.docx"
    document.save(str(planted))

    scan = scan_docx(planted)
    assert not scan.clean
    assert kind in {issue.kind for issue in scan.issues}, [i.kind for i in scan.issues]
    # And the fix is a sentence, not a code.
    fix = next(i.fix for i in scan.issues if i.kind == kind)
    assert len(fix) > 30 and fix[0].isupper()


@needs_libreoffice
async def test_a_bullet_set_that_would_break_pagination_is_trimmed_rather_than_overflowing(
    master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    """Deliberately more content than fits, through the real path.

    Every per-role cap is raised to the full bullet list, which is thirty
    bullets against a two page budget that holds about twenty three. The line
    estimate is not what catches this: the first render actually runs long, and
    the loop has to read the page count back out of the finished document and
    cut until it does not.
    """
    source = yaml.safe_load(MASTER.read_text(encoding="utf-8"))
    # Twice the bullets inside the existing roles, rather than twice the roles.
    #
    # Duplicating the roles was the original approach and it stopped working the
    # day the file grew a projects section: fourteen role headers cost about
    # twenty five lines before a single bullet is written, so the file became
    # infeasible at any budget and the fit loop was correct to give up. That
    # tests the give-up path, not the trimming path this is named for. Padding
    # inside the roles keeps the section count fixed and still overruns the page.
    for role in source["experience"]:
        extra = []
        for bullet in role["bullets"]:
            duplicate = yaml.safe_load(yaml.safe_dump(bullet))
            duplicate["id"] = f"{bullet['id']}-earlier"
            extra.append(duplicate)
        role["bullets"].extend(extra)
        role["max_bullets"] = min(len(role["bullets"]), 12)

    overloaded_path = tmp_path / "overloaded.yaml"
    overloaded_path.write_text(yaml.safe_dump(source, sort_keys=False), encoding="utf-8")
    overloaded = load_master_resume(overloaded_path, validate_tags=False)
    assert len(overloaded.all_bullets) == 2 * len(master.all_bullets)

    service = TailoringService(overloaded, vocabulary, artifact_dir=tmp_path)
    posting = await _overflow_posting(vocabulary, "Overflow Inc")

    result = service.tailor(posting, out_dir=tmp_path / "overflow")
    assert result.page_count == 2
    assert result.validation.ok, result.validation.failure_report()
    assert result.selection.dropped_bullets, "content that does not fit has to be cut"
    assert len(result.attempts) > 1, "the trim has to be driven by the measured page count"
    assert any(a.action.startswith("over budget") for a in result.attempts)


@needs_libreoffice
async def test_a_budget_that_cannot_be_met_raises_rather_than_shipping_a_longer_resume(
    master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    """One page is not reachable with this master file, and the error says what to change.

    A silent fallback to two pages would be worse than the error: the user asks
    for one page because a form asked for one page.
    """
    service = TailoringService(master, vocabulary, artifact_dir=tmp_path, max_pages=1)
    posting = await _overflow_posting(vocabulary, "One Pager")
    with pytest.raises(TailoringError, match="max_bullets"):
        service.tailor(posting, out_dir=tmp_path / "one-page")


async def _overflow_posting(vocabulary: SkillVocabulary, company: str) -> JobPosting:
    raw = RawPosting(
        adapter="test",
        source_tier=SourceTier.ATS,
        fetched_at=NOW,
        company=company,
        title="Machine Learning Engineer",
        apply_url="https://boards.greenhouse.io/overflow/jobs/1",
        location_raw="Remote - US",
        description_raw="Python, Spark, MLflow, Kubernetes, Docker, Terraform. " * 20,
        posted_at=NOW - timedelta(days=1),
    )
    posting = normalize_posting(raw, now=NOW)
    posting.requirements = await _extract(VocabularyExtractor(vocabulary), posting, vocabulary)
    return posting


@needs_libreoffice
def test_the_generated_pdf_keeps_every_figure(master: MasterResume, tmp_path: Path) -> None:
    selection = select(master, PostingSignal(domain_tags=frozenset({"pricing", "retail"})))
    docx = tmp_path / "figures.docx"
    manifest = render_resume(selection, identity_lines_for(master), docx)
    pdf = convert_to_pdf(docx, tmp_path)
    validation = validate_pdf(pdf, selection, manifest, master)

    assert not validation.missing_numbers
    body = reflow(read_pdf(pdf).text)
    for figure in ("$5.5M", "$2.3M", "4.6%", "99.9%", "200,000"):
        if any(figure in b.text for b in selection.kept_bullets):
            assert figure in body


def test_the_renderer_writes_no_text_it_did_not_take_from_the_master_file(
    master: MasterResume, tmp_path: Path
) -> None:
    """Checked without a PDF, so it runs everywhere including a machine with no converter."""
    selection = select(master, PostingSignal(required_skills=frozenset({"python"})))
    manifest = render_resume(selection, identity_lines_for(master), tmp_path / "m.docx")

    allowed_prose = {sentence_key(s) for s in master.allowed_sentences()}
    allowed_structural = {sentence_key(s) for s in master.allowed_structural_lines()}
    allowed_skills = {sentence_key(g.rendered_line) for g in selection.skills}

    for line in manifest.lines:
        key = sentence_key(line.text)
        if line.kind == "template":
            continue
        if line.kind == "skills":
            assert key in allowed_skills
        elif line.kind in {"identity", "role_header", "clients", "education"}:
            assert key in allowed_structural, line.text
        else:
            assert all(sentence_key(s) in allowed_prose for s in split_sentences(line.text))


def test_the_template_vocabulary_is_small_and_enumerated(
    master: MasterResume, tmp_path: Path
) -> None:
    """Every non-master string the renderer writes is a named constant.

    Adding one means editing ``TEMPLATE_STRINGS``, which shows up in a diff.
    Without this, a heading quietly becomes a place to put a sentence.
    """
    from shortlist.tailor.render_docx import TEMPLATE_STRINGS

    selection = select(master, PostingSignal())
    manifest = render_resume(selection, identity_lines_for(master), tmp_path / "t.docx")
    assert manifest.template_text <= TEMPLATE_STRINGS
    # Summary, skills, experience, projects, education. The count is asserted so
    # that adding a heading is a deliberate edit to two places rather than one.
    assert len(TEMPLATE_STRINGS) == 5


# --- keyword coverage -----------------------------------------------------


@needs_libreoffice
async def test_keyword_coverage_is_measured_before_and_after(
    corpus: list[JobPosting], master: MasterResume, vocabulary: SkillVocabulary, tmp_path: Path
) -> None:
    service = TailoringService(master, vocabulary, artifact_dir=tmp_path)
    posting = next(p for p in corpus if p.requirements and p.requirements.required_skills)
    result = service.tailor(posting, out_dir=tmp_path / "coverage")

    assert 0.0 <= result.coverage_before.ratio <= 1.0
    assert 0.0 <= result.coverage_after.ratio <= 1.0
    body = result.diff()["body_coverage"]
    assert isinstance(body, dict)
    assert set(body) >= {"before", "after", "change", "gained", "lost"}


def test_coverage_counts_a_canonical_id_the_way_the_scorer_does(
    master: MasterResume, vocabulary: SkillVocabulary
) -> None:
    """Coverage compares canonical ids, not the spellings a posting happened to use."""
    from shortlist.schema.requirements import Requirements
    from shortlist.tailor.keywords import coverage

    selection = select(master, PostingSignal())
    text = selection_text(selection, identity_lines_for(master))
    result = coverage(text, Requirements(required_skills=["pytorch", "robotics"]), vocabulary)
    assert "pytorch" in result.required_matched
    assert "robotics" in result.required_missing


@pytest.mark.parametrize(
    "directory",
    [
        PureWindowsPath(r"C:\Users\mekal\AppData\Local\Temp\shortlist-soffice-ab12"),
        PurePosixPath("/var/folders/t9/shortlist-soffice-ab12"),
    ],
    ids=["windows", "posix"],
)
def test_the_soffice_profile_goes_over_as_a_parseable_file_url(directory: PurePath) -> None:
    """Both path flavours, because the suite runs on one and the user is on the other.

    The conversion originally built this argument as "file://" plus the path.
    That is correct by accident on POSIX, where the path already starts with a
    slash, and wrong on Windows, where the drive letter and the rest land in the
    URL's host field. LibreOffice then could not create its private profile and
    exited 1 complaining about a PNG it failed to write, which named neither the
    profile nor the URL. Parametrising on PureWindowsPath is what lets a Linux
    test run catch that.
    """
    parsed = urlparse(profile_url(directory))
    assert parsed.scheme == "file"
    assert parsed.netloc == "", f"the path leaked into the host field: {parsed}"
    assert parsed.path.startswith("/"), f"not an absolute file URL: {parsed.path}"
    assert parsed.path.endswith("shortlist-soffice-ab12")


def test_soffice_is_handed_a_profile_directory_that_does_not_exist_yet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LibreOffice makes its own profile, and will not adopt an empty directory.

    A bare TemporaryDirectory hands over a directory that already exists and
    holds nothing. LibreOffice reads that as a broken installation: on Windows
    it refuses to start and reports its own bootstrap.ini as corrupt, in a
    dialog box that --headless never runs far enough to suppress, so the
    conversion hangs on a modal window nobody is watching. POSIX tolerates it,
    which is why this is asserted rather than left to a platform run.
    """
    seen: dict[str, bool] = {}
    docx = tmp_path / "Ajay_Mekala_AI_ML_Engineer.docx"
    docx.write_bytes(b"a stand-in; the conversion itself is faked")
    out_dir = tmp_path / "out"

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        argument = next(a for a in command if a.startswith("-env:UserInstallation="))
        url = argument.split("=", 1)[1]
        seen["existed"] = Path(url2pathname(urlparse(url).path)).exists()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{docx.stem}.pdf").write_bytes(b"%PDF-1.7\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(pdf_module, "find_soffice", lambda: "/usr/bin/soffice")
    monkeypatch.setattr("shortlist.tailor.pdf.subprocess.run", fake_run)

    convert_to_pdf(docx, out_dir)

    assert seen["existed"] is False, "LibreOffice was handed a directory that already existed"


# --- projects -------------------------------------------------------------


def test_a_project_bullet_is_caught_by_the_no_invention_check(
    master: MasterResume, tmp_path: Path
) -> None:
    """The reason projects are Roles and not a type of their own.

    A parallel Project model would have needed every one of the four
    no-invention checks extended by hand, and a section nothing verifies is
    worse than no section. This rephrases a project bullet the way the
    experience mutation test does, and the independent check has to catch it
    exactly the same way.
    """
    selection = select(master, PostingSignal(domain_tags=frozenset({"platform", "mlops"})))
    projects = selection.projects
    assert projects, "the master file has no projects, so this proves nothing"

    target = next(r for r in projects if r.kept)
    original = target.kept[0]
    rephrased = replace(
        original, text=f"Single-handedly {original.text[0].lower()}{original.text[1:]}"
    )
    assert rephrased.text != original.text, "the mutation must actually change the text"
    mutated_project = replace(target, kept=(rephrased, *target.kept[1:]))
    mutated = replace(
        selection,
        roles=tuple(mutated_project if r.role_id == target.role_id else r for r in selection.roles),
    )

    docx = tmp_path / "mutated.docx"
    manifest = render_resume(mutated, identity_lines_for(master), docx)
    pdf_text = read_pdf(convert_to_pdf(docx, tmp_path))

    assert stream_mismatch(pdf_text, manifest) is None
    assert invented_sentences(pdf_text, master, mutated), (
        "a rephrased project bullet reached the PDF and the guard did not notice"
    )


@needs_libreoffice
def test_projects_render_under_their_own_heading(master: MasterResume, tmp_path: Path) -> None:
    selection = select(master, PostingSignal(domain_tags=frozenset({"platform"})))
    docx = tmp_path / "with-projects.docx"
    render_resume(selection, identity_lines_for(master), docx)
    body = " ".join(read_pdf(convert_to_pdf(docx, tmp_path)).text.split())

    assert "SELECTED PROJECTS" in body
    # And under the heading, not scattered through the jobs.
    assert body.index("PROFESSIONAL EXPERIENCE") < body.index("SELECTED PROJECTS")
    assert body.index("SELECTED PROJECTS") < body.index("EDUCATION")


def test_a_resume_with_no_projects_grows_no_empty_heading(
    master: MasterResume, tmp_path: Path
) -> None:
    """An empty heading reads as a section somebody meant to fill in."""
    selection = select(master, PostingSignal())
    positions_only = replace(selection, roles=selection.positions)
    assert not positions_only.projects
    assert positions_only.section_count == 4

    docx = tmp_path / "no-projects.docx"
    manifest = render_resume(positions_only, identity_lines_for(master), docx)
    assert not any("SELECTED PROJECTS" in line.text for line in manifest.lines)


def test_the_section_count_follows_the_projects(master: MasterResume) -> None:
    """The fit loop turns a line budget into pages; an uncounted heading is drift."""
    selection = select(master, PostingSignal(domain_tags=frozenset({"platform"})))
    assert selection.projects
    assert selection.section_count == 5


def test_a_file_of_projects_with_no_paid_work_is_rejected(tmp_path: Path) -> None:
    """Projects support the experience section. They do not replace it."""
    source = yaml.safe_load(private_config("master_resume").read_text(encoding="utf-8"))
    # Relabel rather than delete, so the bullet count is untouched and the only
    # thing that changed is the presence of paid work. Deleting them drops the
    # file under the minimum bullet count and that validator fires first, which
    # would make this test pass for the wrong reason.
    for entry in source["experience"]:
        entry["kind"] = "project"
    path = tmp_path / "master_resume.yaml"
    path.write_text(yaml.safe_dump(source), encoding="utf-8")

    with pytest.raises(ValueError, match="do not replace it"):
        load_master_resume(path)
