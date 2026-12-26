"""The shapes the __NOUN__ api returns: one result type per verb, and its rows.

The one home of every __NOUN__ result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result type is a TypedDict, or a generic one with every slot filled,
such as ``ListObject[Report]``. A result holds JSON types only: a date is an ISO string,
an exact amount a decimal string, never a float.
"""

from __future__ import annotations
