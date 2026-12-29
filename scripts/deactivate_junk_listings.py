"""Preview or deactivate saved job rows whose title is a listing/search page.

Preview (default, read-only):
    .venv/bin/python scripts/deactivate_junk_listings.py

Apply (sets is_active = false; rows are never deleted):
    .venv/bin/python scripts/deactivate_junk_listings.py --apply

Rows whose stored company merely equals the role words are listed separately as
"review only": they are never touched, because many are real postings with a poorly
extracted company name.
"""

import argparse
import asyncio

from sqlalchemy import select, update

from app.db.models.job_listing import JobListing
from app.db.session import close_database, get_session_factory
from app.job_assistant.extraction import looks_like_listing_page_title


async def run(*, apply: bool) -> None:
    async with get_session_factory()() as session:
        rows = (await session.execute(
            select(JobListing.id, JobListing.title, JobListing.company, JobListing.is_active)
        )).all()
        junk = [r for r in rows if looks_like_listing_page_title(r.title or "")]
        active_junk = [r for r in junk if r.is_active]
        print(f"{len(rows)} rows, {len(junk)} look like listing pages, {len(active_junk)} still active")
        for r in junk:
            print(f"  [{'active' if r.is_active else 'inactive'}] {r.id} | {r.title} | {r.company}")
        review = [
            r for r in rows
            if r.is_active and r not in junk and r.company
            and r.company.casefold().strip() in (r.title or "").casefold().split(" - ")[0]
            and len(r.company) > 12 and " " in r.company
        ]
        if review:
            print(f"\nReview only (company looks like role words, not touched): {len(review)}")
            for r in review:
                print(f"  {r.id} | {r.title} | {r.company}")
        if apply and active_junk:
            await session.execute(
                update(JobListing).where(JobListing.id.in_([r.id for r in active_junk]))
                .values(is_active=False)
            )
            await session.commit()
            print(f"\nDeactivated {len(active_junk)} rows.")
        elif not apply:
            print("\nDry run only. Re-run with --apply to deactivate the active rows above.")
    await close_database()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    asyncio.run(run(apply=parser.parse_args().apply))
