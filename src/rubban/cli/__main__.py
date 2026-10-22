"""``python -m rubban.cli`` is ``rub`` (009 research C3): the console runs each command this way,
as an argument list, with the same program name in its help."""

from rubban.cli import app

app(prog_name="rub")
