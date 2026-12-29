def used() -> int:
    return 1


def unused_helper() -> int:
    return 2


@route("/x")
def handler() -> int:
    return 3


used()
