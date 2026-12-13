from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from multicloud_assessment.schema import make_error, make_record

from .gcp_common import asset_data, backup_fields, iter_assets, new_asset_client

_BACKUP_TYPES = re.compile(
    r"(snapshot|backup|backupdr|backupvault|backupplan|backupinstance|backup_run)",
    re.IGNORECASE,
)
_SQL_INSTANCE_NAME = re.compile(
    r"//sqladmin\.googleapis\.com/projects/([^/]+)/instances/([^/]+)"
)


def _record(scope: str, asset: Any) -> dict[str, Any]:
    data = asset_data(asset)
    resource_name = getattr(getattr(asset, "resource", None), "name", None)
    asset_type = getattr(asset, "asset_type", None) or "gcp:backup-resource"
    type_lower = asset_type.lower()
    if "backupplanassociation" in type_lower:
        record_type = "protection"
    elif "backupplan" in type_lower:
        record_type = "backup_policy"
    elif "backupvault" in type_lower:
        record_type = "backup_vault"
    elif "snapshot" in type_lower or "backup" in type_lower:
        record_type = "recovery_point"
    else:
        record_type = "backup_resource"
    return make_record(
        provider="gcp",
        scope=scope,
        record_type=record_type,
        source="CloudAssetInventory:ListAssets",
        resource={
            "id": resource_name or getattr(asset, "name", None),
            "name": data.get("name") or data.get("displayName"),
            "type": asset_type,
            "region": getattr(getattr(asset, "resource", None), "location", None),
            "state": data.get("status") or data.get("state") or data.get("lifecycleState"),
            "tags": data.get("labels") or {},
        },
        backup=backup_fields(data),
    )


def _sql_session(scope: str) -> tuple[Any | None, dict[str, Any] | None]:
    try:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform.read-only"]
        )
        return AuthorizedSession(credentials), None
    except Exception as error:
        return None, make_error(
            provider="gcp", scope=scope, operation="CloudSQL:Credentials", error=error
        )


def _sql_backup_runs(
    scope: str,
    session: Any,
    project: str,
    instance: str,
    period_days: int,
) -> Iterator[dict[str, Any]]:

    url = (
        "https://sqladmin.googleapis.com/sql/v1beta4/projects/"
        f"{quote(project, safe='')}/instances/{quote(instance, safe='')}/backupRuns"
    )
    params: dict[str, Any] = {"maxResults": 1000}
    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)
    while True:
        try:
            response = session.get(url, params=params, timeout=60)
            response.raise_for_status()
            payload = response.json()
        except Exception as error:
            yield make_error(
                provider="gcp",
                scope=scope,
                operation=f"CloudSQL:BackupRuns:{project}/{instance}",
                error=error,
            )
            return
        for backup in payload.get("items", []):
            created = backup.get("endTime") or backup.get("startTime")
            if created:
                try:
                    created_at = datetime.fromisoformat(created.replace("Z", "+00:00"))
                except ValueError:
                    created_at = None
                if created_at and created_at.tzinfo is None:
                    created_at = created_at.replace(tzinfo=timezone.utc)
                if created_at and created_at < cutoff:
                    continue
            yield make_record(
                provider="gcp",
                scope=scope,
                record_type="recovery_point",
                source="CloudSQL:BackupRuns",
                resource={
                    "id": backup.get("id"),
                    "name": backup.get("description"),
                    "type": "gcp:cloudsql-backup-run",
                    "region": backup.get("location"),
                    "state": backup.get("status"),
                },
                backup={
                    "instance": instance,
                    "project": project,
                    "source_resource_id": (
                        f"//sqladmin.googleapis.com/projects/{project}/"
                        f"instances/{instance}"
                    ),
                    "status": backup.get("status"),
                    "backup_type": backup.get("type"),
                    "started_at": backup.get("startTime"),
                    "completed_at": backup.get("endTime"),
                    "window_start_time": backup.get("windowStartTime"),
                    "encryption": backup.get("diskEncryptionConfiguration"),
                    "error_details": backup.get("error"),
                },
            )
        next_page = payload.get("nextPageToken")
        if not next_page:
            return
        params["pageToken"] = next_page


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del region, profile
    normalized_scope = scope or ""
    client = new_asset_client()
    sql_session = None
    sql_session_initialized = False
    for asset, error in iter_assets(client, normalized_scope):
        if error:
            yield error
            continue
        if asset is None:
            continue
        asset_type = getattr(asset, "asset_type", "") or ""
        if _BACKUP_TYPES.search(asset_type):
            yield _record(normalized_scope, asset)
        if asset_type.lower() == "sqladmin.googleapis.com/instance":
            asset_name = getattr(asset, "name", "") or ""
            match = _SQL_INSTANCE_NAME.search(asset_name)
            data = asset_data(asset)
            if match:
                project, instance = match.groups()
            else:
                project = data.get("project") or ""
                instance = data.get("name") or ""
            if project and instance:
                settings = data.get("settings") or {}
                backup_configuration = settings.get("backupConfiguration") or {}
                resource_name = getattr(
                    getattr(asset, "resource", None), "name", None
                )
                yield make_record(
                    provider="gcp",
                    scope=normalized_scope,
                    record_type="protection",
                    source="CloudAssetInventory:CloudSQLInstance",
                    resource={
                        "id": resource_name or getattr(asset, "name", None),
                        "name": instance,
                        "type": asset_type,
                        "region": getattr(
                            getattr(asset, "resource", None), "location", None
                        ),
                        "state": data.get("state"),
                        "tags": data.get("labels") or {},
                    },
                    backup={
                        "source_resource_id": (
                            f"//sqladmin.googleapis.com/projects/{project}/"
                            f"instances/{instance}"
                        ),
                        "protected": backup_configuration.get("enabled"),
                        "point_in_time_recovery_enabled": backup_configuration.get(
                            "pointInTimeRecoveryEnabled"
                        ),
                        "transaction_log_retention_days": backup_configuration.get(
                            "transactionLogRetentionDays"
                        ),
                        "backup_retention_settings": backup_configuration.get(
                            "backupRetentionSettings"
                        ),
                    },
                )
                if not sql_session_initialized:
                    sql_session, session_error = _sql_session(normalized_scope)
                    sql_session_initialized = True
                    if session_error:
                        yield session_error
                if sql_session is None:
                    continue
                yield from _sql_backup_runs(
                    normalized_scope,
                    sql_session,
                    project,
                    instance,
                    period_days,
                )
