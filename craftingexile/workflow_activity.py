"""Display-only activity list. No imports, so the monitor can use it as well."""


def merged_activity(flow, limit):
    """Durable workflow events interleaved with recent craft detail, oldest first.

    Entries saved before the detail stream existed have no sequence number;
    they sort first and keep their original order.
    """
    events = list(flow.get('events', []))[-limit:]
    detail = list(flow.get('craft_events', []))[-limit:]
    if not detail:
        return events
    def order(entry):
        seq = entry.get('seq')
        return seq if type(seq) is int else 0
    return sorted(events + detail, key=order)[-limit:]
