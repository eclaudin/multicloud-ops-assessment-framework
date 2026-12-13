from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error, make_record

from .aws_common import account_id, new_session, regions, tags_from_aws


def _asset(
    provider: str,
    scope: str,
    source: str,
    region: str | None,
    item: dict[str, Any],
    *,
    resource_id: str | None,
    name: str | None,
    resource_type: str,
    state: Any = None,
    tags: Any = None,
    details: dict[str, Any] | None = None,
    partition: str = "aws",
) -> dict[str, Any]:
    if resource_id and not str(resource_id).startswith("arn:"):
        arn_resource_types = {
            "ec2:instance": "instance",
            "ec2:volume": "volume",
            "ec2:snapshot": "snapshot",
            "ec2:vpc": "vpc",
            "ec2:subnet": "subnet",
            "ec2:security-group": "security-group",
            "ec2:elastic-ip": "elastic-ip",
            "ec2:route-table": "route-table",
            "ec2:network-interface": "network-interface",
            "ec2:internet-gateway": "internet-gateway",
        }
        arn_type = arn_resource_types.get(resource_type)
        if arn_type and region:
            resource_id = (
                f"arn:{partition}:ec2:{region}:{scope}:{arn_type}/{resource_id}"
            )
    resource: dict[str, Any] = {
        "id": resource_id,
        "name": name,
        "type": resource_type,
        "region": region,
        "tags": tags_from_aws(tags),
    }
    if state is not None:
        resource["state"] = state
    if item.get("CreateTime") or item.get("LaunchTime") or item.get("CreationDate"):
        resource["created_at"] = (
            item.get("CreateTime") or item.get("LaunchTime") or item.get("CreationDate")
        )
    return make_record(
        provider=provider,
        scope=scope,
        record_type="asset",
        source=source,
        resource=resource,
        evidence=details or {},
    )


def _ec2_resources(client: Any, account: str, region: str) -> Iterator[dict[str, Any]]:
    try:
        for page in client.get_paginator("describe_instances").paginate():
            for reservation in page.get("Reservations", []):
                for instance in reservation.get("Instances", []):
                    tags = tags_from_aws(instance.get("Tags"))
                    yield _asset(
                        "aws",
                        account,
                        "ec2:DescribeInstances",
                        region,
                        instance,
                        resource_id=instance.get("InstanceId"),
                        name=tags.get("Name"),
                        resource_type="ec2:instance",
                        state=instance.get("State", {}).get("Name"),
                        tags=instance.get("Tags"),
                        details={
                            "instance_type": instance.get("InstanceType"),
                            "platform": instance.get("PlatformDetails")
                            or instance.get("Platform")
                            or "Linux/Unix",
                            "architecture": instance.get("Architecture"),
                            "image_id": instance.get("ImageId"),
                            "private_ip": instance.get("PrivateIpAddress"),
                            "public_ip": instance.get("PublicIpAddress"),
                            "vpc_id": instance.get("VpcId"),
                            "subnet_id": instance.get("SubnetId"),
                            "security_group_ids": [
                                group.get("GroupId")
                                for group in instance.get("SecurityGroups", [])
                            ],
                            "launch_time": instance.get("LaunchTime"),
                        },
                        partition=client.meta.partition,
                    )
    except Exception as error:
        yield make_error(
            provider="aws",
            scope=account,
            operation="ec2:DescribeInstances",
            error=error,
        )


def _s3_buckets(session: Any, account: str) -> Iterator[dict[str, Any]]:
    client = session.client("s3")
    try:
        pages = (
            client.get_paginator("list_buckets").paginate()
            if client.can_paginate("list_buckets")
            else [client.list_buckets()]
        )
        for page in pages:
            yield from _s3_bucket_page(client, account, page)
    except Exception as error:
        yield make_error(
            provider="aws",
            scope=account,
            operation="s3:ListBuckets",
            error=error,
        )


def _s3_bucket_page(
    client: Any,
    account: str,
    page: dict[str, Any],
) -> Iterator[dict[str, Any]]:
    for bucket in page.get("Buckets", []):
        name = bucket["Name"]
        tags = []
        try:
            location = client.get_bucket_location(Bucket=name).get(
                "LocationConstraint"
            ) or "us-east-1"
        except Exception as error:
            yield make_error(
                provider="aws",
                scope=account,
                operation=f"s3:GetBucketLocation:{name}",
                error=error,
            )
            location = None
        try:
            tags = client.get_bucket_tagging(Bucket=name).get("TagSet", [])
        except Exception as error:
            code = getattr(error, "response", {}).get("Error", {}).get("Code")
            if code != "NoSuchTagSet":
                yield make_error(
                    provider="aws",
                    scope=account,
                    operation=f"s3:GetBucketTagging:{name}",
                    error=error,
                )
        yield _asset(
            "aws",
            account,
            "s3:ListBuckets",
            location,
            bucket,
            resource_id=f"arn:{client.meta.partition}:s3:::{name}",
            name=name,
            resource_type="s3:bucket",
            tags=tags,
            details={"created_at": bucket.get("CreationDate")},
        )


