from __future__ import annotations

from datetime import datetime

from app.schemas.career_profile import CareerProfileData


def build_job_search_queries(profile: CareerProfileData) -> list[str]:
    """Build a 15–20 query plan spanning direct hiring, startup boards and funding news."""
    preferences = profile.preferences
    titles = list(dict.fromkeys(
        item.strip() for item in (preferences.preferred_titles or [])[:3]
        if isinstance(item, str) and item.strip()
    ))
    if not titles and profile.professional_headline:
        titles = [profile.professional_headline.strip()]
    if not titles:
        titles = [item for item in profile.skills[:2] if item.strip()]
    if not titles:
        titles = ["Software Engineer"]

    location = (preferences.preferred_locations or [profile.personal.current_location or "India"])[0]
    year = datetime.now().year
    queries: list[str] = []

    def add(query: str) -> None:
        query = " ".join(query.split())[:500]
        if query and query not in queries and len(queries) < 20:
            queries.append(query)

    # Profile-led searches, plus company career pages rather than only aggregators.
    for title in titles:
        add(f'"{title}" jobs {location} remote company careers')
    if len(titles) > 1:
        role_expression = " OR ".join(f'"{title}"' for title in titles[:3])
        add(f'({role_expression}) jobs {location} hiring')

    # ATS search discovers direct vacancies across companies of all sizes.
    for domain in ("boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com"):
        add(f'site:{domain} ("{titles[0]}" OR "{titles[-1]}")')

    # Startup ecosystems and hiring platforms; no company-size preference.
    add(f'site:wellfound.com/jobs "{titles[0]}"')
    add(f'site:workatastartup.com "{titles[0]}" hiring')
    add(f'"{titles[0]}" startup hiring careers {location}')

    # Funding is a company discovery signal, not a vacancy. These results are
    # separately processed and followed by targeted searches of official hiring pages.
    add(f'AI startups raised funding hiring India past 90 days {year}')
    add(f'"{titles[0]}" startup funding raised Series A OR Series B past 90 days')
    add(f'venture funding recently funded technology companies hiring India {year}')

    skills = [item.strip() for item in profile.skills[:6] if isinstance(item, str) and item.strip()]
    if skills:
        add(f'"{skills[0]}" "{skills[1] if len(skills) > 1 else titles[0]}" jobs India')
        add(f'"{skills[-1]}" engineer jobs remote worldwide')

    # Explicit compensation searches; never infer salary from company funding.
    add(f'"{titles[0]}" salary compensation pay range India remote')

    # One industry-aware search helps surface funded vertical AI/SaaS companies.
    if preferences.industries:
        add(f'AI startup hiring {preferences.industries[0]} {location} careers')

    return queries[:17]
