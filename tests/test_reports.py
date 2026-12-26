from datetime import datetime
import json

import pytest

from bank.audit import AuditLog, RiskAnalyzer
from bank.bank import Bank
from bank.demo import BankSimulation
from bank.enums import TransactionStatus
from bank.exceptions import RiskBlockedError
from bank.reports import ReportBuilder

DAY = datetime(2026, 11, 26, 15, 0)
NIGHT = datetime(2026, 11, 26, 3, 0)


class NightWithdrawalSimulation:
    def __init__(self):
        self.audit_log = AuditLog()
        self.risk_analyzer = RiskAnalyzer()
        self.bank = Bank(clock=lambda: DAY, audit_log=self.audit_log, risk_analyzer=self.risk_analyzer)
        self.clients = []
        self.transactions = []

    def block_night_withdrawal(self):
        anna = self.bank.add_client("Anna Ivanova", "2000-01-01", {"phone": "+7999"}, "secret", client_id="c01")
        self.clients.append(anna)
        account = self.bank.open_account(anna.client_id)
        self.bank.deposit(account.account_id, 100)
        self.bank._clock = lambda: NIGHT
        with pytest.raises(RiskBlockedError):
            self.bank.withdraw(account.account_id, 10)
        return anna

    def suspicious_transactions(self):
        return []

    def is_suspicious(self, transaction):
        return False

    def transaction_statistics(self):
        return {"failed": 0}


def test_simulation_covers_required_volume_and_log():
    simulation = BankSimulation().build().run()
    assert 5 <= len(simulation.clients) <= 10
    assert 10 <= len(simulation.accounts) <= 15
    assert 30 <= len(simulation.transactions) <= 50
    statistics = simulation.transaction_statistics()
    assert statistics["failed"] > 0
    assert statistics["suspicious"] > 0
    assert simulation.audit_log is simulation.bank._audit
    assert simulation.risk_analyzer is simulation.processor._risk
    night = [item for item in simulation.transactions if item.transaction_id in {"00000035", "00000036"}]
    assert night and all(item.status is TransactionStatus.FAILED for item in night)
    stages = {event["stage"] for event in simulation.log}
    assert {"queued", "executed", "rejected"} <= stages
    assert len(simulation.top_clients()) == 3
    assert simulation.client_accounts(simulation.clients[0].client_id)
    assert simulation.history(simulation.clients[0].client_id)
    assert "RUB" in simulation.total_balance()
    assert simulation.balance_history[-1]["balance"] == simulation.total_balance_rub()
    assert "completed_amount_rub" in statistics


def test_reports_are_exported_and_charts_are_saved(tmp_path):
    simulation = BankSimulation().build().run()
    builder = ReportBuilder(simulation, tmp_path)
    bank_report = builder.bank_report()
    client_report = builder.client_report(simulation.clients[0].client_id)
    risk_report = builder.risk_report()
    assert "Отчёт по банку" in builder.format_text(bank_report)
    assert client_report["rows"]
    assert "currency" in bank_report["rows"][0]
    assert "fee" in bank_report["rows"][0]
    assert "completed_amount_rub" in bank_report["summary"]
    assert risk_report["summary"]["suspicious"] > 0
    assert "amount_rub" in risk_report["assessments"][0]
    assert "audit_critical" in risk_report["summary"]
    assert risk_report["assessments"]
    assert "large_or_night" not in risk_report["summary"]

    json_path = builder.export_to_json(bank_report, tmp_path / "bank.json")
    csv_path = builder.export_to_csv(risk_report, tmp_path / "risk.csv")
    charts = builder.save_charts(tmp_path / "charts")

    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["summary"]["transactions"] == len(simulation.transactions)
    assert "suspicious" in csv_path.read_text(encoding="utf-8")
    assert len(charts) == 3
    assert all(path.exists() and path.stat().st_size > 0 for path in charts)


def test_risk_text_and_csv_include_night_withdrawal_details(tmp_path):
    simulation = NightWithdrawalSimulation()
    anna = simulation.block_night_withdrawal()
    builder = ReportBuilder(simulation, tmp_path)
    report = builder.risk_report()
    assert report["summary"]["suspicious"] == 1
    assert report["assessments"][0]["client_id"] == anna.client_id
    assert "night operation" in report["assessments"][0]["signals"]
    assert report["profiles"][0]["client_id"] == anna.client_id

    text = builder.format_text(report)
    csv_text = builder.export_to_csv(report, tmp_path / "risk.csv").read_text(encoding="utf-8")
    json_text = builder.export_to_json(report, tmp_path / "risk.json").read_text(encoding="utf-8")
    for exported in (text, csv_text, json_text):
        assert anna.client_id in exported
        assert "night operation" in exported
        assert "high" in exported
        assert "assessments" in exported or "client_id=" in exported
        assert "profiles" in exported or "highest_risk" in exported
