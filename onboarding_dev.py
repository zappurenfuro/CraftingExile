"""Isolated Cluster Workflow development build.

Builds start fresh unless profile preservation was explicitly requested. Profiles
live beside the executable, or under build/cluster-dev-1.4.5 from source.
"""
import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description='Crafting Exile Cluster Workflow development build')
    parser.add_argument('--self-test', metavar='REPORT', type=Path,
                        help='Run offline checks using a temporary profile and write a JSON report')
    parser.add_argument('--profile-root', type=Path,
                        help='Use this profile folder, including after an administrator restart')
    args = parser.parse_args()
    if args.self_test is not None:
        from craftingexile.cluster_selftest import run
        return run(args.self_test)
    from craftingexile.cluster_window import main as run_app
    return run_app(root=args.profile_root)


if __name__ == '__main__':
    raise SystemExit(main())