def _service_inventory(
    client: Any,
    *,
    account: str,
    region: str,
    operation: str,
    result_key: str,
    resource_type: str,
    id_key: str,
    name_key: str | None,
    state_key: str | None,
    source: str,
    details: Any = None,
    partition: str = "aws",
    tag_fetcher: Any = None,
    **kwargs: Any,
) -> Iterator[dict[str, Any]]:
    try:
        if client.can_paginate(operation):
            pages = client.get_paginator(operation).paginate(**kwargs)
        else:
            pages = [getattr(client, operation)(**kwargs)]
        for page in pages:
            for item in page.get(result_key, []):
                tags = item.get("Tags")
                if tag_fetcher:
                    try:
                        tags = tag_fetcher(item)
                    except Exception as error:
                        yield make_error(
                            provider="aws",
                            scope=account,
                            operation=f"{source}:GetTags",
                            error=error,
                        )
                yield _asset(
                    "aws",
                    account,
                    source,
                    region,
                    item,
                    resource_id=item.get(id_key),
                    name=item.get(name_key) if name_key else None,
                    resource_type=resource_type,
                    state=item.get(state_key) if state_key else None,
                    tags=tags,
                    details=details(item) if details else {},
                    partition=partition,
                )
    except Exception as error:
        yield make_error(
            provider="aws",
            scope=account,
            operation=source,
            error=error,
        )


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del period_days
    session = new_session(profile)
    account = account_id(session)
    if scope and scope != account:
        raise ValueError(f"Authenticated AWS account {account} does not match --scope {scope}.")

    yield from _s3_buckets(session, account)
    for current_region, region_error in regions(session, region, account):
        if region_error:
            yield region_error
            continue
        ec2 = session.client("ec2", region_name=current_region)
        yield from _ec2_resources(ec2, account, current_region)
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_volumes",
            result_key="Volumes",
            resource_type="ec2:volume",
            id_key="VolumeId",
            name_key=None,
            state_key="State",
            source="ec2:DescribeVolumes",
            details=lambda item: {
                "size_gib": item.get("Size"),
                "volume_type": item.get("VolumeType"),
                "encrypted": item.get("Encrypted"),
                "availability_zone": item.get("AvailabilityZone"),
                "attached_instance_ids": [
                    attachment.get("InstanceId")
                    for attachment in item.get("Attachments", [])
                ],
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_snapshots",
            result_key="Snapshots",
            resource_type="ec2:snapshot",
            id_key="SnapshotId",
            name_key=None,
            state_key="State",
            source="ec2:DescribeSnapshots",
            details=lambda item: {
                "volume_id": item.get("VolumeId"),
                "size_gib": item.get("VolumeSize"),
                "encrypted": item.get("Encrypted"),
                "start_time": item.get("StartTime"),
            },
            OwnerIds=["self"],
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_vpcs",
            result_key="Vpcs",
            resource_type="ec2:vpc",
            id_key="VpcId",
            name_key=None,
            state_key="State",
            source="ec2:DescribeVpcs",
            details=lambda item: {"cidr_block": item.get("CidrBlock")},
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_subnets",
            result_key="Subnets",
            resource_type="ec2:subnet",
            id_key="SubnetId",
            name_key=None,
            state_key="State",
            source="ec2:DescribeSubnets",
            details=lambda item: {
                "vpc_id": item.get("VpcId"),
                "cidr_block": item.get("CidrBlock"),
                "availability_zone": item.get("AvailabilityZone"),
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_security_groups",
            result_key="SecurityGroups",
            resource_type="ec2:security-group",
            id_key="GroupId",
            name_key="GroupName",
            state_key=None,
            source="ec2:DescribeSecurityGroups",
            details=lambda item: {
                "vpc_id": item.get("VpcId"),
                "ingress_rule_count": len(item.get("IpPermissions", [])),
                "egress_rule_count": len(item.get("IpPermissionsEgress", [])),
                "ingress_from_anywhere": sum(
                    1
                    for rule in item.get("IpPermissions", [])
                    if any(
                        cidr.get("CidrIp") == "0.0.0.0/0"
                        or cidr.get("CidrIpv6") == "::/0"
                        for cidr in rule.get("IpRanges", []) + rule.get("Ipv6Ranges", [])
                    )
                ),
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_route_tables",
            result_key="RouteTables",
            resource_type="ec2:route-table",
            id_key="RouteTableId",
            name_key=None,
            state_key=None,
            source="ec2:DescribeRouteTables",
            details=lambda item: {
                "vpc_id": item.get("VpcId"),
                "route_count": len(item.get("Routes", [])),
                "subnet_ids": [
                    association.get("SubnetId")
                    for association in item.get("Associations", [])
                    if association.get("SubnetId")
                ],
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_network_interfaces",
            result_key="NetworkInterfaces",
            resource_type="ec2:network-interface",
            id_key="NetworkInterfaceId",
            name_key=None,
            state_key="Status",
            source="ec2:DescribeNetworkInterfaces",
            details=lambda item: {
                "vpc_id": item.get("VpcId"),
                "subnet_id": item.get("SubnetId"),
                "private_ip": item.get("PrivateIpAddress"),
                "public_ip": item.get("Association", {}).get("PublicIp"),
                "interface_type": item.get("InterfaceType"),
                "security_group_ids": [
                    group.get("GroupId") for group in item.get("Groups", [])
                ],
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_internet_gateways",
            result_key="InternetGateways",
            resource_type="ec2:internet-gateway",
            id_key="InternetGatewayId",
            name_key=None,
            state_key=None,
            source="ec2:DescribeInternetGateways",
            details=lambda item: {
                "attached_vpc_ids": [
                    attachment.get("VpcId")
                    for attachment in item.get("Attachments", [])
                ],
            },
            partition=ec2.meta.partition,
        )
        yield from _service_inventory(
            ec2,
            account=account,
            region=current_region,
            operation="describe_addresses",
            result_key="Addresses",
            resource_type="ec2:elastic-ip",
            id_key="AllocationId",
            name_key=None,
            state_key=None,
            source="ec2:DescribeAddresses",
            details=lambda item: {
                "public_ip": item.get("PublicIp"),
                "instance_id": item.get("InstanceId"),
                "network_interface_id": item.get("NetworkInterfaceId"),
            },
            partition=ec2.meta.partition,
        )
        rds = session.client("rds", region_name=current_region)
        yield from _service_inventory(
            rds,
            account=account,
            region=current_region,
            operation="describe_db_instances",
            result_key="DBInstances",
            resource_type="rds:db-instance",
            id_key="DBInstanceArn",
            name_key="DBInstanceIdentifier",
            state_key="DBInstanceStatus",
            source="rds:DescribeDBInstances",
            tag_fetcher=lambda item: rds.list_tags_for_resource(
                ResourceName=item["DBInstanceArn"]
            ).get("TagList", []),
            details=lambda item: {
                "engine": item.get("Engine"),
                "engine_version": item.get("EngineVersion"),
                "class": item.get("DBInstanceClass"),
                "backup_retention_days": item.get("BackupRetentionPeriod"),
                "multi_az": item.get("MultiAZ"),
                "publicly_accessible": item.get("PubliclyAccessible"),
            },
        )
        lambda_client = session.client("lambda", region_name=current_region)
        yield from _service_inventory(
            lambda_client,
            account=account,
            region=current_region,
            operation="list_functions",
            result_key="Functions",
            resource_type="lambda:function",
            id_key="FunctionArn",
            name_key="FunctionName",
            state_key="State",
            source="lambda:ListFunctions",
            tag_fetcher=lambda item: lambda_client.list_tags(
                Resource=item["FunctionArn"]
            ).get("Tags", {}),
            details=lambda item: {
                "runtime": item.get("Runtime"),
                "architecture": item.get("Architectures"),
                "last_modified": item.get("LastModified"),
                "memory_mb": item.get("MemorySize"),
            },
        )
        secrets = session.client("secretsmanager", region_name=current_region)
        yield from _service_inventory(
            secrets,
            account=account,
            region=current_region,
            operation="list_secrets",
            result_key="SecretList",
            resource_type="secretsmanager:secret",
            id_key="ARN",
            name_key="Name",
            state_key="Status",
            source="secretsmanager:ListSecrets",
            details=lambda item: {
                "rotation_enabled": item.get("RotationEnabled"),
                "last_rotated_date": item.get("LastRotatedDate"),
            },
        )
        dynamodb = session.client("dynamodb", region_name=current_region)
        try:
            for page in dynamodb.get_paginator("list_tables").paginate():
                for table_name in page.get("TableNames", []):
                    try:
                        table = dynamodb.describe_table(TableName=table_name)["Table"]
                        tags = dynamodb.list_tags_of_resource(
                            ResourceArn=table["TableArn"]
                        ).get("Tags", [])
                        yield _asset(
                            "aws",
                            account,
                            "dynamodb:DescribeTable",
                            current_region,
                            table,
                            resource_id=table.get("TableArn"),
                            name=table.get("TableName"),
                            resource_type="dynamodb:table",
                            state=table.get("TableStatus"),
                            tags=tags,
                            details={
                                "item_count": table.get("ItemCount"),
                                "size_bytes": table.get("TableSizeBytes"),
                                "billing_mode": table.get("BillingModeSummary", {}).get(
                                    "BillingMode"
                                ),
                                "creation_date": table.get("CreationDateTime"),
                            },
                        )
                    except Exception as error:
                        yield make_error(
                            provider="aws",
                            scope=account,
                            operation=f"dynamodb:DescribeTable:{table_name}",
                            error=error,
                        )
        except Exception as error:
            yield make_error(
                provider="aws",
                scope=account,
                operation="dynamodb:ListTables",
                error=error,
            )
