"""Minimal Otti HTTP client for deployment change records."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ACTOR = "homelab-apply"
CHANGES_PATH = "/v1/changes"
HTTP_TIMEOUT_SECONDS = 30
JSON_CONTENT_TYPE = "application/json"


class OttiError(RuntimeError):
    """Otti HTTP API failure."""


class OttiConflictError(OttiError):
    """Otti rejected a change with 409 change_conflict."""


def _describe_response_body(body_bytes, status=None):
    """Return a concise non-secret description of an HTTP response body."""
    text = body_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return "empty response body"
    try:
        document = json.loads(text)
    except ValueError:
        if status is not None:
            return f"HTTP {status} non-JSON response"
        return "non-JSON response"
    if isinstance(document, dict):
        parts = []
        for key in ("error", "code", "message", "detail"):
            value = document.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
        conflicts = document.get("conflicts")
        if conflicts is not None:
            try:
                parts.append(
                    "conflicts=" + json.dumps(
                        conflicts, separators=(",", ":"), ensure_ascii=False
                    )
                )
            except (TypeError, ValueError):
                parts.append("conflicts=" + str(conflicts))
        if parts:
            return ": ".join(parts)[:1000]
    return json.dumps(document, separators=(",", ":"), ensure_ascii=False)[:1000]


class OttiClient:
    """Call the Otti change open and close endpoints with a bearer token."""

    def __init__(
        self, server_url, token, timeout=HTTP_TIMEOUT_SECONDS, opener=None,
    ):
        if not server_url:
            raise OttiError("Otti server URL is required")
        if not token:
            raise OttiError("Otti write token is required")
        self.server_url = str(server_url).rstrip("/")
        self._token = str(token)
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def __repr__(self):
        """Avoid exposing the bearer token through object repr."""
        return (
            f"OttiClient(server_url={self.server_url!r}, "
            "token=<redacted>)"
        )

    def _request(self, method, path, payload):
        """Send one JSON request and return the decoded JSON response."""
        url = self.server_url + path
        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Content-Type": JSON_CONTENT_TYPE,
                "Accept": JSON_CONTENT_TYPE,
            },
        )
        try:
            with self._opener(request, timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            try:
                body = error.read()
            except OSError:
                body = b""
            detail = _describe_response_body(body, error.code)
            if self._token:
                detail = detail.replace(self._token, "[REDACTED]")
            if error.code == 409:
                raise OttiConflictError(
                    f"Otti change conflict (409 change_conflict) on "
                    f"{method} {path}: {detail}"
                ) from None
            raise OttiError(
                f"Otti request {method} {path} failed with HTTP "
                f"{error.code}: {detail}"
            ) from None
        except urllib.error.URLError as error:
            raise OttiError(
                f"cannot reach Otti at {self.server_url}: "
                f"{error.reason}"
            ) from None
        except OSError as error:
            raise OttiError(
                f"cannot reach Otti at {self.server_url}: {error}"
            ) from None
        if not body:
            return {}
        try:
            document = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as error:
            raise OttiError(
                f"Otti response for {method} {path} is not valid JSON: "
                f"{error}"
            ) from None
        return document

    def open_change(self, intent, actor=DEFAULT_ACTOR, touches=()):
        """Open one Otti change and return its id."""
        response = self._request(
            "POST",
            CHANGES_PATH,
            {
                "intent": intent,
                "actor": actor,
                "touches": list(touches),
            },
        )
        if not isinstance(response, dict):
            raise OttiError("Otti open change response must be a JSON object")
        change_id = response.get("id")
        if change_id is None and isinstance(response.get("change"), dict):
            change_id = response["change"].get("id")
        if change_id is None or not str(change_id).strip():
            raise OttiError(
                "Otti open change response did not include a change id"
            )
        return str(change_id)

    def close_change(self, change_id):
        """Close one open Otti change."""
        quoted_id = urllib.parse.quote(str(change_id), safe="")
        return self._request(
            "POST", f"{CHANGES_PATH}/{quoted_id}/close", {}
        )
