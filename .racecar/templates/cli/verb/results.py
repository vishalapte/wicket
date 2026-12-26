class __RESULT__(TypedDict):
    """What ``__NOUN__ __VERB__`` returns. Its fields are the author's to declare.

    ``object`` names the kind of thing returned. Many things are a list: the verb returns
    ``ListObject[<Item>]`` from the package's ``schema`` module in place of this class.
    """

    object: Literal["__NOUN_ID__"]
