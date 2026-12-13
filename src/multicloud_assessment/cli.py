from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Callable


Collector = Callable[..., Iterable[dict[str, Any]]]


def _collector(provider: str, domain: str) -> Collector:
    module_names = {
        ("aws", "inventory"): "multicloud_assessment.collectors.aws_inventory",
        ("aws", "backup"): "multicloud_assessment.collectors.aws_backup",
        ("azure", "inventory"): "multicloud_assessment.collectors.azure_inventory",
        ("azure", "backup"): "multicloud_assessment.collectors.azure_backup",
        ("gcp", "inventory"): "multicloud_assessment.collectors.gcp_inventory",
        ("gcp", "backup"): "multicloud_assessment.collectors.gcp_backup",
        ("oci", "inventory"): "multicloud_assessment.collectors.oci_inventory",
        ("oci", "backup"): "multicloud_assessment.collectors.oci_backup",
    }
    from importlib import import_module

    module_name = module_names[(provider, domain)]
    try:
        return import_module(module_name).collect
    except ImportError as error:
        extra = provider
        raise RuntimeError(
            f"Missing dependencies for {provider}; install with "
            f"`python -m pip install '.[{extra}]'`"
        ) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cloud-assessment",
        description="Collect cloud inventory or backup evidence using read-only APIs.",
    )
    parser.add_argument("--provider", choices=("aws", "azure", "gcp", "oci"), required=True)
    parser.add_argument("--domain", choices=("inventory", "backup"), required=True)
    parser.add_argument(
        "--scope",
        help="Subscription ID, project ID, organization/folder scope, or tenancy OCID.",
    )
    parser.add_argument("--region", help="Limit AWS or OCI collection to one region.")
    parser.add_argument("--profile", help="AWS or OCI SDK profile name.")
    parser.add_argument(
        "--period-days",
        type=int,
        default=30,
        help="Look-back period for backup jobs where the provider supports it (default: 30).",
    )
    parser.add_argument(
        "--output",
        default="-",
        help="JSONL output path; use '-' for stdout (default: '-').",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.period_days < 1:
        _parser().error("--period-days must be greater than zero")
    if args.provider in {"azure", "gcp", "oci"} and not args.scope:
        _parser().error(f"--scope is required for {args.provider}")

    try:
        collect = _collector(args.provider, args.domain)
    except RuntimeError as error:
        print(str(error), file=sys.stderr)
        return 2

    output = sys.stdout
    close_output = False
    if args.output != "-":
        output = Path(args.output).open("w", encoding="utf-8")
        close_output = True

    errors = 0
    count = 0
    try:
        for item in collect(
            scope=args.scope,
            region=args.region,
            profile=args.profile,
            period_days=args.period_days,
        ):
            output.write(json.dumps(item, sort_keys=True) + "\n")
            count += 1
            errors += item.get("record_type") == "collection_error"
    finally:
        if close_output:
            output.close()

    print(
        f"Collected {count} records ({errors} collection errors).",
        file=sys.stderr,
    )
    return 2 if errors else 0
