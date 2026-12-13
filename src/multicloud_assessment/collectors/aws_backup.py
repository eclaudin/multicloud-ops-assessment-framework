from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any

from multicloud_assessment.schema import make_error, make_record

from .aws_common import account_id, new_session, regions, tags_from_aws


def _backup_record(
    scope: str,
    region: str,
    record_type: str,
    source: str,
    resource_id: str | None,
    name: str | None,
    resource_type: str,
    backup: dict[str, Any],
    state: Any = None,
    tags: Any = None,
) -> dict[str, Any]:
    resource: dict[str, Any] = {
        "id": resource_id,
        "name": name,
        "type": resource_type,
        "region": region,
        "tags": tags_from_aws(tags),
    }
    if state is not None:
        resource["state"] = state
    return make_record(
        provider="aws",
        scope=scope,
        record_type=record_type,
        source=source,
        resource=resource,
        backup=backup,
    )


def _pages(
    client: Any,
    operation: str,
    source: str,
    account: str,
    **kwargs: Any,
) -> Iterator[tuple[dict[str, Any] | None, dict[str, Any] | None]]:
    try:
        for page in client.get_paginator(operation).paginate(**kwargs):
            yield page, None
    except Exception as error:
        yield None, make_error(
            provider="aws",
            scope=account,
            operation=source,
            error=error,
        )


def _backup_tags(
    client: Any,
    account: str,
    resource_arn: str | None,
    operation: str,
) -> tuple[dict[str, str], dict[str, Any] | None]:
    if not resource_arn:
        return {}, None
    try:
        return client.list_tags(ResourceArn=resource_arn).get("Tags", {}), None
    except Exception as error:
        return {}, make_error(
            provider="aws",
            scope=account,
            operation=operation,
            error=error,
        )


