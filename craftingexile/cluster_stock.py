"""Guarded calibration tasks and stock-scan validation for Cluster Workflow.

Extracted from legacy bench_batch.py so Cluster Workflow has zero dependency on
the retired 1.2 bench UI or theme.
"""
from __future__ import annotations

from .inventory import Grid, new_snapshot, scan_cells, tab_role


def _same_coordinates(first, second, size):
    """JSON arrays and in-memory tuples describe the same physical pixels."""
    return (isinstance(first, (list, tuple)) and isinstance(second, (list, tuple))
            and len(first) == len(second) == size
            and all(type(value) is int for values in (first, second) for value in values)
            and tuple(first) == tuple(second))


def _same_grid(first, second):
    return (isinstance(first, dict) and isinstance(second, dict)
            and set(first) == set(second) == {'first', 'last'}
            and all(_same_coordinates(first[key], second[key], 2) for key in ('first', 'last')))


def validate_stock_result(result, state):
    profile = state.get('empty_reference') or {}
    audit = result.get('setup_audit') or {}
    if not audit.get('finished') or not audit.get('staging_empty'):
        raise ValueError('The inventory-cell check did not finish. Run Check setup and stock again')
    if not _same_coordinates(audit.get('window_rect'), profile.get('window_rect'), 4):
        raise ValueError('The game window changed since the setup pictures. Restore its size and position, then check again')
    expected = {(r, c) for r in range(1, 13) for c in range(1, 13)}
    for key in ('3', '4'):
        snapshot = result.get('snapshots', {}).get(key) or {}
        role = tab_role(key)
        if snapshot.get('state') != 'Scan finished':
            raise ValueError(f'The {role} scan did not finish. Run the check again')
        if not _same_grid(snapshot.get('grid'), state.get('grid')):
            raise ValueError(f'The {role} scan uses a different stash grid. Run the check again with the current setup')
        if not profile.get('id') or snapshot.get('reference_id') != profile['id']:
            raise ValueError(f'The {role} scan uses an older empty-stash picture. Run the check again')
        records = snapshot.get('records') or []
        if (not isinstance(records, (list, tuple))
                or any(not isinstance(record, dict)
                       or type(record.get('row')) is not int or type(record.get('column')) is not int
                       for record in records)):
            raise ValueError(f'The {role} scan contains invalid cell positions. Run the check again')
        cells = {(record['row'], record['column']) for record in records}
        if len(cells) != len(records) or cells - expected:
            raise ValueError(f'The {role} scan contains repeated or invalid cell positions. Run the check again')
        missing = expected - cells
        if missing:
            row, column = min(missing)
            count = len(missing)
            description = 'cell was' if count == 1 else 'cells were'
            raise ValueError(f'{role}: {count} {description} not checked. First: row {row}, column {column}. Run the check again')
        unread = [record for record in records if record.get('status') not in ('Read', 'Empty')]
        if unread:
            first = unread[0]
            count = len(unread)
            description = 'unread cell' if count == 1 else 'unread cells'
            raise ValueError(f'{role}: {count} {description}. First: row {first["row"]}, column {first["column"]}. Run the check again')


def perform_task(state, task, stop, emit=lambda text: None, point=None):
    """Read-only operations, except the existing verified stash-tab switches."""
    from .inventory_reader import ReadOnlyReader, copy_mode
    from .inventory_capture import capture_grid, game_rect
    from .inventory_vision import reference_profile, compare_grid, encode_image
    expected = (state.get('workflow_config') or {}).get('viewport', {}).get('bounds') or (state.get('empty_reference') or {}).get('window_rect')
    if expected and game_rect() != expected:
        raise ValueError('The game window changed. Go back and capture the stash corners again')
    if task == 'stock':
        from .inventory_setup import scan_stock
        scan_stock(state, stop, lambda current: None, emit)
        return {'snapshots': state['snapshots'], 'setup_audit': state['setup_audit']}
    if task.startswith('tab_'):
        from .inventory_refill import capture_tab_reference
        return {'candidate': capture_tab_reference(state, task[4:], point, stop)}
    reader = ReadOnlyReader(stop, advanced_copy=copy_mode(state))
    try:
        if task == 'slot':
            from .inventory_transfer import LiveChecks
            return {'candidate': LiveChecks(state, reader).capture_slot()}
        grid = Grid(tuple(state['grid']['first']), tuple(state['grid']['last']))
        grid.validate()
        first, bounds = capture_grid(reader, grid)
        if task == 'empty':
            return {'candidate': reference_profile(first, grid, bounds)}
        if task != 'audit':
            raise ValueError('Unknown setup operation')
        reader._wait(.2)
        second, second_bounds = capture_grid(reader, grid)
        if bounds != second_bounds:
            raise ValueError('The game window changed during the capture')
        profile = state['empty_reference']
        visual = compare_grid(profile, first, second, grid, bounds)
        snapshot = new_snapshot('3', grid, [(r, c) for r in range(1, 13) for c in range(1, 13)])
        snapshot.update(scan_mode='audit', visual_image=encode_image(second), reference_id=profile['id'], advanced_copy=copy_mode(state))
        scan_cells(reader, snapshot,
                   lambda record: emit(f"Checking cell {(record['row'] - 1) * 12 + record['column']} of 144"), visual)
        return {'snapshot': snapshot}
    finally:
        reader.close()
