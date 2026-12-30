"""The health worker: the assessment, with no knowledge of who calls it.

``evidence`` reads back what the logs already record; ``assess`` turns it, and what the api
gathered from the other nouns' files, into each account's state, each job's last result,
the problems, the gaps and the verdict. Neither writes anything. ``api`` imports from here;
the renderers under ``lib/renderer/`` import only ``lib.results``.
"""
