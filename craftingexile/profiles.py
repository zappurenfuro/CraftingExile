"""Named saved profiles for Crafting Exile and Cluster Workflow.

Active files remain in <root>/userdata/state.json and
<root>/workflow-data/inventory.json so existing runners, self-tests, and UAC
restarts work unchanged. Saved profiles live under <root>/profiles/<slug>/.
Importing from another folder is strictly read-only on the source.
"""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import re
import shutil
import stat
import sys

from .inventory import now
from .storage import asset_path, atomic_json, default_state, import_recipe
from .workflow import ACTIVE, initialize, startup

MANIFEST_VERSION = 1
DEFAULT_SLUG = 'default'
DEFAULT_NAME = 'Default'
STATE_REL = Path('userdata') / 'state.json'
INVENTORY_REL = Path('workflow-data') / 'inventory.json'


class ProfileError(ValueError):
    """A profile operation could not be completed safely."""


def profiles_dir(root) -> Path:
    return Path(root) / 'profiles'


def manifest_path(root) -> Path:
    return profiles_dir(root) / 'manifest.json'


def has_profiles(root) -> bool:
    return manifest_path(root).is_file()


def _check_no_link(path: Path):
    if not path.exists() and not path.is_symlink():
        return
    info = path.lstat()
    if path.is_symlink() or getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise ProfileError('Links and junctions are not supported in profile folders: ' + str(path))


def _slugify(name: str, existing=()) -> str:
    cleaned = re.sub(r'[^a-z0-9]+', '-', str(name).strip().casefold()).strip('-')
    base = (cleaned or 'profile')[:40]
    taken = set(existing)
    if base not in taken:
        return base
    index = 2
    while f'{base}-{index}' in taken:
        index += 1
    return f'{base}-{index}'


def _validate_name(name: str, manifest: dict, *, exclude_slug: str | None = None) -> str:
    text = ' '.join(str(name or '').split()).strip()
    if not text:
        raise ProfileError('Enter a profile name.')
    if len(text) > 64:
        raise ProfileError('Profile names must be 64 characters or fewer.')
    for slug, meta in manifest.get('profiles', {}).items():
        if slug == exclude_slug:
            continue
        if str(meta.get('name', '')).strip().casefold() == text.casefold():
            raise ProfileError(f'A profile named "{text}" already exists.')
    return text


def _read_json_object(path: Path, label: str) -> dict:
    _check_no_link(path)
    if not path.is_file():
        raise ProfileError(f'Missing {label}: {path}')
    try:
        def bad_constant(value):
            raise ValueError('Non-finite JSON value: ' + value)
        data = json.loads(path.read_text(encoding='utf-8-sig'), parse_constant=bad_constant)
    except (OSError, ValueError, UnicodeError) as exc:
        raise ProfileError(f'Could not read {label}: {exc}') from exc
    if not isinstance(data, dict):
        raise ProfileError(f'Expected a JSON object in {label}.')
    return data


def _fresh_state() -> dict:
    state = default_state()
    state['settings']['advanced_copy'] = True
    presets_file = asset_path('basic_presets.json')
    if presets_file.exists():
        try:
            for name, raw in json.loads(presets_file.read_text(encoding='utf-8')).items():
                state['presets'][name] = import_recipe(raw)
        except (OSError, ValueError):
            pass
    if 'MIN LIFE' in state['presets']:
        state['recipe'] = copy.deepcopy(state['presets']['MIN LIFE'])
        state['last_preset'] = 'MIN LIFE'
    return state


def _fresh_pair() -> tuple[dict, dict]:
    from .cluster_products import ensure_example
    from .onboarding import new_inventory
    state = _fresh_state()
    inventory = new_inventory()
    inventory['workflow_config']['advanced_copy'] = True
    ensure_example(state, inventory)
    return state, inventory


def _read_active_pair(root: Path) -> tuple[dict, dict]:
    state_file = root / STATE_REL
    inv_file = root / INVENTORY_REL
    fresh_state, fresh_inv = None, None
    if state_file.is_file():
        state = _read_json_object(state_file, 'userdata/state.json')
    else:
        fresh_state, fresh_inv = _fresh_pair()
        state = fresh_state
    if inv_file.is_file():
        inventory = _read_json_object(inv_file, 'workflow-data/inventory.json')
    else:
        if fresh_inv is None:
            _, fresh_inv = _fresh_pair()
        inventory = fresh_inv
    return state, inventory


