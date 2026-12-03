"""Build importable inactive n8n workflows. Stable UUIDs keep re-exports reviewable."""

import json
import uuid
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "workflows/n8n"


def ident(label):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "studio-local/" + label))


def save(slug, label, start, method, path, *, body=None, kind="schedule", telegram=False, idempotent=False):
    def node(name, typ, version, params, x, **kw):
        return {
            "id": ident(slug + name),
            "name": name,
            "type": "n8n-nodes-base." + typ,
            "typeVersion": version,
            "position": [x, 180],
            "parameters": params,
            **kw,
        }

    if kind == "schedule":
        trigger = node(
            "Scheduled run",
            "scheduleTrigger",
            1.2,
            {"rule": {"interval": [{"field": "cronExpression", "expression": start}]}},
            0,
        )
    elif kind == "telegram":
        trigger = node(
            "Authorized Telegram updates",
            "telegramTrigger",
            1.2,
            {"updates": ["message", "callback_query"], "additionalFields": {}},
            0,
        )
    else:
        trigger = node(
            "Authenticated request",
            "webhook",
            2,
            {
                "httpMethod": "POST",
                "path": "studio-" + slug,
                "authentication": "headerAuth",
                "responseMode": "lastNode",
                "options": {},
            },
            0,
            webhookId=ident(slug + "webhook"),
        )
    params = {
        "method": method,
        "url": path if path.startswith("=") else "http://api:8000/api/v1/" + path,
        "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth",
        "options": {"timeout": 60000},
    }
    if idempotent:
        params.update(
            sendHeaders=True,
            headerParameters={
                "parameters": [
                    {"name": "Idempotency-Key", "value": "={{ $json.headers['idempotency-key'] || '' }}"}
                ]
            },
        )
    if body:
        params.update(sendBody=True, specifyBody="json", jsonBody=body)
    call = node(
        "Call Studio API",
        "httpRequest",
        4.2,
        params,
        250,
        retryOnFail=kind == "schedule",
        maxTries=2,
        waitBetweenTries=3000,
    )
    chain = [trigger, call]
    if telegram:
        chain.append(
            node(
                "Reply to authorized operator",
                "telegram",
                1.2,
                {
                    "chatId": "={{ $json.chat_id }}",
                    "text": "={{ $json.text }}",
                    "additionalFields": {"appendAttribution": False},
                },
                500,
            )
        )
    note = node(
        "Configuration",
        "stickyNote",
        1,
        {
            "content": "## "
            + label
            + "\nSet HTTP Header Auth on the Studio request to Authorization: Bearer <operator token>. "
            + (
                "Select the bot credential on both Telegram nodes. The API checks a private chat and allowed sender."
                if telegram
                else "Assign a separate inbound header credential to any Webhook node. Inspect failed executions before retrying."
            )
            + "\nImport inactive, test with the mock Studio, then activate.",
            "width": 540,
            "height": 160,
        },
        0,
    )
    note["position"] = [0, -60]
    connections = {
        a["name"]: {"main": [[{"node": b["name"], "type": "main", "index": 0}]]}
        for a, b in zip(chain, chain[1:])
    }
    workflow = {
        "name": "Studio • " + label,
        "nodes": chain + [note],
        "connections": connections,
        "active": False,
        "settings": {
            "executionOrder": "v1",
            "timezone": "America/New_York",
            "saveDataSuccessExecution": "none",
        },
        "pinData": {},
        "versionId": ident(slug),
        "tags": [],
    }
    (OUT / (slug + ".json")).write_text(json.dumps(workflow, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    save("daily-trends", "Daily topic discovery", "0 8 * * *", "POST", "trends/discover")
    for slug, name in [("manual-idea", "Manual idea submission"), ("produce", "Start production")]:
        save(
            slug,
            name,
            None,
            "POST",
            "projects",
            body="={{ JSON.stringify($json.body) }}",
            kind="webhook",
            idempotent=True,
        )
    save(
        "telegram",
        "Telegram text, voice and callbacks",
        None,
        "POST",
        "automation/telegram",
        kind="telegram",
        telegram=True,
        body="={{ JSON.stringify($json) }}",
    )
    for slug, title in [
        ("completed", "Production completion notifications"),
        ("failed", "Failed production notifications"),
    ]:
        save(slug, title, "*/5 * * * *", "POST", "automation/notifications/" + slug)
    save(
        "approval",
        "Human approval callback",
        None,
        "POST",
        "=http://api:8000/api/v1/projects/{{ encodeURIComponent($json.body.project_id) }}/{{ $json.body.decision === 'approve' ? 'approve' : 'reject' }}",
        kind="webhook",
        body="={{ JSON.stringify({version:$json.body.version,reason:$json.body.reason || ''}) }}",
    )
    save(
        "scheduled-publishing",
        "Scheduled development deliveries",
        "*/2 * * * *",
        "POST",
        "publications/dispatch",
    )
    save("analytics", "Authorized analytics collection", "15 */6 * * *", "POST", "automation/analytics")
    for period, cron in [("daily", "0 20 * * *"), ("monthly", "0 9 1 * *")]:
        save(
            period + "-budget",
            period.capitalize() + " budget report",
            cron,
            "GET",
            "automation/budget/" + period,
        )
