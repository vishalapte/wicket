"""pin: a namespace only; import ``api`` or ``lib``, no re-exports.

A pinned message's file carries the macOS user-immutable flag (``chflags uchg``), so no
deleter can remove it until ``pin clear``. A system with no such flag (Linux) refuses every
verb with ``no_file_flags``. Each Message-ID is resolved to its stored file by
`wicket.lookup`, the rule ``wicket resolve`` uses.
"""
