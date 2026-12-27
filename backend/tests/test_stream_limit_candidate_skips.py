"""Stream-limit candidates must be measured before they can join a channel."""

from unittest.mock import Mock

import pytest

from tests.test_audio_cached_ranking import cached_channel  # noqa: F401

pytestmark = pytest.mark.integration


def _measured(stream, bitrate):
    return dict(stream_id=stream["id"], stream_name=stream["name"], stream_url=stream["url"],
                resolution="1920x1080", fps=50, bitrate_kbps=bitrate,
                video_codec="h264", audio_codec="aac", audio_stream_present=True)


def _skipped(stream, reason):
    return dict(stream_id=stream["id"], stream_name=stream["name"], stream_url=stream["url"],
                provider_limit_skipped=True, cached=False, reason_detail=reason)


@pytest.fixture
def limited_channel(cached_channel, monkeypatch):  # noqa: F811
    """Streams 1 and 2 are assigned; stream 3 only matches the channel."""
    service, streams, scheduler, write, stats_write = cached_channel
    candidate = dict(id=3, name="Candidate", url="http://provider.invalid/3", m3u_account=1, stream_stats={})
    manager = Mock()
    manager.get_candidate_streams_for_channel.return_value = [candidate]
    monkeypatch.setattr(
        "apps.automation.automated_stream_manager.AutomatedStreamManager", lambda *a, **kw: manager)
    checking = service._checker_get_automation_config_manager().get_profile("tv")["stream_checking"]
    checking.update(remove_dead_streams=True, grace_period=False, m3u_priority_mode="quality")

    def run(rows, limit, **kwargs):
        checking["stream_limit"] = limit
        scheduler.check_streams_with_limits.return_value = rows
        service.update_tracker.mark_channel_checked = Mock()
        result = service._check_channel_concurrent(
            77, forced_profile_id="tv", force_check_override=True, **kwargs)
        assert not result.get("error"), result
        manager.get_candidate_streams_for_channel.assert_called_once()
        return result, service.update_tracker.mark_channel_checked.call_args.kwargs["checked_stream_ids"]

    return run, streams, candidate, write, stats_write


@pytest.mark.parametrize("reason", [
    "provider_capacity", "active_viewers", "shadow_watchers",
    "provider_usage_unavailable", "viewer_preempted", "stream_in_use",
])
@pytest.mark.parametrize("limit", [2, 3], ids=["full", "free-slot"])
def test_skipped_candidate_is_not_assigned(limited_channel, reason, limit):
    run, (one, two), candidate, write, _ = limited_channel
    result, checked = run(
        [_measured(one, 7000), _measured(two, 6000), _skipped(candidate, reason)], limit)

    assert write.call_args.args[1] == [1, 2]
    assert result["good_streams_count"] == 2
    # Still due for a real measurement on the next check.
    assert sorted(checked) == [1, 2]


@pytest.mark.parametrize("reason", ["provider_capacity", "stream_in_use"])
def test_skipped_assigned_stream_keeps_its_place(limited_channel, reason):
    run, (one, two), candidate, write, _ = limited_channel
    run([_skipped(one, reason), _measured(two, 6000), _measured(candidate, 9000)], 3)
    assert write.call_args.args[1][0] == 1
    assert set(write.call_args.args[1]) == {1, 2, 3}


def test_measured_candidate_can_still_win_a_slot(limited_channel):
    run, (one, two), candidate, write, _ = limited_channel
    run([_measured(one, 7000), _measured(two, 6000), _measured(candidate, 9000)], 2)
    assert write.call_args.args[1] == [3, 1]


def test_probe_only_returns_results_without_assignment_counts(limited_channel):
    run, (one, two), candidate, write, stats_write = limited_channel
    result, _ = run([_measured(one, 7000), _measured(two, 6000), _measured(candidate, 9000)], 3, probe_only=True)
    write.assert_not_called()
    stats_write.assert_called()
    assert len(result["checked_streams"]) == 3
    assert "retained_streams_count" not in result
