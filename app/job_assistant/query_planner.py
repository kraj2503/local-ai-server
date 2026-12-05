from __future__ import annotations

from app.schemas.career_profile import CareerProfileData


def build_job_search_queries(profile: CareerProfileData) -> list[str]:
    """Build a bounded, profile-led search plan across roles, skills, locations and ATSs."""
    preferences = profile.preferences
    titles = preferences.preferred_titles[:5]
    if not titles and profile.professional_headline:
        titles = [profile.professional_headline]
    if not titles:
        titles = profile.skills[:3]
    titles = list(dict.fromkeys(item.strip() for item in titles if item.strip()))
    locations = preferences.preferred_locations[:2]
    if not locations and profile.personal.current_location:
        locations = [profile.personal.current_location]
    if not locations:
        locations = ["India"]

    queries: list[str] = []

    def add(value: str) -> None:
        value = " ".join(value.split())[:500]
        if value and value not in queries and len(queries) < 50:
            queries.append(value)

    for title in titles:
        for location in locations:
            add(f'"{title}" jobs {location} careers')
        add(f'"{title}" job opening company careers India')

    ats_domains = ("boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com")
    for title in titles[:4]:
        for domain in ats_domains:
            add(f'site:{domain} "{title}"')

    skills = profile.skills[:12]
    for index in range(0, min(len(skills), 12), 3):
        cluster = " ".join(skills[index:index + 3])
        if cluster:
            add(f'"{cluster}" jobs engineer careers India')
            if len(locations) > 1:
                add(f'"{cluster}" jobs {locations[1]}')

    for industry in preferences.industries[:3]:
        for title in titles[:2]:
            add(f'"{title}" {industry} jobs careers India')

    # Discover startups and scale-ups without ranking companies by size.
    for title in titles[:3]:
        add(f'"{title}" startup jobs India careers')
        add(f'"{title}" early stage company hiring India')
    return queries[:50]
