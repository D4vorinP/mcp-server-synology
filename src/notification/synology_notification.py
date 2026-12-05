"""DSM notification rules, for switching one event: the container-stop alert.

Since DSM 7.2 each delivery channel (mail, push, webhook, CMS) points at a
rule, and a rule holds an on/off switch per event. The call shapes follow
Control Panel's own NotificationVueBundle.js.
"""

from typing import Any, Dict, List

from utils.synology_api import SynologyAPIClient

_STOP_TITLE = "stopped unexpectedly"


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
        title = None
        report = []
        for rule in rules.get("data", {}).get("templates", []):
            used_by = [use for use in rule.get("used_by") or [] if isinstance(use, dict)]
            if not used_by:
                continue
            template_id = rule.get("template_id")
            detail = self.get_rule(template_id)
            if not detail.get("success"):
                return detail
            event = _find_event(detail, tag)
            if event is not None and title is None:
                title = event.get("title")
            report.append(
                {
                    "template_id": template_id,
                    "name": rule.get("name"),
                    "is_default": bool((rule.get("config") or {}).get("is_default")),
                    # Only the channel kind: a use also carries addresses and webhook names.
                    "channels": sorted({use["target_type"] for use in used_by if use.get("target_type")}),
                    "enabled": event.get("enabled") if event is not None else None,
                    "switched": template_id in rule_ids,
                }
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


def _find_event(detail: Dict[str, Any], tag: str) -> Dict[str, Any] | None:
    for event in detail.get("data", {}).get("All", []):
        if isinstance(event, dict) and event.get("tag") == tag:
            return event
    return None
