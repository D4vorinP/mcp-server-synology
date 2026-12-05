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
