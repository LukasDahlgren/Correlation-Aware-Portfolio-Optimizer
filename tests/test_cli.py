"""Smoke checks for the installed Python entry point."""

from importlib.metadata import version
from pathlib import Path
from unittest.mock import Mock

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
    assert "invalid choice" in capsys.readouterr().err


def test_download_command_passes_explicit_request(monkeypatch, tmp_path, capsys):
    downloader = Mock()
    monkeypatch.setattr(
        "portfolio_lab.commands.download.download_yahoo_snapshot", downloader
    )
    output = tmp_path / "prices"

    result = main(
        [
            "download",
            "--tickers",
            "AAA",
            "BBB",
            "--start",
            "2024-01-01",
            "--end",
            "2024-02-01",
            "--currency",
            "USD",
            "--calendar",
            "XNYS",
            "--output",
            str(output),
        ]
    )

    assert result == 0
    arguments = downloader.call_args.args
    assert arguments[0] == ["AAA", "BBB"]
    assert arguments[1].isoformat() == "2024-01-01"
    assert arguments[2].isoformat() == "2024-02-01"
    assert arguments[3] == output
    assert downloader.call_args.kwargs == {"currency": "USD", "calendar": "XNYS"}
    assert str(output) in capsys.readouterr().out


def test_download_failure_exits_without_success_message(monkeypatch, capsys):
    downloader = Mock(side_effect=ValueError("AAA: missing adjusted prices"))
    monkeypatch.setattr(
        "portfolio_lab.commands.download.download_yahoo_snapshot", downloader
    )

    with pytest.raises(SystemExit) as exc:
        main(
            [
                "download",
                "--tickers",
                "AAA",
                "--start",
                "2024-01-01",
                "--end",
                "2024-02-01",
                "--currency",
                "USD",
                "--calendar",
                "XNYS",
            ]
        )

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert "Download failed: AAA: missing adjusted prices" in captured.err
    assert not captured.out
    assert downloader.call_args.args[3].parent == Path("data/yahoo")


def test_no_command_shows_help_without_downloading(monkeypatch, capsys):
    downloader = Mock()
    monkeypatch.setattr(
        "portfolio_lab.commands.download.download_yahoo_snapshot", downloader
    )

    assert main([]) == 0

    assert "usage: portfolio-lab" in capsys.readouterr().out
    downloader.assert_not_called()


def test_download_help_shows_command_arguments(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["download", "--help"])

    assert exc.value.code == 0
    help_text = capsys.readouterr().out
    assert "usage: portfolio-lab download" in help_text
    assert "--tickers" in help_text
    assert "--currency" in help_text


def test_missing_download_arguments_are_rejected(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["download", "--tickers", "AAA"])

    assert exc.value.code == 2
    assert "required" in capsys.readouterr().err
