"""Explicit, verified profile copying for a new portable development build.

The normal build remains blank. This helper runs only when a source profile is
named, after the fresh packaged checks. It copies saved bytes without loading
the application, normalizing settings, or advancing setup/recovery evidence.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import time


PROFILE_DIRS = ('userdata', 'workflow-data')
REQUIRED = ('userdata/state.json', 'workflow-data/inventory.json')
STAGES = {'game', 'recipe', 'spaces', 'currency', 'stock', 'trial'}


class ProfileCopyError(ValueError):
    pass


@dataclass(frozen=True)
class SavedFile:
    data: bytes
    size: int
    modified: int


def _normal_directory(path):
    info = path.lstat()
    if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise ProfileCopyError('Profile links and junctions are not supported: ' + str(path))
    if not path.is_dir(): raise ProfileCopyError('Expected a profile directory: ' + str(path))


def _root(path):
    path = Path(path).absolute()
    if not path.exists(): raise ProfileCopyError('Profile folder does not exist: ' + str(path))
    _normal_directory(path)
    return path.resolve(strict=True)


def _read_snapshot(source):
    files = {}

    def visit(directory):
        _normal_directory(directory)
        for path in sorted(directory.iterdir()):
            info = path.lstat()
            if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
                raise ProfileCopyError('Profile links and junctions are not supported: ' + str(path))
            if path.is_dir():
                visit(path)
                continue
            if not path.is_file(): raise ProfileCopyError('Unsupported profile file: ' + str(path))
            if path.name.endswith('.tmp'):
                raise ProfileCopyError('A profile save is in progress. Wait for it to finish, then retry.')
            relative = path.relative_to(source).as_posix()
            data = path.read_bytes()
            after = path.stat()
            if (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(data) != after.st_size:
                raise ProfileCopyError('The source profile changed while reading it. Wait for saving to finish, then retry.')
            files[relative] = SavedFile(data, after.st_size, after.st_mtime_ns)

    for name in PROFILE_DIRS:
        if not (source / name).is_dir(): raise ProfileCopyError('Missing source profile directory: ' + name)
        visit(source / name)
    for name in REQUIRED:
        if name not in files: raise ProfileCopyError('Missing source profile file: ' + name)
    return files


def _document(snapshot, name):
    try:
        def invalid_constant(value): raise ValueError('Non-finite JSON value: ' + value)
        result = json.loads(snapshot[name].data.decode('utf-8-sig'), parse_constant=invalid_constant)
    except (ValueError, UnicodeError) as exc:
        raise ProfileCopyError('Malformed profile JSON: ' + name) from exc
    if not isinstance(result, dict): raise ProfileCopyError('Expected an object in ' + name)
    return result


def _object(document, key, source):
    result = document.get(key)
    if not isinstance(result, dict): raise ProfileCopyError('Missing or malformed ' + key + ' in ' + source)
    return result


def _positions(entries, source):
    result = {}
    if not entries: raise ProfileCopyError('Missing currency settings in ' + source)
    for key, entry in entries.items():
        if not isinstance(entry, dict): raise ProfileCopyError('Malformed currency settings in ' + source)
        points = entry.get('positions')
        if not isinstance(points, list) or any(not isinstance(p, list) or len(p) != 2 or
                any(type(n) is not int for n in p) for p in points):
            raise ProfileCopyError('Malformed currency positions in ' + source)
        result[key] = points
    return result


def _validate(snapshot):
    main = _document(snapshot, REQUIRED[0])
    inventory = _document(snapshot, REQUIRED[1])
    if main.get('version') != 1 or inventory.get('schema') != 1:
        raise ProfileCopyError('Unsupported profile version. Expected state version 1 and inventory schema 1.')
    settings = _object(main, 'settings', REQUIRED[0])
    _object(main, 'recipe', REQUIRED[0]); _object(main, 'presets', REQUIRED[0])
    main_positions = _positions(_object(main, 'currencies', REQUIRED[0]), REQUIRED[0])
    catalog = _object(inventory, 'catalog', REQUIRED[1])
    for name in ('products', 'recipes'):
        if not isinstance(catalog.get(name), list) or any(not isinstance(item, dict) for item in catalog[name]):
            raise ProfileCopyError('Malformed catalog ' + name + ' in ' + REQUIRED[1])
    _object(inventory, 'snapshots', REQUIRED[1])
    grid = _object(inventory, 'grid', REQUIRED[1])
    if any(not isinstance(grid.get(key), list) or len(grid[key]) != 2 or
           any(type(n) is not int for n in grid[key]) for key in ('first', 'last')):
        raise ProfileCopyError('Malformed stash grid in ' + REQUIRED[1])
    config = _object(inventory, 'workflow_config', REQUIRED[1])
    flow = _object(inventory, 'workflow', REQUIRED[1])
    if flow.get('status') in ('starting', 'running', 'waiting', 'pausing'):
        raise ProfileCopyError('Pause the source workflow before copying its profile.')
    craft = _object(inventory, 'craft_config', REQUIRED[1])
    craft_positions = _positions(_object(craft, 'currencies', REQUIRED[1]), REQUIRED[1])
    if inventory.get('currency_positions_sync_version') != 1 or main_positions != craft_positions:
        raise ProfileCopyError('The saved currency positions do not match between the two profile files. Save setup and retry.')
    if bool(settings.get('advanced_copy', False)) != bool(config.get('advanced_copy', False)):
        raise ProfileCopyError('The item-copy mode does not match between the two profile files. Save setup and retry.')
    setup = _object(inventory, 'cluster_setup', REQUIRED[1])
    if setup.get('stage') not in STAGES or not isinstance(setup.get('draft'), dict):
        raise ProfileCopyError('The saved setup progress is malformed.')
    for key in ('completed', 'dismissed'):
        if type(setup.get(key)) is not bool: raise ProfileCopyError('The saved setup ' + key + ' flag is malformed.')
    return dict(stage=setup['stage'], completed=setup['completed'], dismissed=setup['dismissed'],
                workflow_status=flow.get('status'), unfinished_job=bool(flow.get('job') or flow.get('suspended_craft')),
                stock_check_saved=bool(inventory.get('setup_audit')),
                empty_reference_verified=bool((inventory.get('empty_reference') or {}).get('verified')))


def inspect_profile(source, *, settle_seconds=.05):
    """Read a stable, internally consistent snapshot; never mutate source data."""
    source = _root(source)
    first = _read_snapshot(source)
    if settle_seconds: time.sleep(settle_seconds)
    second = _read_snapshot(source)
    if first != second:
        raise ProfileCopyError('The source profile changed between reads. Wait for saving to finish, then retry.')
    summary = _validate(second)
    return source, second, summary


def _check_empty_target(destination):
    for name in PROFILE_DIRS + ('monitor',):
        if (destination / name).exists() or (destination / name).is_symlink():
            raise ProfileCopyError('The new build already contains profile data: ' + name)


def _install_directory(staged, target):
    if target.exists(): raise ProfileCopyError('Profile data appeared in the new build during copying.')
    staged.rename(target)


def _remove_installed(target, destination):
    # Only directories installed by this transaction may be removed. Resolve
    # and verify each exact target stays inside this newly created build.
    if target.name not in PROFILE_DIRS or target.resolve().parent != destination.resolve():
        raise ProfileCopyError('Refusing to roll back a directory outside the destination build.')
    _normal_directory(target)
    shutil.rmtree(target)


def copy_profile(source, destination, *, report_path=None, settle_seconds=.05):
    """Copy both saved profile trees or leave the destination without either."""
    source, snapshot, summary = inspect_profile(source, settle_seconds=settle_seconds)
    destination = _root(destination)
    if source == destination or source in destination.parents or destination in source.parents:
        raise ProfileCopyError('Source and destination builds must be separate folders.')
    _check_empty_target(destination)
    report_path = Path(report_path).absolute() if report_path is not None else None
    if report_path is not None:
        resolved_report = report_path.resolve()
        if resolved_report == source or source in resolved_report.parents:
            raise ProfileCopyError('The copy report must not change the source build.')
        if any(resolved_report == destination / name or destination / name in resolved_report.parents for name in PROFILE_DIRS):
            raise ProfileCopyError('The copy report must be outside the profile directories.')
        if report_path.exists(): raise ProfileCopyError('A profile-copy report already exists at the requested path.')
    installed = []
    lock = destination / '.profile-copy.lock'
    try: lock.mkdir()
    except FileExistsError as exc: raise ProfileCopyError('Another profile copy is already in progress for this build.') from exc
    report = None; report_created = False
    try:
        with tempfile.TemporaryDirectory(prefix='.profile-copy-', dir=destination) as temporary:
            staged = Path(temporary).resolve()
            if staged.parent != destination: raise ProfileCopyError('The staging folder is outside the destination build.')
            for name in PROFILE_DIRS: (staged / name).mkdir()
            for relative, file in snapshot.items():
                target = staged / relative; target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(file.data)
                if target.read_bytes() != file.data: raise ProfileCopyError('A staged profile file failed verification: ' + relative)
            if _read_snapshot(source) != snapshot:
                raise ProfileCopyError('The source profile changed before copying finished. Retry after saving stops.')
            _check_empty_target(destination)
            for name in PROFILE_DIRS:
                target = destination / name
                _install_directory(staged / name, target); installed.append(target)
            copied = _read_snapshot(destination)
            if set(copied) != set(snapshot) or any(copied[name].data != file.data for name, file in snapshot.items()):
                raise ProfileCopyError('The copied profile failed byte-for-byte verification.')
            if _read_snapshot(source) != snapshot:
                raise ProfileCopyError('The source profile changed during installation. Retry after saving stops.')
            report = dict(passed=True, source=str(source), destination=str(destination),
                          source_unchanged=True, copied_without_changes=True, progress=summary,
                          files=[dict(path=name, bytes=file.size, sha256=hashlib.sha256(file.data).hexdigest())
                                 for name, file in sorted(snapshot.items())])
            if report_path is not None:
                report_path.parent.mkdir(parents=True, exist_ok=True)
                # Exclusive creation avoids replacing a previous verification.
                with report_path.open('x', encoding='utf-8') as stream:
                    report_created = True
                    stream.write(json.dumps(report, indent=2) + '\n')
        return report
    except BaseException:
        for target in reversed(installed):
            if target.exists(): _remove_installed(target, destination)
        if report_created and report_path is not None and report_path.exists(): report_path.unlink()
        raise
    finally:
        lock.rmdir()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate or explicitly copy a saved Crafting Exile profile')
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check'); check.add_argument('--source', required=True, type=Path)
    copying = commands.add_parser('copy'); copying.add_argument('--source', required=True, type=Path)
    copying.add_argument('--destination', required=True, type=Path); copying.add_argument('--report', required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'check':
            _, files, summary = inspect_profile(args.source)
            print(json.dumps(dict(valid=True, files=len(files), progress=summary)))
        else:
            report = copy_profile(args.source, args.destination, report_path=args.report)
            print(json.dumps(dict(passed=True, files=len(report['files']), progress=report['progress'])))
        return 0
    except (OSError, ProfileCopyError) as exc:
        print('Profile copy stopped: ' + str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__': raise SystemExit(main())