def _write_pair_atomic(state_path: Path, inv_path: Path, state: dict, inventory: dict, *, compact_inventory: bool = True):
    prev_state = state_path.read_bytes() if state_path.is_file() else None
    prev_inv = inv_path.read_bytes() if inv_path.is_file() else None
    try:
        atomic_json(state_path, state)
        atomic_json(inv_path, inventory, compact=compact_inventory)
    except Exception:
        try:
            if prev_state is None:
                if state_path.exists():
                    state_path.unlink()
            else:
                atomic_json(state_path, json.loads(prev_state.decode('utf-8')))
        except Exception:
            pass
        try:
            if prev_inv is None:
                if inv_path.exists():
                    inv_path.unlink()
            else:
                atomic_json(inv_path, json.loads(prev_inv.decode('utf-8')), compact=compact_inventory)
        except Exception:
            pass
        raise


def _profile_files(root: Path, slug: str) -> tuple[Path, Path]:
    folder = profiles_dir(root) / slug
    return folder / 'state.json', folder / 'inventory.json'


def load_manifest(root) -> dict:
    """Return the saved profile manifest, or a virtual single-profile view if none exists yet."""
    root = Path(root)
    path = manifest_path(root)
    if not path.is_file():
        stamp = now()
        return dict(
            version=MANIFEST_VERSION,
            active=DEFAULT_SLUG,
            order=[DEFAULT_SLUG],
            profiles={DEFAULT_SLUG: dict(name=DEFAULT_NAME, created=stamp, updated=stamp, source='')},
        )
    data = _read_json_object(path, 'profiles/manifest.json')
    profiles = data.get('profiles')
    if not isinstance(profiles, dict) or not profiles:
        raise ProfileError('Profile manifest is empty or corrupted.')
    order = [s for s in data.get('order', []) if s in profiles]
    for slug in profiles:
        if slug not in order:
            order.append(slug)
    active = data.get('active')
    if active not in profiles:
        active = order[0]
    return dict(version=MANIFEST_VERSION, active=active, order=order, profiles=copy.deepcopy(profiles))


def _save_manifest(root: Path, manifest: dict):
    atomic_json(manifest_path(root), manifest)


def list_profiles(root) -> tuple[str, list[dict]]:
    manifest = load_manifest(root)
    items = [dict(slug=slug, **manifest['profiles'][slug]) for slug in manifest['order']]
    return manifest['active'], items


def ensure_initialized(root) -> dict:
    """Materialize profiles/manifest.json from the current active profile if needed."""
    root = Path(root)
    if has_profiles(root):
        return load_manifest(root)
    state, inventory = _read_active_pair(root)
    stamp = now()
    manifest = dict(
        version=MANIFEST_VERSION,
        active=DEFAULT_SLUG,
        order=[DEFAULT_SLUG],
        profiles={DEFAULT_SLUG: dict(name=DEFAULT_NAME, created=stamp, updated=stamp, source='')},
    )
    sp, ip = _profile_files(root, DEFAULT_SLUG)
    _write_pair_atomic(sp, ip, state, inventory)
    _save_manifest(root, manifest)
    return manifest


def save_active_snapshot(root) -> bool:
    """Persist the currently active userdata/workflow-data back into its profile slot."""
    root = Path(root)
    if not has_profiles(root):
        return False
    manifest = load_manifest(root)
    active = manifest['active']
    state, inventory = _read_active_pair(root)
    sp, ip = _profile_files(root, active)
    _write_pair_atomic(sp, ip, state, inventory)
    manifest['profiles'][active]['updated'] = now()
    _save_manifest(root, manifest)
    return True


def _legacy_is_calibrated(inventory: dict) -> bool:
    """Whether an imported 1.0.x workflow profile already completed live stash calibration."""
    profile = inventory.get('empty_reference') or {}
    bounds = profile.get('window_rect')
    grid = inventory.get('grid') or {}
    if not (profile.get('accepted') and profile.get('verified') and bounds and profile.get('grid') == grid):
        return False
    transfer = inventory.get('transfer_setup') or {}
    slot = transfer.get('reference') or {}
    if not (slot.get('accepted') and slot.get('window_rect') == bounds and slot.get('grid') == grid):
        return False
    refs = inventory.get('refill_tabs') or {}
    if set(refs) != {'3', '4', 'currency'}:
        return False
    if any(not ref.get('accepted') or ref.get('window_rect') != bounds or ref.get('grid') != grid for ref in refs.values()):
        return False
    audit = inventory.get('setup_audit') or {}
    return bool(audit.get('finished') and audit.get('staging_empty'))


