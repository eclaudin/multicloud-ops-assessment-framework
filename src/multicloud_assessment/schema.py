from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any


SCHEMA_VERSION = "1.0"


def _json_compatible(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_compatible(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_compatible(item) for item in value]
    return value


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def make_record(
    *,
    provider: str,
    scope: str | None,
    record_type: str,
    source: str,
    resource: dict[str, Any] | None = None,
    backup: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
    observed_at: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "record_type": record_type,
        "provider": provider,
        "scope": scope,
        "observed_at": observed_at or utc_now(),
        "source": {"service": source, "read_only": True},
        "resource": resource or {},
    }
    if backup is not None:
        result["backup"] = backup
    if evidence is not None:
        result["evidence"] = evidence
    return _json_compatible(result)


def make_error(
    *,
    provider: str,
    scope: str | None,
    operation: str,
    error: Exception,
    observed_at: str | None = None,
) -> dict[str, Any]:
    status_code = getattr(error, "status_code", None)
    error_code = getattr(error, "code", None)
    return make_record(
        provider=provider,
        scope=scope,
        record_type="collection_error",
        source=operation,
        resource={"id": scope},
        evidence={
            "error_type": type(error).__name__,
            "status_code": status_code,
            "error_code": error_code,
            "message": str(error)[:500],
        },
        observed_at=observed_at,
    )
