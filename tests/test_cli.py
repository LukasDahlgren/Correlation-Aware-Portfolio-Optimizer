"""Smoke checks for the installed Python entry point."""

from importlib.metadata import version

import pytest

from portfolio_lab.cli import main


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])

    assert exc.value.code == 0
    assert (
        capsys.readouterr().out.strip() == f"portfolio-lab {version('portfolio-lab')}"
    )


def test_unimplemented_command_is_rejected(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["prepare"])

    assert exc.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err
