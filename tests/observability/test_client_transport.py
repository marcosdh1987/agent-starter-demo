"""Configuration, routing and sinks: one contract, two destinations."""

from __future__ import annotations

import httpx
import pytest

from observability.client.config import (
    DEFAULT_LOCAL_ENDPOINT,
    DEFAULT_TRUNK_BRANCHES,
    ClientConfig,
    ObservabilityMode,
    load_config,
    read_dotenv,
)
from observability.client.sinks import (
    EVENTS_PATH,
    OBSERVATIONS_PATH,
    HttpSink,
    NullSink,
    TelemetrySink,
    build_sink,
    route,
)
from tests.observability.conftest import event, git_run, observation

# -- configuration ------------------------------------------------------------


def test_telemetry_is_off_until_someone_opts_in(monkeypatch):
    """A fresh clone sends nothing: emitting is opt-in, never the default."""
    monkeypatch.delenv("OBSERVABILITY_MODE", raising=False)
    monkeypatch.delenv("OBSERVABILITY_ENDPOINT", raising=False)
    config = load_config(repository="checkout-api")
    assert config.mode is ObservabilityMode.DISABLED
    assert not config.enabled
    assert isinstance(build_sink(config), NullSink)


def test_local_mode_defaults_to_a_pilot_endpoint_on_this_machine(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_MODE", "local")
    monkeypatch.delenv("OBSERVABILITY_ENDPOINT", raising=False)
    config = load_config(repository="checkout-api")
    assert config.mode is ObservabilityMode.LOCAL
    assert config.endpoint == DEFAULT_LOCAL_ENDPOINT
    # The doctor tells "nothing configured" apart from "backend down".
    assert config.endpoint_explicit is False


def test_pointing_at_the_central_observatory_changes_only_the_endpoint(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_MODE", "remote")
    monkeypatch.setenv("OBSERVABILITY_ENDPOINT", "https://observatory.example.com/")
    config = load_config(repository="checkout-api")
    assert config.mode is ObservabilityMode.REMOTE
    assert config.endpoint == "https://observatory.example.com"
    assert config.endpoint_explicit is True
    assert config.repository == "checkout-api"


def test_dimensions_are_inferred_from_git_without_any_configuration(
    git_repo, monkeypatch
):
    """A fresh clone reports repository, project and organization on its own,
    and the remote URL itself never reaches the configuration."""
    from observability.client import git
    from observability.client.factories import build_bundle

    for name in ("OBSERVABILITY_ORGANIZATION", "OBSERVABILITY_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    remote = "git@github.com:acme/checkout-api.git"
    git_run(git_repo, "remote", "add", "origin", remote)

    config = build_bundle(git_repo).config

    assert config.repository == "checkout-api"
    assert config.project == "checkout-api"
    assert config.organization == "acme"
    assert remote not in str(config)
    assert "github.com" not in str(config)
    assert git.organization_hint(git_repo) == "acme"


def test_an_unrecognised_mode_disables_telemetry_rather_than_failing(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_MODE", "banana")
    assert not load_config(repository="r").enabled


def test_project_defaults_to_the_repository_when_unset(monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_PROJECT", raising=False)
    assert load_config(repository="checkout-api").project == "checkout-api"


def test_the_organisation_hint_is_used_when_nothing_is_configured(monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_ORGANIZATION", raising=False)
    assert load_config(repository="r", organization_hint="acme").organization == "acme"


def test_trunk_branches_have_a_sensible_default(monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_TRUNK_BRANCHES", raising=False)
    assert load_config(repository="r").trunk_branches == DEFAULT_TRUNK_BRANCHES


def test_trunk_branches_are_configurable(monkeypatch):
    monkeypatch.setenv("OBSERVABILITY_TRUNK_BRANCHES", "trunk, release ")
    assert load_config(repository="r").trunk_branches == ("trunk", "release")


def test_config_carries_no_developer_field():
    assert set(ClientConfig.__dataclass_fields__).isdisjoint(
        {"developer", "email", "username", "author"}
    )


# -- routing --------------------------------------------------------------------


def test_delivery_evidence_and_ai_evidence_go_to_different_endpoints():
    assert route(event("branch_snapshot")) == EVENTS_PATH
    assert route(observation()) == OBSERVATIONS_PATH


def test_the_sink_builds_the_right_url_for_each_family(config):
    sink = HttpSink(config)
    assert sink.url_for(event("branch_snapshot")) == "http://localhost:8095/events"
    assert sink.url_for(observation()) == "http://localhost:8095/ai-observations"


# -- sinks -----------------------------------------------------------------------


def test_disabled_mode_selects_the_null_sink(config):
    disabled = ClientConfig(**{**config.__dict__, "mode": ObservabilityMode.DISABLED})
    sink = build_sink(disabled)
    assert isinstance(sink, NullSink)
    assert sink.emit(event("branch_snapshot")) is False


def test_local_and_remote_share_one_sink_implementation(config):
    assert isinstance(build_sink(config), HttpSink)
    remote = ClientConfig(**{**config.__dict__, "mode": ObservabilityMode.REMOTE})
    assert isinstance(build_sink(remote), HttpSink)


def test_both_sinks_satisfy_the_protocol(config):
    assert isinstance(NullSink(), TelemetrySink)
    assert isinstance(HttpSink(config), TelemetrySink)


def test_the_http_sink_posts_the_record(config, monkeypatch):
    captured: dict = {}

    def fake_post(url, *, json, headers, timeout):
        captured.update(url=url, json=json, timeout=timeout)
        return httpx.Response(202, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert HttpSink(config).emit(event("branch_snapshot")) is True
    assert captured["url"] == "http://localhost:8095/events"
    assert captured["json"]["event_type"] == "branch_snapshot"
    assert captured["timeout"] == 0.5


def test_an_api_key_is_sent_as_a_bearer_token(config, monkeypatch):
    keyed = ClientConfig(**{**config.__dict__, "api_key": "s3cret"})
    captured: dict = {}

    def fake_post(url, *, json, headers, timeout):
        captured.update(headers=headers)
        return httpx.Response(202, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    HttpSink(keyed).emit(observation())
    assert captured["headers"]["authorization"] == "Bearer s3cret"


@pytest.mark.parametrize(
    "failure",
    [
        httpx.ConnectError("down"),
        httpx.ReadTimeout("slow"),
        httpx.ConnectTimeout("no route"),
        httpx.RemoteProtocolError("garbage"),
    ],
)
def test_a_transport_failure_is_swallowed(config, monkeypatch, failure):
    def fake_post(url, **_):
        raise failure

    monkeypatch.setattr(httpx, "post", fake_post)
    assert HttpSink(config).emit(event("branch_snapshot")) is False


def test_the_sink_uses_the_configured_short_timeout_and_never_retries(
    config, monkeypatch
):
    """One attempt, bounded by the timeout. No queue, no retry loop."""
    attempts: list[float] = []

    def fake_post(url, *, timeout, **_):
        attempts.append(timeout)
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(httpx, "post", fake_post)
    assert HttpSink(config).emit(event("branch_snapshot")) is False
    assert attempts == [config.timeout_seconds]


@pytest.mark.parametrize("code", [400, 422, 500, 503])
def test_an_error_response_is_reported_but_never_raised(config, monkeypatch, code):
    def fake_post(url, **_):
        return httpx.Response(code, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    assert HttpSink(config).emit(event("branch_snapshot")) is False


# -- .env, which is what hooks actually read ---------------------------------


def test_dotenv_supplies_settings_a_hook_would_otherwise_never_see(
    tmp_path, monkeypatch
):
    """Git and Claude Code hooks inherit no shell profile."""
    monkeypatch.delenv("OBSERVABILITY_ENDPOINT", raising=False)
    monkeypatch.delenv("OBSERVABILITY_PROJECT", raising=False)
    (tmp_path / ".env").write_text(
        "# a comment\n"
        "OBSERVABILITY_MODE=remote\n"
        'OBSERVABILITY_ENDPOINT="https://observatory.example.com"\n'
        "export OBSERVABILITY_PROJECT=payments\n"
        "ANTHROPIC_API_KEY=not-ours-to-read\n"
    )

    config = load_config(repository="payments-agent", root=tmp_path)

    assert config.mode is ObservabilityMode.REMOTE
    assert config.endpoint == "https://observatory.example.com"
    assert config.project == "payments"


def test_a_real_environment_variable_beats_dotenv(tmp_path, monkeypatch):
    """`OBSERVABILITY_MODE=disabled make ...` must win over the file."""
    (tmp_path / ".env").write_text("OBSERVABILITY_MODE=remote\n")
    monkeypatch.setenv("OBSERVABILITY_MODE", "disabled")

    assert not load_config(repository="r", root=tmp_path).enabled


def test_a_blank_dotenv_value_falls_through_to_the_default(tmp_path, monkeypatch):
    """`.env.example` ships the keys empty; empty must not mean empty-string."""
    monkeypatch.delenv("OBSERVABILITY_PROJECT", raising=False)
    (tmp_path / ".env").write_text("OBSERVABILITY_PROJECT=\n")

    assert load_config(repository="payments-agent", root=tmp_path).project == (
        "payments-agent"
    )


def test_a_missing_or_unreadable_dotenv_is_harmless(tmp_path, monkeypatch):
    monkeypatch.delenv("OBSERVABILITY_ENDPOINT", raising=False)
    assert load_config(repository="r", root=tmp_path).endpoint == DEFAULT_LOCAL_ENDPOINT
    assert read_dotenv(tmp_path) == {}


def test_dotenv_reads_only_this_packages_keys(tmp_path):
    (tmp_path / ".env").write_text(
        "ANTHROPIC_API_KEY=secret\nOBSERVABILITY_PROJECT=payments\n"
    )
    assert read_dotenv(tmp_path) == {"OBSERVABILITY_PROJECT": "payments"}
