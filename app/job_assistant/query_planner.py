from __future__ import annotations

from datetime import datetime

from app.schemas.career_profile import CareerProfileData


def build_job_search_queries(profile: CareerProfileData) -> list[str]:
    """Build a bounded, profile-led search plan spanning worldwide and remote roles.

    Preferred locations influence a subset of searches; they are not eligibility
    filters and never suppress otherwise relevant jobs in other countries.
    """
    preferences = profile.preferences
    titles = list(dict.fromkeys(
        item.strip() for item in (preferences.preferred_titles or [])[:5]
        if isinstance(item, str) and item.strip()
    ))
    if not titles and profile.professional_headline:
        titles = [profile.professional_headline.strip()]
    if not titles:
        titles = [item for item in profile.skills[:2] if item.strip()]
    if not titles:
        titles = ["Software Engineer"]

    preferred_location = (
        preferences.preferred_locations[0].strip()
        if preferences.preferred_locations and preferences.preferred_locations[0].strip()
        else None
    )
    year = datetime.now().year
    queries: list[str] = []

    def add(query: str) -> None:
        query = " ".join(query.split())[:500]
        if query and query not in queries and len(queries) < 40:
            queries.append(query)

    # Global and work-from-anywhere searches are first-class, not fallbacks.
    for title in titles:
        add(f'"{title}" jobs worldwide remote work from anywhere')
    if preferred_location:
        add(f'"{titles[0]}" jobs {preferred_location} remote visa sponsorship')
    if len(titles) > 1:
        role_expression = " OR ".join(f'"{title}"' for title in titles[:3])
        add(f'({role_expression}) jobs worldwide remote hiring')

    # India-first searches: every preferred role in each preferred city, plus Indian
    # job boards and employers, which global remote feeds do not cover.
    cities = [loc.strip() for loc in preferences.preferred_locations if isinstance(loc, str) and loc.strip()]
    city_expression = " OR ".join(f'"{city}"' for city in cities[:3]) or '"Bengaluru" OR "Pune"'
    # Simple one-city forms: nested OR groups return nothing on some search engines.
    real_cities = [c for c in cities if "remote" not in c.casefold()][:2] or ["Bengaluru", "Pune"]
    for title in titles[:3]:
        for city in real_cities:
            add(f'"{title}" jobs {city} hiring now')
    # These boards return individual vacancy URLs (verified through the search engine).
    for index, domain in enumerate(("instahyre.com", "hirist.tech", "foundit.in", "wellfound.com/jobs", "apply.workable.com")):
        add(f'site:{domain} "{titles[index % len(titles)]}" {real_cities[0] if index < 3 else "India"}')
    add(f'(Razorpay OR Swiggy OR Zomato OR PhonePe OR CRED OR Meesho OR Flipkart OR Postman OR Zoho OR Freshworks) '
        f'("{titles[0]}" OR "{titles[-1]}") careers openings ({city_expression})')

    # Direct public ATS listings across international employers.
    for domain in (
        "boards.greenhouse.io",
        "jobs.lever.co",
        "jobs.ashbyhq.com",
        "jobs.smartrecruiters.com",
        "careers.icims.com",
        "myworkdayjobs.com",
    ):
        add(f'site:{domain} ("{titles[0]}" OR "{titles[-1]}")')

    # Search official employer career pages directly. These are discovery
    # queries only; results still pass URL validation and fetch checks.
    employer_groups = (
        ("OpenAI", "Anthropic", "Google DeepMind", "Microsoft"),
        ("NVIDIA", "Amazon", "Meta", "Apple"),
        ("Databricks", "Cohere", "Mistral AI", "Perplexity"),
        ("Stripe", "Salesforce", "Adobe", "Atlassian"),
        ("Snowflake", "Palantir", "Cloudflare", "Shopify"),
    )
    for group in employer_groups:
        employers = " OR ".join(f'"{company}"' for company in group)
        add(f'({employers}) ("{titles[0]}" OR "{titles[-1]}") careers jobs hiring')

    # Startup ecosystems and hiring platforms.
    add(f'site:wellfound.com/jobs "{titles[0]}"')
    add(f'site:workatastartup.com "{titles[0]}" hiring')
    add(f'"{titles[0]}" startup hiring careers worldwide remote')

    # Funding is a company discovery signal, not a vacancy.
    add(f'AI startups raised funding hiring worldwide past 90 days {year}')
    add(f'"{titles[0]}" startup funding raised Series A OR Series B past 90 days')
    add(f'Indian startups raised funding this week Inc42 Entrackr {year}')
    add(f'"{titles[0]}" Indian startup funding raised Series A OR Series B past 90 days')
    add(f'venture funding announcements from technology companies hiring globally {year}')

    skills = [item.strip() for item in profile.skills[:6] if isinstance(item, str) and item.strip()]
    if skills:
        add(f'"{skills[0]}" "{skills[1] if len(skills) > 1 else titles[0]}" jobs worldwide')
        add(f'"{skills[-1]}" engineer jobs remote worldwide')

    # Compensation searches should not be constrained to one country.
    add(f'"{titles[0]}" salary compensation pay range worldwide remote')

    if preferences.industries:
        add(f'"{titles[0]}" hiring {preferences.industries[0]} worldwide remote careers')

    return queries[:40]
