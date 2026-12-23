"""Pieces shared by the Browse workspace mixins."""

POST_LOAD_LIMIT = 20000
POST_LOAD_STEP = 50000

def dedupe_crossposts(rows):
    """One row per message-ID: a crossposted article appears once per group."""
    best = {}
    for row in rows:
        message_id = row[6]
        current = best.get(message_id)
        if current is None or (current[8] and not row[8]):
            best[message_id] = row  # prefer an unread copy
    return list(best.values())