def _normalize_imported_pair(state: dict, inventory: dict, source_label: str) -> tuple[dict, dict]:
    state = copy.deepcopy(state)
    inventory = copy.deepcopy(inventory)
    if state.get('version') != 1:
        raise ProfileError('Unsupported state.json version (expected version 1).')
    if inventory.get('schema') != 1:
        raise ProfileError('Unsupported inventory.json schema (expected schema 1).')
    initialize(inventory)
    startup(inventory)
    # Keep copy-mode consistent between both files without discarding snapshots.
    settings = state.setdefault('settings', {})
    advanced = bool(settings.get('advanced_copy', False))
    inventory['workflow_config'].setdefault('advanced_copy', advanced)
    settings['advanced_copy'] = bool(inventory['workflow_config']['advanced_copy'])
    # Sync currency positions from state.json if not yet migrated, or keep synced.
    from .workflow_positions import migrate_positions, sync_positions
    migrate_positions(inventory, state)
    sync_positions(inventory, state.get('currencies', {}))
    from .workflow_limits import sync_currency_limits
    sync_currency_limits(inventory, state.get('currencies', {}))
    # Preserve existing 1.3.x cluster_setup verbatim; adapt 1.0.x profiles cleanly.
    if 'cluster_setup' not in inventory:
        calibrated = _legacy_is_calibrated(inventory)
        inventory['cluster_setup'] = dict(
            version=1,
            stage='trial' if calibrated else 'game',
            dismissed=calibrated,
            completed=calibrated,
            imported_from=source_label,
            draft={},
            first_run={},
        )
    return state, inventory


def create_profile(root, name: str, *, duplicate: bool = False, activate: bool = True) -> dict:
    root = Path(root)
    manifest = ensure_initialized(root)
    save_active_snapshot(root)
    manifest = load_manifest(root)
    clean_name = _validate_name(name, manifest)
    slug = _slugify(clean_name, manifest['profiles'].keys())
    if duplicate:
        state, inventory = _read_active_pair(root)
    else:
        state, inventory = _fresh_pair()
    sp, ip = _profile_files(root, slug)
    _write_pair_atomic(sp, ip, state, inventory)
    stamp = now()
    manifest['profiles'][slug] = dict(
        name=clean_name,
        created=stamp,
        updated=stamp,
        source='Duplicated from ' + manifest['profiles'][manifest['active']]['name'] if duplicate else 'Fresh profile',
    )
    manifest['order'].append(slug)
    _save_manifest(root, manifest)
    if activate:
        switch_profile(root, slug)
    return dict(slug=slug, **manifest['profiles'][slug])


def import_profile(root, source_root, name: str, *, activate: bool = False, require_paused: bool = True) -> dict:
    """Import userdata/state.json and workflow-data/inventory.json from another build folder.

    The source folder is read strictly read-only and never modified.
    """
    root = Path(root)
    source = Path(source_root).resolve()
    _check_no_link(source)
    if not source.is_dir():
        raise ProfileError('Source folder does not exist: ' + str(source))
    for rel in (STATE_REL, INVENTORY_REL):
        tmp = (source / rel).with_suffix((source / rel).suffix + '.tmp')
        if tmp.exists():
            raise ProfileError('A save is in progress in the source folder. Wait for it to finish, then retry.')
    raw_state = _read_json_object(source / STATE_REL, 'source userdata/state.json')
    raw_inv = _read_json_object(source / INVENTORY_REL, 'source workflow-data/inventory.json')
    flow_status = (raw_inv.get('workflow') or {}).get('status')
    if require_paused and flow_status in ACTIVE:
        raise ProfileError(f'Pause and close the source app before importing (current status: {flow_status}).')
    state, inventory = _normalize_imported_pair(raw_state, raw_inv, source.name)

    manifest = ensure_initialized(root)
    save_active_snapshot(root)
    manifest = load_manifest(root)
    clean_name = _validate_name(name, manifest)
    slug = _slugify(clean_name, manifest['profiles'].keys())
    sp, ip = _profile_files(root, slug)
    _write_pair_atomic(sp, ip, state, inventory)
    stamp = now()
    manifest['profiles'][slug] = dict(
        name=clean_name,
        created=stamp,
        updated=stamp,
        source=str(source),
    )
    manifest['order'].append(slug)
    _save_manifest(root, manifest)
    if activate:
        switch_profile(root, slug)
    return dict(slug=slug, **manifest['profiles'][slug])


