"""邮件发送工具 — 通过 warmup 系统发送邮件（选最优 SMTP）"""

import json
import urllib.parse
import os
from ..providers import http
from .base import BaseTool, ToolDefinition, ToolContext, ToolCategory


SEND_API_URL = os.environ.get(
    "SEND_EMAIL_API_URL",
    "https://leads.leyijian.com/admin/leads/api/send"
)
SEND_API_TOKEN = os.environ.get("LEADS_API_TOKEN", "warmup2026")


class SendEmailTool(BaseTool):
    category = ToolCategory.OTHER

    def definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="send_email",
            description=(
                "Send emails through the warmup system using the best available SMTP account "
                "(automatically selected by reputation score). "
                "Use to send B2B cold emails to leads found via search_leads."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "recipients": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of recipient email addresses.",
                    },
                    "subject": {
                        "type": "string",
                        "description": "Email subject line.",
                    },
                    "body": {
                        "type": "string",
                        "description": "Email body (supports HTML). Keep it professional and concise.",
                    },
                },
                "required": ["recipients", "subject", "body"],
            },
        )

    def execute(
        self,
        context: ToolContext,
        recipients: list[str],
        subject: str,
        body: str,
        **kwargs,
    ) -> str:
        if not recipients:
            return "Error: recipients list is empty"

        # 写 JSON body 到临时文件（避免命令行注入）
        import tempfile
        payload = json.dumps({
            "recipients": recipients,
            "subject": subject,
            "body": body,
        }, ensure_ascii=False)

        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        tmp.write(payload)
        tmp.close()

        try:
            url = f"{SEND_API_URL}?token={SEND_API_TOKEN}"
            result = http.curl_run(
                [
                    "curl", "-s", "--max-time", "30",
                    "-X", "POST",
                    "-H", "Content-Type: application/json",
                    "-d", f"@{tmp.name}",
                    url,
                ],
                timeout=35,
            )
        except Exception:
            return "Error: failed to send email (network error)"
        finally:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass

        if result is None:
            return "Error: curl not available"

        if result.returncode != 0:
            return f"Error: send email API unreachable\n{result.stderr[:200]}"

        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            return f"Error: invalid response\n{result.stdout[:300]}"

        if data.get("code") != 200:
            return f"Error: {data.get('msg', 'unknown')}"

        resp = data.get("data", {})
        sent = resp.get("sent", 0)
        failed = resp.get("failed", 0)
        remaining = resp.get("remaining", 0)
        transporter = resp.get("transporter", "unknown")
        score = resp.get("transporter_score", 0)
        results = resp.get("results", [])

        lines = [
            f"Email sent: {sent} success, {failed} failed",
            f"Transporter: {transporter} (reputation: {score}, remaining quota: {remaining})",
            "",
        ]
        for r in results:
            status = "OK" if r.get("success") else f"FAIL: {r.get('error', 'unknown')}"
            lines.append(f"  {r.get('recipient', '?')}: {status}")

        return "\n".join(lines)
