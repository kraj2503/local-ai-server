from pathlib import Path

REPLACEMENTS = {
    "app/core/config.py": [
        ('job_discovery_results_per_query: int = Field(default=10, ge=1, le=10)',
         'job_discovery_results_per_query: int = Field(default=15, ge=1, le=20)'),
        ('job_discovery_max_search_queries: int = Field(default=20, ge=10, le=20)',
         'job_discovery_max_search_queries: int = Field(default=40, ge=10, le=40)'),
        ('job_discovery_llm_timeout_seconds: int = Field(default=30, ge=10, le=180)',
         'job_discovery_llm_timeout_seconds: int = Field(default=90, ge=10, le=180)'),
    ],
    "app/tools/web_search.py": [
        ('        le=10,\n        description="Maximum number of search results.",',
         '        le=20,\n        description="Maximum number of search results.",'),
    ],
    "app/job_assistant/discovery_service.py": [
        ('"max_results": min(10, self.settings.job_discovery_results_per_query),',
         '"max_results": min(20, self.settings.job_discovery_results_per_query),'),
    ],
    "app/job_assistant/query_planner.py": [
        ('if query and query not in queries and len(queries) < 20:',
         'if query and query not in queries and len(queries) < 40:'),
        ('    for domain in ("boards.greenhouse.io", "jobs.lever.co", "jobs.ashbyhq.com"):\n'
         '        add(f\'site:{domain} ("{titles[0]}" OR "{titles[-1]}")\')',
         '    for domain in (\n'
         '        "boards.greenhouse.io",\n'
         '        "jobs.lever.co",\n'
         '        "jobs.ashbyhq.com",\n'
         '        "jobs.smartrecruiters.com",\n'
         '        "careers.icims.com",\n'
         '        "myworkdayjobs.com",\n'
         '    ):\n'
         '        add(f\'site:{domain} ("{titles[0]}" OR "{titles[-1]}")\')\n'
         '\n'
         '    # Search official employer career pages directly. These are discovery\n'
         '    # queries only; results still pass URL validation and fetch checks.\n'
         '    employer_groups = (\n'
         '        ("OpenAI", "Anthropic", "Google DeepMind", "Microsoft"),\n'
         '        ("NVIDIA", "Amazon", "Meta", "Apple"),\n'
         '        ("Databricks", "Cohere", "Mistral AI", "Perplexity"),\n'
         '        ("Stripe", "Salesforce", "Adobe", "Atlassian"),\n'
         '        ("Snowflake", "Palantir", "Cloudflare", "Shopify"),\n'
         '    )\n'
         '    for group in employer_groups:\n'
         '        employers = " OR ".join(f\'"{company}"\' for company in group)\n'
         '        add(f\'({employers}) ("{titles[0]}" OR "{titles[-1]}") careers jobs hiring\')'),
        ('return queries[:17]', 'return queries[:40]'),
    ],
    "tests/test_job_assistant_query_plan.py": [
        ("assert 15 <= len(queries) <= 17", "assert 15 <= len(queries) <= 40"),
        ('    assert any("site:boards.greenhouse.io" in query for query in queries)\n',
         '    assert any("site:boards.greenhouse.io" in query for query in queries)\n'
         '    assert any("site:myworkdayjobs.com" in query for query in queries)\n'
         '    assert any("Anthropic" in query and "OpenAI" in query for query in queries)\n'),
    ],
}


def main() -> None:
    root = Path.cwd()
    staged = {}
    for relative, pairs in REPLACEMENTS.items():
        path = root / relative
        if not path.is_file():
            raise SystemExit(f"Missing expected file: {relative} (run from repository root)")
        original = path.read_text(encoding="utf-8")
        updated = original
        for old, new in pairs:
            count = updated.count(old)
            if count != 1:
                raise SystemExit(
                    f"Expected exactly one match in {relative}, found {count}. "
                    "No files have been written. Check whether the source has changed."
                )
            updated = updated.replace(old, new, 1)
        staged[path] = updated

    changed = []
    for path, updated in staged.items():
        if path.read_text(encoding="utf-8") != updated:
            path.write_text(updated, encoding="utf-8")
            changed.append(str(path.relative_to(root)))
    print("Updated:")
    print("\n".join(f"  {item}" for item in changed))
    print("\nNext: run pytest -q")


if __name__ == "__main__":
    main()
