"""The container-stop alert switch: one DSM notification event, in the configured rules.

Declarative tool catalog: description, JSON schema, handler and MCP safety
annotations live on one object, so a tool cannot ship without a classification.
"""

from tools._common import READ_ONLY, TN, ToolSpec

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
)