def _collect_region(
    session: Any,
    account: str,
    region: str,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    client = session.client("backup", region_name=region)
    vault_names: list[str] = []
    for page, error in _pages(
        client,
        "list_backup_vaults",
        "backup:ListBackupVaults",
        account,
    ):
        if error:
            yield error
            continue
        for vault in page.get("BackupVaultList", []):
            vault_name = vault["BackupVaultName"]
            vault_names.append(vault_name)
            vault_tags, tag_error = _backup_tags(
                client,
                account,
                vault.get("BackupVaultArn"),
                f"backup:ListTags:{vault_name}",
            )
            if tag_error:
                yield tag_error
            vault_record = _backup_record(
                account,
                region,
                "backup_vault",
                "backup:ListBackupVaults",
                vault.get("BackupVaultArn"),
                vault_name,
                "aws:backup-vault",
                {
                    "encryption_key_arn": vault.get("EncryptionKeyArn"),
                    "recovery_point_count": vault.get("NumberOfRecoveryPoints"),
                    "creation_date": vault.get("CreationDate"),
                },
                tags=vault_tags,
            )
            yield vault_record
            try:
                details = client.describe_backup_vault(
                    BackupVaultName=vault_name
                )
                lock = {}
                try:
                    lock = client.get_backup_vault_lock_configuration(
                        BackupVaultName=vault_name
                    )
                except Exception as error:
                    code = (
                        getattr(error, "response", {})
                        .get("Error", {})
                        .get("Code")
                    )
                    if code != "InvalidRequestException":
                        yield make_error(
                            provider="aws",
                            scope=account,
                            operation=f"backup:GetBackupVaultLockConfiguration:{vault_name}",
                            error=error,
                        )
                config = details.get("BackupVaultName")
                if config:
                    yield _backup_record(
                        account,
                        region,
                        "backup_vault_configuration",
                        "backup:DescribeBackupVault",
                        details.get("BackupVaultArn"),
                        config,
                        "aws:backup-vault",
                        {
                            "encryption_key_arn": details.get("EncryptionKeyArn"),
                            "locked": bool(lock),
                            "min_retention_days": lock.get("MinRetentionDays"),
                            "max_retention_days": lock.get("MaxRetentionDays"),
                            "changeable_for_days": lock.get("ChangeableForDays"),
                        },
                    )
            except Exception as error:
                yield make_error(
                    provider="aws",
                    scope=account,
                    operation=f"backup:DescribeBackupVault:{vault_name}",
                    error=error,
                )

    for page, error in _pages(
        client,
        "list_backup_plans",
        "backup:ListBackupPlans",
        account,
    ):
        if error:
            yield error
            continue
        for plan in page.get("BackupPlansList", []):
            plan_id = plan.get("BackupPlanId")
            plan_tags, tag_error = _backup_tags(
                client,
                account,
                plan.get("BackupPlanArn"),
                f"backup:ListTags:{plan_id}",
            )
            if tag_error:
                yield tag_error
            try:
                response = client.get_backup_plan(BackupPlanId=plan_id)
                plan_detail = response.get("BackupPlan", {})
                rules = plan_detail.get("Rules", [])
                yield _backup_record(
                    account,
                    region,
                    "backup_policy",
                    "backup:GetBackupPlan",
                    plan.get("BackupPlanArn"),
                    plan.get("BackupPlanName"),
                    "aws:backup-plan",
                    {
                        "plan_id": plan_id,
                        "version_id": response.get("VersionId"),
                        "rules": [
                            {
                                "rule_id": rule.get("RuleId"),
                                "rule_name": rule.get("RuleName"),
                                "target_vault": rule.get("TargetBackupVaultName"),
                                "schedule": rule.get("ScheduleExpression"),
                                "start_window_minutes": rule.get("StartWindowMinutes"),
                                "completion_window_minutes": rule.get(
                                    "CompletionWindowMinutes"
                                ),
                                "lifecycle": rule.get("Lifecycle"),
                                "copy_actions": rule.get("CopyActions"),
                            }
                            for rule in rules
                        ],
                    },
                    tags=plan_tags,
                )
            except Exception as error:
                yield make_error(
                    provider="aws",
                    scope=account,
                    operation=f"backup:GetBackupPlan:{plan_id}",
                    error=error,
                )
            for selection_page, selection_error in _pages(
                client,
                "list_backup_selections",
                f"backup:ListBackupSelections:{plan_id}",
                account,
                BackupPlanId=plan_id,
            ):
                if selection_error:
                    yield selection_error
                    continue
                for selection in selection_page.get("BackupSelectionsList", []):
                    yield _backup_record(
                        account,
                        region,
                        "backup_selection",
                        "backup:ListBackupSelections",
                        selection.get("SelectionId"),
                        selection.get("SelectionName"),
                        "aws:backup-selection",
                        {
                            "plan_id": plan_id,
                            "iam_role_arn": selection.get("IamRoleArn"),
                            "resources": selection.get("Resources", []),
                            "not_resources": selection.get("NotResources", []),
                            "conditions": selection.get("Conditions"),
                        },
                    )

    for page, error in _pages(
        client,
        "list_protected_resources",
        "backup:ListProtectedResources",
        account,
    ):
        if error:
            yield error
            continue
        for item in page.get("Results", []):
            yield _backup_record(
                account,
                region,
                "protection",
                "backup:ListProtectedResources",
                item.get("ResourceArn"),
                item.get("ResourceName"),
                item.get("ResourceType") or "aws:resource",
                {
                    "protected": True,
                    "last_backup_time": item.get("LastBackupTime"),
                    "last_backup_vault_arn": item.get("LastBackupVaultArn"),
                },
            )

    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)
    for vault_name in vault_names:
        for page, error in _pages(
            client,
            "list_recovery_points_by_backup_vault",
            f"backup:ListRecoveryPointsByBackupVault:{vault_name}",
            account,
            BackupVaultName=vault_name,
        ):
            if error:
                yield error
                continue
            for point in page.get("RecoveryPoints", []):
                yield _backup_record(
                    account,
                    region,
                    "recovery_point",
                    "backup:ListRecoveryPointsByBackupVault",
                    point.get("RecoveryPointArn"),
                    point.get("ResourceName"),
                    point.get("ResourceType") or "aws:resource",
                    {
                        "vault_name": vault_name,
                        "resource_arn": point.get("ResourceArn"),
                        "status": point.get("Status"),
                        "creation_date": point.get("CreationDate"),
                        "completion_date": point.get("CompletionDate"),
                        "backup_size_bytes": point.get("BackupSizeInBytes"),
                        "is_encrypted": point.get("IsEncrypted"),
                        "encryption_key_arn": point.get("EncryptionKeyArn"),
                        "lifecycle": point.get("Lifecycle"),
                        "storage_class": point.get("StorageClass"),
                    },
                    state=point.get("Status"),
                )

    for page, error in _pages(
        client,
        "list_backup_jobs",
        "backup:ListBackupJobs",
        account,
        ByCreatedAfter=cutoff,
    ):
        if error:
            yield error
            continue
        for job in page.get("BackupJobs", []):
            yield _backup_record(
                account,
                region,
                "backup_job",
                "backup:ListBackupJobs",
                job.get("BackupJobId"),
                job.get("ResourceName"),
                job.get("ResourceType") or "aws:resource",
                {
                    "resource_arn": job.get("ResourceArn"),
                    "backup_vault_arn": job.get("BackupVaultArn"),
                    "backup_plan_id": job.get("BackupPlanId"),
                    "created_at": job.get("CreationDate"),
                    "completed_at": job.get("CompletionDate"),
                    "status": job.get("State"),
                    "status_message": job.get("StatusMessage"),
                    "backup_size_bytes": job.get("BackupSizeInBytes"),
                    "percent_done": job.get("PercentDone"),
                    "expected_completion_time": job.get("ExpectedCompletionDate"),
                    "is_parent": job.get("IsParent"),
                },
                state=job.get("State"),
            )

    yield from _native_recovery_points(session, account, region, period_days)


