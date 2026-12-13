import json

from bank.demo import BankSimulation
from bank.reports import ReportBuilder


def test_simulation_covers_required_volume_and_log():
    simulation = BankSimulation().build().run()
    assert 5 <= len(simulation.clients) <= 10
    assert 10 <= len(simulation.accounts) <= 15
    assert 30 <= len(simulation.transactions) <= 50
    statistics = simulation.transaction_statistics()
    assert statistics["failed"] > 0
    assert statistics["suspicious"] > 0
    stages = {event["stage"] for event in simulation.log}
    assert {"queued", "executed", "rejected"} <= stages
    assert len(simulation.top_clients()) == 3
    assert simulation.client_accounts(simulation.clients[0].client_id)
    assert simulation.history(simulation.clients[0].client_id)
    assert "RUB" in simulation.total_balance()


def test_reports_are_exported_and_charts_are_saved(tmp_path):
    simulation = BankSimulation().build().run()
    builder = ReportBuilder(simulation, tmp_path)
    bank_report = builder.bank_report()
    client_report = builder.client_report(simulation.clients[0].client_id)
    risk_report = builder.risk_report()
    assert "Отчёт по банку" in builder.format_text(bank_report)
    assert client_report["rows"]
    assert risk_report["summary"]["suspicious"] > 0

    json_path = builder.export_to_json(bank_report, tmp_path / "bank.json")
    csv_path = builder.export_to_csv(risk_report, tmp_path / "risk.csv")
    charts = builder.save_charts(tmp_path / "charts")

    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["summary"]["transactions"] == len(simulation.transactions)
    assert "suspicious" in csv_path.read_text(encoding="utf-8")
    assert len(charts) == 3
    assert all(path.exists() and path.stat().st_size > 0 for path in charts)
