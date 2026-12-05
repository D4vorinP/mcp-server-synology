"""Container-stop alert: DSM notification rules (SYNO.Core.Notification.Advance.FilterSettings*)."""

import asyncio
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

TEMPLATE_API = "SYNO.Core.Notification.Advance.FilterSettings.Template"
EVENTS_API = "SYNO.Core.Notification.Advance.FilterSettings"
TAG = "ContainerStoppedUnexpectedly"


def _notification():
    from notification.synology_notification import SynologyNotification

    return SynologyNotification(
        "https://nas.example.com:5001",
        "sid_xyz",
        verify_ssl=False,
        syno_token="tok_abc",
    )


def _ok(data):
    response = MagicMock()
    response.json.return_value = {"success": True, "data": data}
    response.raise_for_status = MagicMock()
    return response


def _rules(*templates):
    return {"success": True, "data": {"templates": list(templates)}}


def _rule(template_id, name, *, default=False, used_by=()):
    return {
        "template_id": template_id,
        "name": name,
        "config": {"is_default": default},
        "used_by": list(used_by),
    }


def _detail(name, events):
    """A Template get answer; `events` maps tag to enabled."""
    return {
        "success": True,
        "data": {
            "template_name": name,
            "All": [
                {"tag": tag, "enabled": enabled, "title": f"title of {tag}", "level": "NOTIFICATION_WARN"}
                for tag, enabled in events.items()
            ],
        },
    }


def test_rule_list_get_and_events_wire_format():
    notification = _notification()

    with patch(
        "utils.synology_api.requests.post",
        side_effect=[_ok({"templates": []}), _ok({"All": []}), _ok({"All": []})],
    ) as post:
        notification.list_rules()
        notification.get_rule(7)
        notification.list_events()

    list_data, get_data, events_data = (call.kwargs["data"] for call in post.call_args_list)
    assert (list_data["api"], list_data["method"], list_data["version"]) == (TEMPLATE_API, "list", "1")
    assert (get_data["api"], get_data["method"], get_data["version"]) == (TEMPLATE_API, "get", "1")
    assert get_data["template_id"] == "7"
    assert (events_data["api"], events_data["method"], events_data["version"]) == (EVENTS_API, "list", "2")


def test_status_without_tag_lists_candidates():
    notification = _notification()
    events = {
        "success": True,
        "data": {
            "All": [
                {"tag": TAG, "title": "Container %NAME% stopped unexpectedly", "level": "NOTIFICATION_WARN"},
                {"tag": "DiskFull", "title": "Disk full", "level": "NOTIFICATION_ERROR"},
            ]
        },
    }

    with patch.object(notification, "list_events", return_value=events), patch.object(
        notification, "list_rules"
    ) as list_rules:
        result = notification.stop_alert_status("", [])

    assert result == {
        "success": True,
        "data": {
            "configured": False,
            "candidates": [
                {"tag": TAG, "title": "Container %NAME% stopped unexpectedly", "level": "NOTIFICATION_WARN"}
            ],
        },
    }
    list_rules.assert_not_called()


def test_status_reports_each_rule_in_use():
    notification = _notification()
    rules = _rules(
        _rule(1, "Warning", default=True, used_by=[{"target_type": "mail", "address": "someone@example.com"}]),
        _rule(7, "Home", used_by=[{"target_type": "pushservice"}]),
        _rule(9, "Unused"),
    )
    details = {1: _detail("Warning", {TAG: True, "Other": True}), 7: _detail("Home", {TAG: False})}

    with patch.object(notification, "list_rules", return_value=rules), patch.object(
        notification, "get_rule", side_effect=details.__getitem__
    ) as get_rule:
        result = notification.stop_alert_status(TAG, [7])

    assert result["success"] is True
    assert result["data"]["configured"] is True
    assert result["data"]["tag"] == TAG
    assert result["data"]["title"] == f"title of {TAG}"
    assert result["data"]["rules"] == [
        {"template_id": 1, "name": "Warning", "is_default": True, "channels": ["mail"], "enabled": True, "switched": False},
        {"template_id": 7, "name": "Home", "is_default": False, "channels": ["pushservice"], "enabled": False, "switched": True},
    ]
    assert get_rule.call_count == 2
    assert "someone@example.com" not in json.dumps(result)


