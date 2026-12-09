from app.job_assistant.source_health import (
    is_persistable_source_failure,
    mark_source_failure,
    reset_source_health_for_tests,
)


def test_404_is_not_a_host_level_source_failure():
    reset_source_health_for_tests()
    assert not is_persistable_source_failure("http_404_not_found")
    assert mark_source_failure("example.com", "http_404_not_found") == 0


def test_transient_host_failures_are_persistable():
    assert is_persistable_source_failure("connection_timeout")
    assert is_persistable_source_failure("http_429_rate_limited")
    assert is_persistable_source_failure("network_error:TimeoutError")


def test_skip_outcomes_are_not_persisted_as_new_failures():
    assert not is_persistable_source_failure("domain_in_cooldown")
    assert not is_persistable_source_failure("domain_skipped_after_previous_failure")
    assert not is_persistable_source_failure("unsupported_content_type")
