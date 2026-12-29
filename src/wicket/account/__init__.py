"""account: a namespace only; import ``api`` or ``lib``, no re-exports.

An account has two folders of one name: its config folder,
``~/.config/wicket/accounts/<name>/``, holding an ``imap.json`` link to its credential
file (a mailbox has one, a bucket none), and its data folder,
``<mail-root>/accounts/<name>/``. This noun makes, lists and deletes both; ``routes``
under it edits which account mail goes to.
"""