def test_status_marks_rule_without_tag():
    notification = _notification()
    rules = _rules(_rule(7, "Home", used_by=[{"target_type": "pushservice"}]))

    with patch.object(notification, "list_rules", return_value=rules), patch.object(
        notification, "get_rule", return_value=_detail("Home", {"Other": True})
    ):
        result = notification.stop_alert_status(TAG, [7])

    assert result["data"]["rules"][0]["enabled"] is None


def test_rules_setting_parses_ids(monkeypatch):
    from config import SynologyConfig

    with patch("config.SETTINGS_FILE", Path("/nonexistent/settings.json")):
        monkeypatch.delenv("MCP_STOP_ALERT_RULES", raising=False)
        monkeypatch.delenv("MCP_STOP_ALERT_TAG", raising=False)
        unset = SynologyConfig()
        monkeypatch.setenv("MCP_STOP_ALERT_RULES", " 7, 8 ")
        monkeypatch.setenv("MCP_STOP_ALERT_TAG", TAG)
        configured = SynologyConfig()

    assert (unset.stop_alert_tag, unset.stop_alert_rules) == ("", [])
    assert (configured.stop_alert_tag, configured.stop_alert_rules) == (TAG, [7, 8])


def test_malformed_rules_setting_is_not_configured(monkeypatch):
    import mcp_server
    from config import SynologyConfig
    from mcp_server import SynologyMCPServer, ToolFailureError

    with patch("config.SETTINGS_FILE", Path("/nonexistent/settings.json")), patch.dict(
        os.environ, {"MCP_STOP_ALERT_RULES": "7,abc"}
    ):
        parsed = SynologyConfig()
    assert parsed.stop_alert_rules is None
    assert parsed.stop_alert_rules_raw == "7,abc"

    # The server's own config object: test_config reloads the config module,
    # so a fresh `from config import config` can be a different instance.
    monkeypatch.setattr(mcp_server.config, "stop_alert_tag", TAG)
    monkeypatch.setattr(mcp_server.config, "stop_alert_rules", None)
    monkeypatch.setattr(mcp_server.config, "stop_alert_rules_raw", "7,abc")
    server = SynologyMCPServer()
    module = MagicMock()
    with patch.object(server, "_get_base_url", return_value="https://nas:5001"), patch.object(
        server, "_get_notification", return_value=module
    ):
        with pytest.raises(ToolFailureError) as failure:
            asyncio.run(server._handle_notification_call({}, "stop_alert_status"))

    assert failure.value.payload["error"]["code"] == "not_configured"
    assert "7,abc" in failure.value.payload["error"]["message"]
    module.stop_alert_status.assert_not_called()


def test_status_tool_is_registered_read_only(monkeypatch):
    import mcp_server
    from mcp_server import SynologyMCPServer
    from tools import ALL_TOOLS, READ_ONLY

    spec = next(spec for spec in ALL_TOOLS if spec.name == "synology_container_stop_alert_status")
    assert spec.annotations == READ_ONLY

    monkeypatch.setattr(mcp_server.config, "tool_profile", "read_only")
    registry = SynologyMCPServer()._tool_registry
    assert "synology_container_stop_alert_status" in registry
    assert "delete" not in registry


# --- the set tool -------------------------------------------------------------

OFF_NOTE = "Crash alerts for every container are silent until synology_container_stop_alert_set runs with enabled=true."


class _FakeRules:
    """Notification rules held in memory; list_rules, get_rule and set_rule_event act on them."""

    def __init__(self, rules, events, *, fail_set=(), side_effect_on=()):
        self.rules = rules
        self.events = events
        self.fail_set = set(fail_set)
        self.side_effect_on = set(side_effect_on)
        self.sets = []

    def list_rules(self):
        return _rules(*self.rules)

    def get_rule(self, template_id):
        name = next(rule["name"] for rule in self.rules if rule["template_id"] == template_id)
        return _detail(name, self.events[template_id])

    def set_rule_event(self, template_id, template_name, tag, enabled):
        self.sets.append((template_id, template_name, tag, enabled))
        if template_id in self.fail_set:
            return {"success": False, "error": {"code": 400}}
        self.events[template_id][tag] = enabled
        if template_id in self.side_effect_on:
            self.events[template_id]["Other"] = not self.events[template_id]["Other"]
        return {"success": True}


