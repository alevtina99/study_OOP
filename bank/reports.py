import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


class ReportBuilder:
    def __init__(self, simulation, output_dir):
        self.simulation = simulation
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def client_report(self, client_id):
        client = self.simulation.bank._get_client(client_id)
        accounts = self.simulation.client_accounts(client_id)
        history = self.simulation.history(client_id)
        return {
            "title": f"Отчёт по клиенту {client.fio}",
            "summary": {
                "client_id": client.client_id,
                "fio": client.fio,
                "accounts": len(accounts),
                "operations": len(history),
                "balance": str(self.simulation.bank.get_total_balance(client_id)),
                "suspicious_actions": len(client.suspicious_actions),
            },
            "rows": [self._transaction_row(transaction) for transaction in history],
        }

    def bank_report(self):
        statistics = self.simulation.transaction_statistics()
        return {
            "title": "Отчёт по банку",
            "summary": {
                "clients": len(self.simulation.clients),
                "accounts": len(self.simulation.accounts),
                "transactions": statistics["total"],
                "completed_amount_rub": str(statistics["completed_amount_rub"]),
                "failed": statistics["failed"],
                "total_balance": str(self.simulation.total_balance()),
            },
            "rows": [self._transaction_row(transaction) for transaction in self.simulation.transactions],
        }

    def risk_report(self):
        suspicious = self.simulation.suspicious_transactions()
        audit_stats = self.simulation.audit_log.error_statistics()
        assessments = self.simulation.risk_analyzer.suspicious_operations()
        profiles = []
        for client in self.simulation.clients:
            profile = self.simulation.risk_analyzer.client_risk_profile(client.client_id)
            if profile["operations"]:
                profiles.append(profile)
        return {
            "title": "Отчёт по рискам",
            "summary": {
                "suspicious": len(assessments),
                "failed": self.simulation.transaction_statistics()["failed"],
                "audit_errors": audit_stats["errors"],
                "audit_critical": audit_stats["critical"],
                "client_profiles": len(profiles),
            },
            "rows": [self._transaction_row(transaction) for transaction in suspicious],
            "assessments": [
                {
                    "transaction_id": item.transaction_id or "",
                    "client_id": item.client_id,
                    "level": item.level.value,
                    "signals": ", ".join(item.signals),
                    "amount_rub": str(item.amount),
                }
                for item in assessments
            ],
            "profiles": profiles,
        }

    def format_text(self, report):
        lines = [report["title"], ""]
        for key, value in report["summary"].items():
            lines.append(f"{key}: {value}")
        lines.append("")
        lines.append(f"rows: {len(report['rows'])}")
        for row in report["rows"][:10]:
            currency = row.get("currency", "")
            fee = row.get("fee", "")
            lines.append(
                f"{row['transaction_id']} {row['status']} {row['amount']} {currency} fee {fee} {row['type']}"
            )
        return "\n".join(lines)

    def export_to_json(self, report, path=None):
        path = Path(path) if path is not None else self.output_dir / "report.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def export_to_csv(self, report, path=None):
        path = Path(path) if path is not None else self.output_dir / "report.csv"
        with path.open("w", newline="", encoding="utf-8") as storage:
            writer = csv.writer(storage)
            writer.writerow(["field", "value"])
            for key, value in report["summary"].items():
                writer.writerow([key, value])
            rows = report["rows"]
            if rows:
                writer.writerow([])
                headers = list(rows[0].keys())
                writer.writerow(headers)
                for row in rows:
                    writer.writerow([row[header] for header in headers])
        return path

    def save_charts(self, directory=None):
        directory = Path(directory) if directory is not None else self.output_dir
        directory.mkdir(parents=True, exist_ok=True)
        return [
            self._pie_statuses(directory / "status_pie.png"),
            self._bar_clients(directory / "clients_bar.png"),
            self._line_balance(directory / "balance_line.png"),
        ]

    def _pie_statuses(self, path):
        statistics = self.simulation.transaction_statistics()["by_status"]
        labels = list(statistics)
        sizes = list(statistics.values())
        figure, axis = plt.subplots()
        axis.pie(sizes, labels=labels, autopct="%1.0f%%")
        axis.set_title("Статусы транзакций")
        figure.savefig(path, bbox_inches="tight")
        plt.close(figure)
        return path

    def _bar_clients(self, path):
        ranking = self.simulation.top_clients(limit=len(self.simulation.clients))
        names = [item["fio"].split()[0] for item in ranking]
        values = [float(item["total"]) for item in ranking]
        figure, axis = plt.subplots()
        axis.bar(names, values)
        axis.set_title("Баланс клиентов")
        axis.tick_params(axis="x", rotation=30)
        figure.savefig(path, bbox_inches="tight")
        plt.close(figure)
        return path

    def _line_balance(self, path):
        history = self.simulation.balance_history
        figure, axis = plt.subplots()
        axis.plot(range(len(history)), [float(point["balance"]) for point in history])
        axis.set_title("Движение общего баланса")
        axis.set_xlabel("Шаг")
        axis.set_ylabel("RUB")
        figure.savefig(path, bbox_inches="tight")
        plt.close(figure)
        return path

    def _transaction_row(self, transaction):
        return {
            "transaction_id": transaction.transaction_id,
            "type": transaction.type.value,
            "status": transaction.status.value,
            "amount": str(transaction.amount),
            "currency": transaction.currency.value,
            "fee": str(transaction.fee),
            "sender": transaction.sender or "",
            "receiver": transaction.receiver or "",
            "suspicious": self.simulation.is_suspicious(transaction),
            "reason": transaction.reason or "",
        }
