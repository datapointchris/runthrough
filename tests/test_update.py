"""`runthrough update` and the update notice share one pyselfupdate config."""

from pyselfupdate import Config
from typer.testing import CliRunner

from runthrough import cli

runner = CliRunner()


def test_update_check_flag_reports_without_installing(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, 'run_update', lambda config, **kwargs: calls.append(kwargs))

    result = runner.invoke(cli.app, ['update', '--check'])

    assert result.exit_code == 0
    assert calls == [{'check_only': True}]


def test_update_does_not_also_print_the_update_notice(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, 'run_update', lambda config, **kwargs: None)
    notices: list[Config] = []
    monkeypatch.setattr(cli, 'notify', notices.append)

    runner.invoke(cli.app, ['update'])
    runner.invoke(cli.app, ['library', '--library', str(tmp_path)])

    assert notices == [cli.UPDATE_CONFIG]