def _wired(fake):
    notification = _notification()
    for method in ("list_rules", "get_rule", "set_rule_event"):
        setattr(notification, method, getattr(fake, method))
    return notification


def _three_rules(tag_state=True):
    rules = [
        _rule(7, "Home", used_by=[{"target_type": "pushservice"}]),
        _rule(8, "Mail rule", used_by=[{"target_type": "mail"}]),
        _rule(10, "Webhook rule", used_by=[{"target_type": "webhook"}]),
    ]
    events = {rid: {TAG: tag_state, "Other": True} for rid in (7, 8, 10)}
    return rules, events


def test_set_rule_event_wire_format():
    notification = _notification()

    with patch("utils.synology_api.requests.post", side_effect=[_ok({})]) as post:
        notification.set_rule_event(7, "Home", TAG, False)

    data = post.call_args.kwargs["data"]
    assert (data["api"], data["method"], data["version"]) == (TEMPLATE_API, "set", "1")
    assert data["template_id"] == "7"
    assert data["template_name"] == '"Home"'
    assert json.loads(data["settings"]) == [{"tag": TAG, "enabled": False}]


def test_set_off_writes_only_configured_rules_and_verifies():
    fake = _FakeRules(*_three_rules())

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert fake.sets == [(7, "Home", TAG, False), (8, "Mail rule", TAG, False)]
    assert result["success"] is True
    assert result["data"]["enabled"] is False
    assert [(r["template_id"], r["result"]) for r in result["data"]["rules"]] == [(7, "changed"), (8, "changed")]
    assert result["data"]["note"] == OFF_NOTE
    assert fake.events[10][TAG] is True
    assert {r["template_id"]: r["enabled"] for r in result["data"]["status"]["data"]["rules"]} == {7: False, 8: False, 10: True}


def test_set_on_carries_no_note():
    fake = _FakeRules(*_three_rules(tag_state=False))

    result = _wired(fake).set_stop_alert(TAG, [7], True)

    assert result["success"] is True
    assert fake.events[7][TAG] is True
    assert "note" not in result["data"]


def test_set_refuses_default_rule():
    rules, events = _three_rules()
    rules[0] = _rule(7, "Warning", default=True, used_by=[{"target_type": "mail"}])
    fake = _FakeRules(rules, events)

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert result["success"] is False
    assert result["error"]["code"] == "default_rule"
    assert "7" in result["error"]["message"]
    assert fake.sets == []


def test_set_refuses_unknown_rule():
    fake = _FakeRules(*_three_rules())

    result = _wired(fake).set_stop_alert(TAG, [7, 99], False)

    assert result["error"]["code"] == "unknown_rule"
    assert "99" in result["error"]["message"]
    assert fake.sets == []


def test_set_refuses_rule_without_tag():
    rules, events = _three_rules()
    del events[8][TAG]
    fake = _FakeRules(rules, events)

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert result["error"]["code"] == "tag_missing"
    assert "8" in result["error"]["message"]
    assert fake.sets == []


@pytest.mark.parametrize(("tag", "rule_ids"), [("", [7]), (TAG, []), (TAG, None)])
def test_set_refuses_when_not_configured(tag, rule_ids):
    fake = _FakeRules(*_three_rules())

    result = _wired(fake).set_stop_alert(tag, rule_ids, False)

    assert result["error"]["code"] == "not_configured"
    assert fake.sets == []


def test_set_is_idempotent():
    fake = _FakeRules(*_three_rules(tag_state=False))

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert fake.sets == []
    assert result["success"] is True
    assert [r["result"] for r in result["data"]["rules"]] == ["unchanged", "unchanged"]


def test_set_partial_failure_names_each_rule():
    rules, events = _three_rules()
    fake = _FakeRules(rules, events, fail_set={8})

    result = _wired(fake).set_stop_alert(TAG, [7, 8, 10], False)

    assert result["success"] is False
    assert result["error"]["code"] == "set_failed"
    assert [r["result"] for r in result["data"]["rules"]] == ["changed", "failed", "not_reached"]
    assert fake.events[7][TAG] is False
    assert fake.events[10][TAG] is True


