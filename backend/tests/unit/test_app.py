from flowcore import __version__
from flowcore.main import create_app


def test_create_app_sets_metadata() -> None:
    app = create_app()

    assert app.title == "FlowCore"
    assert app.version == __version__
