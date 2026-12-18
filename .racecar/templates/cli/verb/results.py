class __RESULT__(TypedDict):
    """What ``__NOUN__ __VERB__`` returns. Its fields are the author's to declare.

    ``object`` names the kind of thing returned. Many things are a list: ``object`` is
    ``"list"``, beside ``data: list[...]`` and ``has_more: bool``.
    """

    object: Literal["__NOUN_ID__"]