def test_set_detects_side_effect():
    rules, events = _three_rules()
    fake = _FakeRules(rules, events, side_effect_on={7})

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert result["success"] is False
    assert result["error"]["code"] == "verify_failed"
    assert [r["result"] for r in result["data"]["rules"]] == ["failed", "not_reached"]


def test_set_handler_refuses_non_boolean_enabled(monkeypatch):
    import mcp_server
    from mcp_server import SynologyMCPServer, ToolFailureError

    monkeypatch.setattr(mcp_server.config, "stop_alert_tag", TAG)
    monkeypatch.setattr(mcp_server.config, "stop_alert_rules", [7])
    server = SynologyMCPServer()
    module = MagicMock()
    with patch.object(server, "_get_base_url", return_value="https://nas:5001"), patch.object(
        server, "_get_notification", return_value=module
    ):
        with pytest.raises(ToolFailureError) as failure:
            asyncio.run(server._handle_notification_call({"enabled": "false"}, "stop_alert_set"))

    assert failure.value.payload["error"]["code"] == "invalid_argument"
    module.set_stop_alert.assert_not_called()


def test_set_tool_is_registered_destructive(monkeypatch):
    import mcp_server
    from mcp_server import SynologyMCPServer
    from tools import ALL_TOOLS, DESTRUCTIVE

    spec = next(spec for spec in ALL_TOOLS if spec.name == "synology_container_stop_alert_set")
    assert spec.annotations == DESTRUCTIVE
    assert spec.schema["required"] == ["enabled"]

    monkeypatch.setattr(mcp_server.config, "tool_profile", "no_destructive")
    assert "synology_container_stop_alert_set" not in SynologyMCPServer()._tool_registry


# --- final review fixes ---------------------------------------------------------


def test_status_lists_configured_rules_not_in_use():
    notification = _notification()
    rules = _rules(
        _rule(7, "Home", used_by=[{"target_type": "pushservice"}]),
        _rule(8, "Spare"),
    )
    details = {7: _detail("Home", {TAG: True}), 8: _detail("Spare", {TAG: True})}

    with patch.object(notification, "list_rules", return_value=rules), patch.object(
        notification, "get_rule", side_effect=details.__getitem__
    ):
        result = notification.stop_alert_status(TAG, [7, 8, 99])

    assert result["data"]["rules"] == [
        {"template_id": 7, "name": "Home", "is_default": False, "channels": ["pushservice"], "enabled": True, "switched": True},
        {"template_id": 8, "name": "Spare", "is_default": False, "channels": [], "enabled": True, "switched": True},
        {"template_id": 99, "name": None, "is_default": None, "channels": [], "enabled": None, "switched": True, "missing": True},
    ]


def test_set_warns_when_a_configured_rule_has_no_channel():
    rules, events = _three_rules()
    rules[1] = _rule(8, "Mail rule")
    fake = _FakeRules(rules, events)

    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert result["success"] is True
    assert "8" in result["data"]["warning"]
    assert "no channel" in result["data"]["warning"]


def test_set_verify_failure_names_the_events_that_changed():
    rules, events = _three_rules()
    fake = _FakeRules(rules, events, side_effect_on={7})

    result = _wired(fake).set_stop_alert(TAG, [7], False)

    assert result["error"]["code"] == "verify_failed"
    assert result["error"]["changed_events"] == [{"tag": "Other", "before": True, "after": False}]


# --- the configured rule against DSM's "Warning" rule ------------------------------


def _warning_rule(template_id=2):
    rule = _rule(template_id, "Warning", default=True)
    rule["config"]["default_type"] = "Warning"
    return rule