def _native_recovery_points(
    session: Any,
    account: str,
    region: str,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    ec2 = session.client("ec2", region_name=region)
    snapshots_by_volume: dict[str, list[Any]] = {}
    for page, error in _pages(
        ec2,
        "describe_snapshots",
        "ec2:DescribeSnapshots",
        account,
        OwnerIds=["self"],
    ):
        if error:
            yield error
            continue
        for snapshot in page.get("Snapshots", []):
            snapshot_id = snapshot.get("SnapshotId")
            volume_id = snapshot.get("VolumeId")
            if volume_id:
                snapshots_by_volume.setdefault(volume_id, []).append(
                    snapshot.get("StartTime")
                )
            yield _backup_record(
                account,
                region,
                "recovery_point",
                "ec2:DescribeSnapshots",
                f"arn:{ec2.meta.partition}:ec2:{region}:{account}:snapshot/{snapshot_id}",
                snapshot.get("Description") or snapshot_id,
                "aws:ebs-snapshot",
                {
                    "source_resource_id": (
                        f"arn:{ec2.meta.partition}:ec2:{region}:{account}:volume/"
                        f"{snapshot.get('VolumeId')}"
                    ),
                    "status": snapshot.get("State"),
                    "created_at": snapshot.get("StartTime"),
                    "size_gib": snapshot.get("VolumeSize"),
                    "encrypted": snapshot.get("Encrypted"),
                    "kms_key_id": snapshot.get("KmsKeyId"),
                    "snapshot_type": snapshot.get("StorageTier"),
                },
                state=snapshot.get("State"),
                tags=snapshot.get("Tags"),
            )

    for page, error in _pages(
        ec2,
        "describe_volumes",
        "ec2:DescribeVolumes",
        account,
    ):
        if error:
            yield error
            continue
        for volume in page.get("Volumes", []):
            volume_id = volume.get("VolumeId")
            volume_arn = (
                f"arn:{ec2.meta.partition}:ec2:{region}:{account}:volume/{volume_id}"
            )
            points = snapshots_by_volume.get(volume_id, [])
            yield _backup_record(
                account,
                region,
                "protection",
                "ec2:DescribeVolumes+DescribeSnapshots",
                volume_arn,
                volume_id,
                "aws:ebs-volume",
                {
                    "protected": bool(points),
                    "snapshot_count": len(points),
                    "latest_snapshot_at": max(
                        (point for point in points if point is not None),
                        default=None,
                    ),
                    "coverage_method": "owned_snapshot_exists",
                    "retention_policy": "not_inferred",
                },
                state=volume.get("State"),
                tags=volume.get("Tags"),
            )

    rds = session.client("rds", region_name=region)
    for page, error in _pages(
        rds,
        "describe_db_snapshots",
        "rds:DescribeDBSnapshots",
        account,
    ):
        if error:
            yield error
            continue
        for snapshot in page.get("DBSnapshots", []):
            yield _backup_record(
                account,
                region,
                "recovery_point",
                "rds:DescribeDBSnapshots",
                snapshot.get("DBSnapshotArn"),
                snapshot.get("DBSnapshotIdentifier"),
                "aws:rds-snapshot",
                {
                    "source_resource_id": (
                        f"arn:{rds.meta.partition}:rds:{region}:{account}:db:"
                        f"{snapshot.get('DBInstanceIdentifier')}"
                    ),
                    "status": snapshot.get("Status"),
                    "created_at": snapshot.get("SnapshotCreateTime"),
                    "snapshot_type": snapshot.get("SnapshotType"),
                    "engine": snapshot.get("Engine"),
                    "engine_version": snapshot.get("EngineVersion"),
                    "size_gib": snapshot.get("AllocatedStorage"),
                    "encrypted": snapshot.get("Encrypted"),
                    "kms_key_id": snapshot.get("KmsKeyId"),
                },
                state=snapshot.get("Status"),
            )

    for page, error in _pages(
        rds,
        "describe_db_instances",
        "rds:DescribeDBInstances",
        account,
    ):
        if error:
            yield error
            continue
        for instance in page.get("DBInstances", []):
            retention_days = instance.get("BackupRetentionPeriod", 0)
            yield _backup_record(
                account,
                region,
                "protection",
                "rds:DescribeDBInstances",
                instance.get("DBInstanceArn"),
                instance.get("DBInstanceIdentifier"),
                "aws:rds-db-instance",
                {
                    "protected": retention_days > 0,
                    "backup_retention_days": retention_days,
                    "latest_restorable_time": instance.get("LatestRestorableTime"),
                    "preferred_backup_window": instance.get("PreferredBackupWindow"),
                    "coverage_method": "automated_backup_retention",
                },
                state=instance.get("DBInstanceStatus"),
            )

    dynamodb = session.client("dynamodb", region_name=region)
    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)
    try:
        table_pages = dynamodb.get_paginator("list_tables").paginate()
        for table_page in table_pages:
            for table_name in table_page.get("TableNames", []):
                try:
                    table = dynamodb.describe_table(TableName=table_name)["Table"]
                    table_arn = table.get("TableArn")
                    continuous = dynamodb.describe_continuous_backups(
                        TableName=table_name
                    ).get("ContinuousBackupsDescription", {})
                    point_in_time = continuous.get("PointInTimeRecoveryDescription", {})
                    yield _backup_record(
                        account,
                        region,
                        "protection",
                        "dynamodb:DescribeContinuousBackups",
                        table_arn,
                        table_name,
                        "aws:dynamodb-table",
                        {
                            "protected": point_in_time.get("PointInTimeRecoveryStatus")
                            == "ENABLED",
                            "point_in_time_recovery_status": point_in_time.get(
                                "PointInTimeRecoveryStatus"
                            ),
                            "recovery_period_days": point_in_time.get(
                                "RecoveryPeriodInDays"
                            ),
                            "earliest_restorable_time": point_in_time.get(
                                "EarliestRestorableDateTime"
                            ),
                            "latest_restorable_time": point_in_time.get(
                                "LatestRestorableDateTime"
                            ),
                        },
                    )
                except Exception as error:
                    yield make_error(
                        provider="aws",
                        scope=account,
                        operation=f"dynamodb:DescribeContinuousBackups:{table_name}",
                        error=error,
                    )
                    continue
                for page, error in _pages(
                    dynamodb,
                    "list_backups",
                    f"dynamodb:ListBackups:{table_name}",
                    account,
                    TableName=table_name,
                    TimeRangeLowerBound=cutoff,
                ):
                    if error:
                        yield error
                        continue
                    for backup in page.get("BackupSummaries", []):
                        yield _backup_record(
                            account,
                            region,
                            "recovery_point",
                            "dynamodb:ListBackups",
                            backup.get("BackupArn"),
                            backup.get("BackupName"),
                            "aws:dynamodb-backup",
                            {
                                "source_resource_id": table_arn,
                                "status": backup.get("BackupStatus"),
                                "created_at": backup.get("BackupCreationDateTime"),
                                "backup_type": backup.get("BackupType"),
                                "size_bytes": backup.get("BackupSizeBytes"),
                            },
                            state=backup.get("BackupStatus"),
                        )
    except Exception as error:
        yield make_error(
            provider="aws",
            scope=account,
            operation="dynamodb:ListTables",
            error=error,
        )


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    session = new_session(profile)
    account = account_id(session)
    if scope and scope != account:
        raise ValueError(f"Authenticated AWS account {account} does not match --scope {scope}.")
    for current_region, region_error in regions(session, region, account):
        if region_error:
            yield region_error
            continue
        yield from _collect_region(session, account, current_region, period_days)
