from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error, make_record


INVENTORY_QUERY = """
Resources
| project id, name, type, location, resourceGroup, subscriptionId, tags,
          properties, sku, kind, managedBy
"""

BACKUP_QUERY = """
Resources
| where type contains 'backup'
    or type contains 'recoveryservices'
    or type =~ 'microsoft.compute/snapshots'
| project id, name, type, location, resourceGroup, subscriptionId, tags,
          properties, sku, kind
"""


def new_credential() -> Any:
    try:
        from azure.identity import DefaultAzureCredential
    except ImportError as error:
        raise RuntimeError(
            "Install Azure dependencies with `pip install '.[azure]'`."
        ) from error
    return DefaultAzureCredential()


def new_client(credential: Any = None) -> Any:
    try:
        from azure.mgmt.resourcegraph import ResourceGraphClient
    except ImportError as error:
        raise RuntimeError(
            "Install Azure dependencies with `pip install '.[azure]'`."
        ) from error
    return ResourceGraphClient(credential or new_credential())


def subscription_id(scope: str) -> str:
    prefix = "/subscriptions/"
    if scope.lower().startswith(prefix):
        return scope[len(prefix):].split("/", 1)[0]
    return scope


def query_rows(
    client: Any,
    scope: str,
    query: str,
    operation: str,
) -> Iterator[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    try:
        from azure.mgmt.resourcegraph.models import QueryRequest, QueryRequestOptions
    except ImportError as error:
        raise RuntimeError(
            "Install Azure dependencies with `pip install '.[azure]'`."
        ) from error

    token = None
    while True:
        options = QueryRequestOptions(
            top=1000,
            result_format="objectArray",
            skip_token=token,
        )
        request = QueryRequest(
            subscriptions=[subscription_id(scope)],
            query=query,
            options=options,
        )
        try:
            response = client.resources(request)
        except Exception as error:
            yield None, make_error(
                provider="azure",
                scope=scope,
                operation=operation,
                error=error,
            )
            return
        for row in response.data or []:
            yield row, None
        token = getattr(response, "skip_token", None)
        if not token:
            return


def resource_tags(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {str(key): str(item) for key, item in value.items()}


def backup_properties(properties: Any) -> dict[str, Any]:
    if not isinstance(properties, dict):
        return {}
    aliases = {
        "backupPolicyId": "policy_id",
        "policyId": "policy_id",
        "policyInfo": "policy",
        "protectionState": "protection_state",
        "protectionStatus": "protection_status",
        "lastBackupTime": "last_backup_time",
        "lastBackupStatus": "last_backup_status",
        "lastBackupErrorDetail": "last_backup_error",
        "operation": "operation",
        "duration": "duration",
        "jobId": "job_id",
        "errorDetails": "error_details",
        "extendedInfo": "extended_info",
        "recoveryPointType": "recovery_point_type",
        "startTime": "started_at",
        "endTime": "completed_at",
        "entityFriendlyName": "entity_name",
        "retentionDuration": "retention_duration",
        "retentionPolicy": "retention_policy",
        "schedulePolicy": "schedule_policy",
        "softDeleteRetentionPeriod": "soft_delete_retention",
        "softDeleteRetentionDurationInDays": "soft_delete_retention_days",
        "dataSourceInfo": "data_source",
        "dataSourceId": "source_resource_id",
        "dataSourceSetInfo": "data_source_set",
        "backupInstanceId": "backup_instance_id",
        "vaultId": "vault_id",
        "vaultName": "vault_name",
        "status": "status",
        "timeCreated": "created_at",
        "timeGenerated": "created_at",
        "creationTime": "created_at",
        "expiryTime": "expiration_time",
        "recoveryPointCount": "recovery_point_count",
        "backupManagementType": "backup_management_type",
        "workloadType": "workload_type",
        "sourceResourceId": "source_resource_id",
    }
    result = {
        normalized: properties[source]
        for source, normalized in aliases.items()
        if source in properties
    }
    data_source = result.get("data_source")
    if isinstance(data_source, dict):
        source_id = (
            data_source.get("resourceID")
            or data_source.get("resourceId")
            or data_source.get("resourceUri")
        )
        if source_id:
            result.setdefault("source_resource_id", source_id)
    return result


def inventory_record(scope: str, item: dict[str, Any]) -> dict[str, Any]:
    properties = item.get("properties") or {}
    if not isinstance(properties, dict):
        properties = {}
    evidence: dict[str, Any] = {}
    if item.get("sku"):
        evidence["sku"] = item["sku"]
    if item.get("kind"):
        evidence["kind"] = item["kind"]
    if item.get("managedBy"):
        evidence["managed_by"] = item["managedBy"]
    if properties.get("provisioningState") is not None:
        evidence["provisioning_state"] = properties["provisioningState"]
    hardware_profile = properties.get("hardwareProfile")
    if isinstance(hardware_profile, dict) and hardware_profile.get("vmSize"):
        evidence["vm_size"] = hardware_profile["vmSize"]
    storage_profile = properties.get("storageProfile")
    if not isinstance(storage_profile, dict):
        storage_profile = {}
    os_profile = storage_profile.get("osDisk") or {}
    if not isinstance(os_profile, dict):
        os_profile = {}
    if os_profile.get("osType"):
        evidence["os_type"] = os_profile["osType"]
    image = storage_profile.get("imageReference")
    if isinstance(image, dict):
        evidence["image_reference"] = {
            key: image.get(key)
            for key in ("publisher", "offer", "sku", "version")
            if image.get(key) is not None
        }
    return make_record(
        provider="azure",
        scope=scope,
        record_type="asset",
        source="ResourceGraph:Resources",
        resource={
            "id": item.get("id"),
            "name": item.get("name"),
            "type": item.get("type"),
            "region": item.get("location"),
            "resource_group": item.get("resourceGroup"),
            "state": properties.get("provisioningState"),
            "tags": resource_tags(item.get("tags")),
        },
        evidence=evidence,
    )
