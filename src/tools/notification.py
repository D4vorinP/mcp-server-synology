"""The container-stop alert switch: one DSM notification event, in the configured rules.

Declarative tool catalog: description, JSON schema, handler and MCP safety
annotations live on one object, so a tool cannot ship without a classification.
"""

from tools._common import DESTRUCTIVE, READ_ONLY, TN, ToolSpec, nas_required

TOOLS = (
    ToolSpec(
        name="synology_container_stop_alert_status",
        description="Report, for every DSM notification rule a channel uses, whether the "
        "'Container stopped unexpectedly' alert is on, and which rules the switch acts on "
        "(MCP_STOP_ALERT_RULES). Without MCP_STOP_ALERT_TAG it lists the candidate events "
        "to take the tag from.",
        schema=TN,
        handler="_handle_notification_call",
        handler_kwargs={"method_name": "stop_alert_status"},
        annotations=READ_ONLY,
    ),
    ToolSpec(
        name="synology_container_stop_alert_set",
        description="Switch DSM's 'Container stopped unexpectedly' alert off or on in the "
        "configured notification rules (MCP_STOP_ALERT_RULES). Turn it off before stopping, "
        "restarting or rebuilding containers on purpose, and on again after the last check: "
        "while it is off, a real crash of any container sends no alert on those rules' channels.",
        schema=nas_required(
            {
                "enabled": {
                    "type": "boolean",
                    "description": "false switches the alert off, true switches it on again",
                }
            },
            ["enabled"],
        ),
        handler="_handle_notification_call",
        handler_kwargs={"method_name": "stop_alert_set"},
        annotations=DESTRUCTIVE,
    ),
)
