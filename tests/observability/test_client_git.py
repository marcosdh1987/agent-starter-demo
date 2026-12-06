"""Read-only git metadata, including what happens when git says no."""

from __future__ import annotations

from pathlib import Path

from observability.client import git
from tests.observability.conftest import TRUNK, commit, git_run

# -- identification -----------------------------------------------------------


def test_a_git_repository_is_recognised(git_repo):
    assert git.is_repository(git_repo)


def test_a_plain_directory_is_not(tmp_path):
    assert not git.is_repository(tmp_path)


def test_the_current_sha_and_branch_are_read(git_repo):
    assert len(git.current_sha(git_repo)) == 40
    assert git.current_branch(git_repo) == TRUNK


def test_the_repository_name_comes_from_the_remote_without_its_url(git_repo):
    git_run(git_repo, "remote", "add", "origin", "git@github.com:acme/checkout-api.git")
    assert git.repository_name(git_repo) == "checkout-api"
    assert git.organization_hint(git_repo) == "acme"


def test_an_https_remote_is_parsed_the_same_way(git_repo):
    git_run(
        git_repo, "remote", "add", "origin", "https://gitlab.internal/acme/billing.git"
    )
    assert git.repository_name(git_repo) == "billing"
    assert git.organization_hint(git_repo) == "acme"


def test_the_repository_name_falls_back_to_the_directory_with_no_remote(git_repo):
    assert git.repository_name(git_repo) == git_repo.name
    assert git.organization_hint(git_repo) is None


def test_nothing_outside_a_repository_raises(tmp_path: Path):
    assert git.current_sha(tmp_path) is None
    assert git.current_branch(tmp_path) is None
    assert git.commits_since("deadbeef", tmp_path) == 0
    assert git.resolve_trunk(("main",), tmp_path) is None
    assert git.merge_base("main", tmp_path) is None
    assert not git.is_ancestor("deadbeef", "main", tmp_path)


# -- trunk resolution -----------------------------------------------------------


def test_the_configured_trunk_is_found_when_there_is_no_remote(git_repo):
    assert git.resolve_trunk((TRUNK, "main"), git_repo) == TRUNK


def test_an_unknown_trunk_name_resolves_to_nothing(git_repo):
    assert git.resolve_trunk(("nonexistent",), git_repo) is None


def test_a_remote_tracking_ref_is_shortened_for_display():
    assert git.short_branch_name("origin/develop") == "develop"
    assert git.short_branch_name("develop") == "develop"


# -- branch topology --------------------------------------------------------------


def test_the_merge_base_is_where_the_branch_diverged(feature_repo):
    base_before = git.current_sha(feature_repo)
    commit(feature_repo, "a.txt", "1\n")
    assert git.merge_base(TRUNK, feature_repo) == base_before


def test_commit_timestamps_are_read(feature_repo):
    base = git.merge_base(TRUNK, feature_repo)
    assert git.first_commit_at(base, feature_repo) is None  # no commits yet
    commit(feature_repo, "a.txt", "1\n")
    first = git.first_commit_at(base, feature_repo)
    assert first is not None
    assert git.last_commit_at(feature_repo) >= first


def test_commits_between_counts_forward(feature_repo):
    base = git.current_sha(feature_repo)
    commit(feature_repo, "a.txt", "1\n")
    commit(feature_repo, "b.txt", "2\n")
    assert git.commits_between(base, feature_repo) == 2


def test_commits_between_returns_none_after_history_is_rewritten(feature_repo):
    """A rebased-away sha is not an ancestor; the caller must decide, not this."""
    commit(feature_repo, "a.txt", "1\n")
    orphaned = git.current_sha(feature_repo)
    git_run(feature_repo, "reset", "-q", "--hard", "HEAD~1")
    assert git.commits_between(orphaned, feature_repo) is None


def test_is_ancestor_detects_a_merge(feature_repo):
    commit(feature_repo, "a.txt", "1\n")
    head = git.current_sha(feature_repo)
    assert not git.is_ancestor(head, TRUNK, feature_repo)
    git_run(feature_repo, "checkout", "-q", TRUNK)
    git_run(feature_repo, "merge", "-q", "--no-ff", "-m", "merge", "feat/checkout")
    assert git.is_ancestor(head, TRUNK, feature_repo)


def test_work_in_flight_is_counted_without_reading_it(feature_repo):
    """Dirty and untracked files are numbers, never names."""
    clean = git.working_tree_stats(feature_repo)
    assert not clean.is_dirty

    (feature_repo / "seed.txt").write_text("one\ntwo\n")
    (feature_repo / "untracked_customer_list.csv").write_text("alice\n")

    stats = git.working_tree_stats(feature_repo)
    assert stats.dirty_files_count == 1
    assert stats.untracked_files_count == 1
    assert stats.lines_added == 1
    assert stats.lines_deleted == 0
    assert "customer" not in str(stats.model_dump())


def test_work_in_flight_in_a_repository_with_no_commits_is_zero(tmp_path: Path):
    git_run(tmp_path, "init", "-q")
    (tmp_path / "new.txt").write_text("x\n")
    stats = git.working_tree_stats(tmp_path)
    assert stats.dirty_files_count == 0
    assert stats.untracked_files_count == 1


# -- change size --------------------------------------------------------------------


def test_no_change_is_reported_as_zero(git_repo):
    stats = git.change_stats(git.current_sha(git_repo), git_repo)
    assert (stats.files_changed_count, stats.lines_added, stats.lines_deleted) == (
        0,
        0,
        0,
    )


def test_additions_and_deletions_are_counted_separately(feature_repo):
    base = git.current_sha(feature_repo)
    commit(feature_repo, "seed.txt", "replaced\nlines\n")
    commit(feature_repo, "other.txt", "new\n")

    stats = git.change_stats(base, feature_repo)
    assert stats.files_changed_count == 2
    assert stats.lines_added == 3
    assert stats.lines_deleted == 1
    assert stats.commits_count == 2


def test_a_missing_base_sha_yields_empty_stats_rather_than_a_guess(git_repo):
    assert git.change_stats(None, git_repo).files_changed_count == 0


def test_an_unresolvable_base_sha_reports_nothing_rather_than_something_wrong(git_repo):
    stats = git.change_stats("0" * 40, git_repo)
    assert stats.files_changed_count == 0
    assert stats.commits_count == 0


# -- the privacy guarantee -------------------------------------------------------------


def test_change_stats_are_counts_and_nothing_else(feature_repo):
    base = git.current_sha(feature_repo)
    commit(feature_repo, "customer_records.csv", "name,ssn\nalice,123\n")

    stats = git.change_stats(base, feature_repo)
    payload = stats.model_dump_json()

    assert "customer_records" not in payload
    assert "ssn" not in payload
    assert set(stats.model_dump()) == {
        "files_changed_count",
        "lines_added",
        "lines_deleted",
        "commits_count",
    }
