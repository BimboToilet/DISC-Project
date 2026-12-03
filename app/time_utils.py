"""Time helpers based on the local timezone of the running server."""

import datetime as dt


def now_local() -> dt.datetime:
    """Return the current local wall-clock time as a naive datetime.

    The database schema stores naive timestamps, so the local timezone is
    applied at the boundary and the value is then stored without tzinfo.
    In Docker, /etc/localtime is mounted from the host by docker-compose.
    """
    return dt.datetime.now().astimezone().replace(tzinfo=None)