def test_status_compares_switched_rules_with_warning():
    notification = _notification()
    rules = _rules(_warning_rule(), _rule(4, "My Custom Rule", used_by=[{"target_type": "mail"}]))
    details = {
        2: _detail("Warning", {TAG: True, "DiskFull": True, "UpsLow": True, "Info": False}),
        4: _detail("My Custom Rule", {TAG: False, "DiskFull": True, "UpsLow": False, "Info": False}),
    }

    with patch.object(notification, "list_rules", return_value=rules), patch.object(
        notification, "get_rule", side_effect=details.__getitem__
    ) as get_rule:
        result = notification.stop_alert_status(TAG, [4])

    [entry] = result["data"]["rules"]
    assert entry["template_id"] == 4
    assert entry["differs_from_warning"] == [{"tag": "UpsLow", "rule": False, "warning": True}]
    assert get_rule.call_count == 2


def test_status_reports_no_difference_when_the_copy_matches_warning():
    notification = _notification()
    rules = _rules(_warning_rule(), _rule(4, "My Custom Rule", used_by=[{"target_type": "mail"}]))
    same = {TAG: True, "DiskFull": True, "Info": False}
    details = {2: _detail("Warning", same), 4: _detail("My Custom Rule", dict(same))}

    with patch.object(notification, "list_rules", return_value=rules), patch.object(
        notification, "get_rule", side_effect=details.__getitem__
    ):
        result = notification.stop_alert_status(TAG, [4])

    assert result["data"]["rules"][0]["differs_from_warning"] == []


# --- after the review's minor findings ----------------------------------------------


def test_set_without_an_answer_reports_the_state_unknown():
    rules, events = _three_rules()
    fake = _FakeRules(rules, events)

    def no_answer(template_id, template_name, tag, enabled):
        fake.sets.append((template_id, template_name, tag, enabled))
        return {"success": False, "error": {"code": "network_error", "message": "Read timed out"}}

    fake.set_rule_event = no_answer
    result = _wired(fake).set_stop_alert(TAG, [7, 8], False)

    assert result["success"] is False
    assert result["error"]["code"] == "set_unknown"
    assert "unknown" in result["error"]["message"]
    assert [r["result"] for r in result["data"]["rules"]] == ["unknown", "not_reached"]


def test_alert_handler_resolves_the_nas_and_calls_dsm_off_the_event_loop(monkeypatch):
    import threading
    from unittest.mock import AsyncMock

    import mcp_server
    from mcp_server import SynologyMCPServer

    monkeypatch.setattr(mcp_server.config, "stop_alert_tag", TAG)
    monkeypatch.setattr(mcp_server.config, "stop_alert_rules", [4])
    server = SynologyMCPServer()
    dsm_threads = []
    module = MagicMock()
    module.stop_alert_status.side_effect = lambda tag, rule_ids: (
        dsm_threads.append(threading.get_ident()) or {"success": True, "data": {}}
    )

    async def run():
        await server._handle_notification_call({}, "stop_alert_status")
        return threading.get_ident()

    with patch.object(
        server, "_resolve_base_url", new=AsyncMock(return_value="https://nas:5001")
    ) as resolve, patch.object(
        server, "_get_base_url", side_effect=AssertionError("resolved on the event loop")
    ), patch.object(server, "_get_notification", return_value=module):
        loop_thread = asyncio.run(run())

    resolve.assert_awaited_once()
    assert dsm_threads and dsm_threads[0] != loop_thread


def test_rules_setting_refuses_odd_digits_and_drops_repeats():
    from config import parse_rule_ids

    superscript_two = chr(178)
    assert parse_rule_ids("7," + superscript_two) is None
    assert parse_rule_ids("7,7,8") == [7, 8]


def test_alert_tools_refuse_undeclared_arguments(monkeypatch):
    import mcp_server
    from mcp_server import SynologyMCPServer, ToolFailureError

    monkeypatch.setattr(mcp_server.config, "stop_alert_tag", TAG)
    monkeypatch.setattr(mcp_server.config, "stop_alert_rules", [4])
    server = SynologyMCPServer()
    module = MagicMock()
    with patch.object(server, "_get_base_url", return_value="https://nas:5001"), patch.object(
        server, "_get_notification", return_value=module
    ):
        with pytest.raises(ToolFailureError):
            asyncio.run(server._dispatch_tool("synology_container_stop_alert_status", {"rule_ids": [9]}))

    module.stop_alert_status.assert_not_called()
    assert "synology_container_stop_alert_set" in SynologyMCPServer._STRICT_ARG_TOOLS
