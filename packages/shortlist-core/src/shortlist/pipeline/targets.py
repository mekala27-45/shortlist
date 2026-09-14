"""Where adapters get their targets.

Seed companies come from config/companies.yaml. Resolved board tokens come from
the ``company_ats`` table, which the resolver fills. The watchlist table is
seeded from the same config and is editable from the dashboard afterwards, so
the config file is the starting position rather than the live list.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import yaml
from sqlalchemy import CursorResult, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from shortlist.adapters.ats.base import AtsTarget
from shortlist.adapters.jsonld.adapter import CareersTarget
from shortlist.db.models import UQ_TARGET_COMPANY, CompanyAtsRow, TargetCompanyRow, utcnow
from shortlist.normalize.company import normalize_company, normalize_domain
from shortlist.schema.enums import AtsVendor


@dataclass(frozen=True, slots=True)
class SeedCompany:
    name: str
    domain: str | None
    careers_url: str | None
    tags: tuple[str, ...]


def load_seed_companies(path: Path) -> list[SeedCompany]:
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: list[SeedCompany] = []
    for entry in data.get("companies") or []:
        name = str((entry or {}).get("name") or "").strip()
        if not name:
            continue
        out.append(
            SeedCompany(
                name=name,
                domain=normalize_domain(entry.get("domain")),
                careers_url=(
                    str(entry["careers_url"]).strip() if entry.get("careers_url") else None
                ),
                tags=tuple(str(t) for t in (entry.get("tags") or [])),
            )
        )
    return out


async def seed_watchlist(session: AsyncSession, companies: list[SeedCompany]) -> int:
    """Insert seed companies into the watchlist, leaving existing rows alone.

    Existing rows are not overwritten, because the dashboard edits them and a
    config re-seed should never undo something the user changed there.
    """
    written = 0
    for company in companies:
        statement = pg_insert(TargetCompanyRow).values(
            company_normalized=normalize_company(company.name),
            company_raw=company.name,
            company_domain=company.domain,
            careers_url=company.careers_url,
            tags=list(company.tags),
            source="config",
            active=True,
            created_at=utcnow(),
        )
        result = await session.execute(
            statement.on_conflict_do_nothing(constraint=UQ_TARGET_COMPANY)
        )
        written += int(cast("CursorResult[Any]", result).rowcount or 0)
    return written


async def ats_targets(session: AsyncSession, vendor: AtsVendor) -> list[AtsTarget]:
    """Resolved board tokens for one ATS."""
    rows = (
        (
            await session.execute(
                select(CompanyAtsRow).where(
                    col(CompanyAtsRow.resolved).is_(True),
                    col(CompanyAtsRow.ats_vendor) == vendor.value,
                )
            )
        )
        .scalars()
        .all()
    )
    return [
        AtsTarget(company=row.company_raw, token=row.board_token, domain=row.company_domain)
        for row in rows
        if row.board_token
    ]


async def careers_targets(session: AsyncSession, seeds: list[SeedCompany]) -> list[CareersTarget]:
    """Careers pages for companies with no resolved ATS.

    A company that resolved to a board is pulled through Tier 1 and must not
    also be crawled, which would be both wasteful and rude.
    """
    resolved = {
        row.company_normalized
        for row in (
            (
                await session.execute(
                    select(CompanyAtsRow).where(col(CompanyAtsRow.resolved).is_(True))
                )
            )
            .scalars()
            .all()
        )
    }
    out: list[CareersTarget] = []
    for seed in seeds:
        if not seed.careers_url:
            continue
        if normalize_company(seed.name) in resolved:
            continue
        out.append(
            CareersTarget(company=seed.name, careers_url=seed.careers_url, domain=seed.domain)
        )
    return out


async def target_company_names(session: AsyncSession) -> set[str]:
    """Normalized names on the watchlist, for the company signal component."""
    rows = (
        (
            await session.execute(
                select(col(TargetCompanyRow.company_normalized)).where(
                    col(TargetCompanyRow.active).is_(True)
                )
            )
        )
        .scalars()
        .all()
    )
    return set(rows)