def switch_profile(root, slug: str) -> dict:
    root = Path(root)
    manifest = ensure_initialized(root)
    if slug not in manifest['profiles']:
        raise ProfileError('Selected profile does not exist.')
    if slug == manifest['active']:
        save_active_snapshot(root)
        return dict(slug=slug, **manifest['profiles'][slug])
    save_active_snapshot(root)
    manifest = load_manifest(root)
    sp, ip = _profile_files(root, slug)
    target_state = _read_json_object(sp, f'profile "{slug}" state.json')
    target_inv = _read_json_object(ip, f'profile "{slug}" inventory.json')
    _write_pair_atomic(root / STATE_REL, root / INVENTORY_REL, target_state, target_inv)
    manifest['active'] = slug
    manifest['profiles'][slug]['updated'] = now()
    _save_manifest(root, manifest)
    return dict(slug=slug, **manifest['profiles'][slug])


def rename_profile(root, slug: str, new_name: str) -> dict:
    root = Path(root)
    manifest = ensure_initialized(root)
    if slug not in manifest['profiles']:
        raise ProfileError('Selected profile does not exist.')
    clean = _validate_name(new_name, manifest, exclude_slug=slug)
    manifest['profiles'][slug]['name'] = clean
    manifest['profiles'][slug]['updated'] = now()
    _save_manifest(root, manifest)
    return dict(slug=slug, **manifest['profiles'][slug])


def delete_profile(root, slug: str):
    root = Path(root)
    manifest = ensure_initialized(root)
    if slug not in manifest['profiles']:
        raise ProfileError('Selected profile does not exist.')
    if slug == manifest['active']:
        raise ProfileError('Switch to another profile before deleting the active profile.')
    if len(manifest['profiles']) <= 1:
        raise ProfileError('Keep at least one profile.')
    folder = (profiles_dir(root) / slug).resolve()
    expected_parent = profiles_dir(root).resolve()
    if folder.parent != expected_parent:
        raise ProfileError('Refusing to remove a folder outside profiles/.')
    if folder.exists():
        _check_no_link(folder)
        shutil.rmtree(folder)
    manifest['profiles'].pop(slug, None)
    manifest['order'] = [s for s in manifest['order'] if s != slug]
    _save_manifest(root, manifest)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Manage saved Crafting Exile profiles')
    sub = parser.add_subparsers(dest='command', required=True)

    p_list = sub.add_parser('list')
    p_list.add_argument('--root', required=True, type=Path)

    p_imp = sub.add_parser('import')
    p_imp.add_argument('--root', required=True, type=Path)
    p_imp.add_argument('--source', required=True, type=Path)
    p_imp.add_argument('--name', required=True)
    p_imp.add_argument('--activate', action='store_true')

    p_sw = sub.add_parser('switch')
    p_sw.add_argument('--root', required=True, type=Path)
    p_sw.add_argument('--slug', required=True)

    p_new = sub.add_parser('create')
    p_new.add_argument('--root', required=True, type=Path)
    p_new.add_argument('--name', required=True)
    p_new.add_argument('--duplicate', action='store_true')
    p_new.add_argument('--no-activate', action='store_true')

    args = parser.parse_args(argv)
    try:
        if args.command == 'list':
            active, items = list_profiles(args.root)
            print(json.dumps(dict(ok=True, active=active, profiles=items), indent=2))
        elif args.command == 'import':
            entry = import_profile(args.root, args.source, args.name, activate=args.activate)
            print(json.dumps(dict(ok=True, profile=entry), indent=2))
        elif args.command == 'switch':
            entry = switch_profile(args.root, args.slug)
            print(json.dumps(dict(ok=True, profile=entry), indent=2))
        elif args.command == 'create':
            entry = create_profile(args.root, args.name, duplicate=args.duplicate, activate=not args.no_activate)
            print(json.dumps(dict(ok=True, profile=entry), indent=2))
        return 0
    except (OSError, ProfileError) as exc:
        print(json.dumps(dict(ok=False, error=str(exc))), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
