from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error


def new_session(profile: str | None, region: str | None = None) -> Any:
    try:
        import boto3
    except ImportError as error:
        raise RuntimeError("Install AWS dependencies with `pip install '.[aws]'`.") from error
    return boto3.Session(profile_name=profile, region_name=region)


def account_id(session: Any) -> str:
    return session.client("sts").get_caller_identity()["Account"]


def regions(
    session: Any,
    requested: str | None,
    account: str,
) -> Iterator[tuple[str | None, dict[str, Any] | None]]:
    if requested:
        yield requested, None
        return
    try:
        response = session.client("ec2", region_name="us-east-1").describe_regions(
            AllRegions=False
        )
    except Exception as error:
        yield None, make_error(
            provider="aws",
            scope=account,
            operation="ec2:DescribeRegions",
            error=error,
        )
        return
    for item in response.get("Regions", []):
        yield item["RegionName"], None


def tags_from_aws(tags: Any) -> dict[str, str]:
    if isinstance(tags, dict):
        return {str(key): str(value) for key, value in tags.items()}
    if isinstance(tags, list):
        return {
            str(item["Key"]): str(item.get("Value", ""))
            for item in tags
            if isinstance(item, dict) and "Key" in item
        }
    return {}
