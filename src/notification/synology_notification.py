"""DSM notification rules, for switching one event: the container-stop alert.

Since DSM 7.2 each delivery channel (mail, push, webhook, CMS) points at a
rule, and a rule holds an on/off switch per event. The call shapes follow
Control Panel's own NotificationVueBundle.js.
"""

import json
from typing import Any, Dict, List

from utils.synology_api import SynologyAPIClient

_STOP_TITLE = "stopped unexpectedly"
# The client's codes for a call that got no answer from DSM: the write may still have landed.
_NO_ANSWER = frozenset({"network_error", "unknown_error"})
STOP_ALERT_OFF_NOTE = (
    "Crash alerts for every container are silent until "
    "synology_container_stop_alert_set runs with enabled=true."
)


class SynologyNotification:
    """Reads DSM notification rules and the events they switch."""

    def __init__(
        self,
        base_url: str,
        session_id: str,
        verify_ssl: bool = False,
        syno_token: str | None = None,
    ):
        self._api = SynologyAPIClient(base_url, session_id, verify_ssl, syno_token=syno_token)
        self.template_api = "SYNO.Core.Notification.Advance.FilterSettings.Template"
        self.events_api = "SYNO.Core.Notification.Advance.FilterSettings"

    def list_rules(self) -> Dict[str, Any]:
        """List the notification rules with the channels that use each."""
        return self._api.post(self.template_api, "list", 1)

    def get_rule(self, template_id: int) -> Dict[str, Any]:
        """Get one rule with the on/off switch of every event."""
        return self._api.post(self.template_api, "get", 1, {"template_id": str(template_id)})

    def list_events(self) -> Dict[str, Any]:
        """List every notification event DSM knows."""
        return self._api.post(self.events_api, "list", 2)

    def set_rule_event(
        self, template_id: int, template_name: str, tag: str, enabled: bool
    ) -> Dict[str, Any]:
        """Switch one event in one rule; DSM keeps every event the call does not name."""
        return self._api.post(
            self.template_api,
            "set",
            1,
            {
                "template_id": str(template_id),
                "template_name": json.dumps(template_name),
                "settings": json.dumps([{"tag": tag, "enabled": enabled}]),
            },
        )

    def set_stop_alert(
        self, tag: str, rule_ids: List[int] | None, enabled: bool
    ) -> Dict[str, Any]:
        """Switch the event in the configured rules, checking every write.

        Every refusal comes before the first write. Each write is read back:
        the event must have moved and no other event in the rule may have.
        """
        if not tag or not rule_ids:
            return _failure("not_configured", "Set MCP_STOP_ALERT_TAG and MCP_STOP_ALERT_RULES first")
        rules = self.list_rules()
        if not rules.get("success"):
            return rules
        by_id = {rule.get("template_id"): rule for rule in rules.get("data", {}).get("templates", [])}
        unknown = [rid for rid in rule_ids if rid not in by_id]
        if unknown:
            return _failure("unknown_rule", f"No notification rule with id {_ids(unknown)}")
        defaults = [rid for rid in rule_ids if (by_id[rid].get("config") or {}).get("is_default")]
        if defaults:
            return _failure(
                "default_rule",
                f"Rule {_ids(defaults)} is a DSM default rule, which DSM does not let anyone edit",
            )
        before = {}
        for rid in rule_ids:
            detail = self.get_rule(rid)
            if not detail.get("success"):
                return detail
            before[rid] = _switches(detail)
            if tag not in before[rid]:
                return _failure("tag_missing", f"Rule {rid} ({by_id[rid].get('name')}) has no event {tag}")

        results = []
        error = None
        for rid in rule_ids:
            name = by_id[rid].get("name")
            if error is not None:
                outcome = "not_reached"
            elif before[rid][tag] == enabled:
                outcome = "unchanged"
            else:
                outcome, error = self._switch_one(rid, name, tag, enabled, before[rid])
            results.append({"template_id": rid, "name": name, "result": outcome})

        data: Dict[str, Any] = {
            "enabled": enabled,
            "rules": results,
            "status": self.stop_alert_status(tag, rule_ids),
        }
        if not enabled:
            data["note"] = STOP_ALERT_OFF_NOTE
        unused = [rid for rid in rule_ids if not by_id[rid].get("used_by")]
        if unused:
            data["warning"] = (
                f"Rule {_ids(unused)} is used by no channel, so switching it changes no alert; "
                "the status shows which rules the channels use now."
            )
        response: Dict[str, Any] = {"success": error is None, "data": data}
        if error is not None:
            response["error"] = error
        return response

    def _switch_one(
        self, rid: int, name: str, tag: str, enabled: bool, before: Dict[str, Any]
    ) -> tuple[str, Dict[str, str] | None]:
        written = self.set_rule_event(rid, name, tag, enabled)
        if not written.get("success"):
            code = (written.get("error") or {}).get("code")
            if code in _NO_ANSWER:
                return "unknown", {
                    "code": "set_unknown",
                    "message": f"DSM did not answer the change to rule {rid} ({name}): {code}. "
                    "Its state is unknown; data.status shows what DSM reads now.",
                }
            return "failed", {
                "code": "set_failed",
                "message": f"DSM refused the change to rule {rid} ({name}): {written.get('error')}",
            }
        after = self.get_rule(rid)
        if not after.get("success"):
            return "failed", {
                "code": "verify_failed",
                "message": f"Rule {rid} ({name}) could not be read back after the change",
            }
        found = _switches(after)
        expected = {**before, tag: enabled}
        if found != expected:
            # What a hand restore needs: each event that moved, with its value before the write.
            changed = [
                {"tag": event, "before": before.get(event), "after": found.get(event)}
                for event in sorted(set(expected) | set(found), key=str)
                if found.get(event) != expected.get(event)
            ]
            return "failed", {
                "code": "verify_failed",
                "message": f"Rule {rid} ({name}) does not read back as expected after the change",
                "changed_events": changed,
            }
        return "changed", None

    def stop_alert_status(self, tag: str, rule_ids: List[int]) -> Dict[str, Any]:
        """Report the event's switch in every rule a channel uses.

        Without a tag, list the events that look like the container-stop
        alert, so the tag can be picked once and configured.
        """
        if not tag:
            return self._stop_alert_candidates()

        rules = self.list_rules()
        if not rules.get("success"):
            return rules
        templates = rules.get("data", {}).get("templates", [])
        warning_id, warning = None, None
        if rule_ids:
            warning_rule = _warning_rule(templates)
            if warning_rule is not None:
                warning_id = warning_rule.get("template_id")
                detail = self.get_rule(warning_id)
                if not detail.get("success"):
                    return detail
                warning = _switches(detail)
        title = None
        report = []
        for rule in templates:
            used_by = [use for use in rule.get("used_by") or [] if isinstance(use, dict)]
            template_id = rule.get("template_id")
            # A configured rule stays visible even when no channel uses it any more.
            if not used_by and template_id not in rule_ids:
                continue
            detail = self.get_rule(template_id)
            if not detail.get("success"):
                return detail
            event = _find_event(detail, tag)
            if event is not None and title is None:
                title = event.get("title")
            entry = {
                "template_id": template_id,
                "name": rule.get("name"),
                "is_default": bool((rule.get("config") or {}).get("is_default")),
                # Only the channel kind: a use also carries addresses and webhook names.
                "channels": sorted({use["target_type"] for use in used_by if use.get("target_type")}),
                "enabled": event.get("enabled") if event is not None else None,
                "switched": template_id in rule_ids,
            }
            if warning is not None and entry["switched"] and template_id != warning_id:
                # A switched rule stands in for DSM's "Warning" rule; any other event
                # it handles differently is an alert that may have gone quiet.
                own = _switches(detail)
                entry["differs_from_warning"] = [
                    {"tag": other, "rule": own.get(other), "warning": warning.get(other)}
                    for other in sorted(set(own) | set(warning), key=str)
                    if other != tag and own.get(other) != warning.get(other)
                ]
            report.append(entry)
        listed = {rule.get("template_id") for rule in templates}
        report.extend(
            {
                "template_id": rid,
                "name": None,
                "is_default": None,
                "channels": [],
                "enabled": None,
                "switched": True,
                "missing": True,
            }
            for rid in rule_ids
            if rid not in listed
        )
        return {
            "success": True,
            "data": {"configured": True, "tag": tag, "title": title, "rules": report},
        }

    def _stop_alert_candidates(self) -> Dict[str, Any]:
        events = self.list_events()
        if not events.get("success"):
            return events
        candidates = [
            {"tag": event.get("tag"), "title": event.get("title"), "level": event.get("level")}
            for event in events.get("data", {}).get("All", [])
            if isinstance(event, dict) and _STOP_TITLE in str(event.get("title", "")).lower()
        ]
        return {"success": True, "data": {"configured": False, "candidates": candidates}}


def _warning_rule(templates: List[Dict[str, Any]]) -> Dict[str, Any] | None:
    """DSM's built-in "Warning" rule, found the way Control Panel finds it."""
    for rule in templates:
        config = rule.get("config") or {}
        if config.get("is_default") and config.get("default_type") == "Warning":
            return rule
    return None


def _failure(code: str, message: str) -> Dict[str, Any]:
    return {"success": False, "error": {"code": code, "message": message}}


def _ids(ids: List[int]) -> str:
    return ", ".join(str(rid) for rid in ids)


def _switches(detail: Dict[str, Any]) -> Dict[str, Any]:
    """Every event's on/off in one rule, by tag."""
    return {
        event.get("tag"): event.get("enabled")
        for event in detail.get("data", {}).get("All", [])
        if isinstance(event, dict)
    }


def _find_event(detail: Dict[str, Any], tag: str) -> Dict[str, Any] | None:
    for event in detail.get("data", {}).get("All", []):
        if isinstance(event, dict) and event.get("tag") == tag:
            return event
    return None
