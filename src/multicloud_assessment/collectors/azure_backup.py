from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from typing import Any

from multicloud_assessment.schema import make_error, make_record

from .azure_common import (
    BACKUP_QUERY,
    backup_properties,
    new_client,
    new_credential,
    query_rows,
    resource_tags,
)


def _record(scope: str, item: dict[str, Any]) -> dict[str, Any]:
    resource_type = str(item.get("type") or "azure:backup-resource")
    resource_type_lower = resource_type.lower()
    properties = item.get("properties") or {}
    if not isinstance(properties, dict):
        properties = {}

    if "backuppolicy" in resource_type_lower or "backuppolicies" in resource_type_lower:
        record_type = "backup_policy"
    elif "backupvault" in resource_type_lower or resource_type_lower.endswith("/vaults"):
        record_type = "backup_vault"
    elif "backupinstance" in resource_type_lower:
        record_type = "protection"
    elif "protecteditem" in resource_type_lower:
        record_type = "protection"
    elif "snapshot" in resource_type_lower or "recoverypoint" in resource_type_lower:
        record_type = "recovery_point"
    else:
        record_type = "backup_resource"

    state = (
        properties.get("protectionState")
        or properties.get("protectionStatus")
        or properties.get("provisioningState")
        or properties.get("status")
    )
    return make_record(
        provider="azure",
        scope=scope,
        record_type=record_type,
        source="ResourceGraph:BackupResources",
        resource={
            "id": item.get("id"),
            "name": item.get("name"),
            "type": resource_type,
            "region": item.get("location"),
            "resource_group": item.get("resourceGroup"),
            "state": state,
            "tags": resource_tags(item.get("tags")),
        },
        backup=backup_properties(properties),
        evidence={
            "sku": item.get("sku"),
            "kind": item.get("kind"),
        },
    )


def _arm_pages(
    *,
    credential: Any,
    scope: str,
    url: str,
    operation: str,
) -> Iterator[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    while url:
        try:
            token = credential.get_token("https://management.azure.com/.default")
            request = Request(
                url,
                headers={
                    "Authorization": f"Bearer {token.token}",
                    "Accept": "application/json",
                },
            )
            with urlopen(request, timeout=60) as response:
                payload = json.loads(response.read())
        except (HTTPError, URLError, TimeoutError, ValueError) as error:
            yield None, make_error(
                provider="azure",
                scope=scope,
                operation=operation,
                error=error,
            )
            return
        except Exception as error:
            yield None, make_error(
                provider="azure",
                scope=scope,
                operation=operation,
                error=error,
            )
            return
        for item in payload.get("value", []):
            yield item, None
        url = payload.get("nextLink") or ""


def _vault_api_url(vault: dict[str, Any]) -> tuple[str, str] | None:
    resource_id = vault.get("id", "")
    resource_type = str(vault.get("type") or "").lower()
    if "microsoft.recoveryservices/vaults" in resource_type:
        provider = "Microsoft.RecoveryServices"
        api_version = "2023-02-01"
    elif "microsoft.dataprotection/backupvaults" in resource_type:
        provider = "Microsoft.DataProtection"
        api_version = "2023-05-01"
    else:
        return None

    segments = resource_id.strip("/").split("/")
    try:
        subscription = segments[segments.index("subscriptions") + 1]
        resource_group = segments[segments.index("resourceGroups") + 1]
        vault_name = segments[-1]
    except (ValueError, IndexError):
        return None
    base = (
        "https://management.azure.com/subscriptions/"
        f"{quote(subscription, safe='')}/resourceGroups/"
        f"{quote(resource_group, safe='')}/providers/{provider}/"
        f"{'vaults' if provider == 'Microsoft.RecoveryServices' else 'backupVaults'}/"
        f"{quote(vault_name, safe='')}"
    )
    return base, api_version


def _collect_vault_details(
    *,
    credential: Any,
    scope: str,
    vault: dict[str, Any],
    period_days: int,
) -> Iterator[dict[str, Any]]:
    api = _vault_api_url(vault)
    if not api:
        return
    base, api_version = api
    provider = str(vault.get("type") or "")
    if "recoveryservices" in provider.lower():
        endpoints = {
            "backupJobs": "backup_job",
            "backupPolicies": "backup_policy",
            "backupProtectedItems": "protection",
        }
    else:
        endpoints = {
            "backupJobs": "backup_job",
            "backupPolicies": "backup_policy",
            "backupInstances": "protection",
        }

    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)
    for endpoint, record_type in endpoints.items():
        url = f"{base}/{endpoint}?api-version={api_version}"
        for item, error in _arm_pages(
            credential=credential,
            scope=scope,
            url=url,
            operation=f"ARM:{provider}/{endpoint}",
        ):
            if error:
                yield error
                continue
            properties = item.get("properties") or {}
            if record_type == "backup_job":
                date_value = properties.get("startTime") or properties.get("endTime")
                if date_value:
                    try:
                        job_date = datetime.fromisoformat(
                            date_value.replace("Z", "+00:00")
                        )
                    except (AttributeError, ValueError):
                        job_date = None
                    if job_date and job_date.tzinfo is None:
                        job_date = job_date.replace(tzinfo=timezone.utc)
                    if job_date and job_date < cutoff:
                        continue
            yield make_record(
                provider="azure",
                scope=scope,
                record_type=record_type,
                source=f"ARM:{provider}/{endpoint}",
                resource={
                    "id": item.get("id"),
                    "name": item.get("name"),
                    "type": item.get("type") or f"{provider}/{endpoint}",
                    "region": item.get("location") or vault.get("location"),
                    "resource_group": item.get("resourceGroup"),
                    "state": properties.get("status")
                    or properties.get("protectionState")
                    or properties.get("provisioningState"),
                    "tags": resource_tags(item.get("tags")),
                },
                backup=backup_properties(properties),
            )


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del region, profile
    credential = new_credential()
    client = new_client(credential)
    vaults: list[dict[str, Any]] = []
    for row, error in query_rows(
        client,
        scope or "",
        BACKUP_QUERY,
        "ResourceGraph:BackupResources",
    ):
        if error:
            yield error
        elif row is not None:
            resource_type = str(row.get("type") or "").lower()
            if resource_type.endswith("/snapshots"):
                yield _record(scope or "", row)
            elif resource_type.endswith("/vaults") or resource_type.endswith(
                "/backupvaults"
            ):
                vaults.append(row)
    for vault in vaults:
        yield from _collect_vault_details(
            credential=credential,
            scope=scope or "",
            vault=vault,
            period_days=period_days,
        )
