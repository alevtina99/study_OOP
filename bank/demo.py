from datetime import datetime, timedelta
from decimal import Decimal

from .audit import AuditLog, RiskAnalyzer
from .bank import Bank
from .enums import RiskLevel
from .transactions import (
    Transaction,
    TransactionProcessor,
    TransactionQueue,
    TransactionStatus,
    TransactionType,
    to_rub,
)

DAY = datetime(2026, 11, 26, 15, 0)
NIGHT = datetime(2026, 11, 26, 2, 0)

CLIENTS = (
    ("c01", "Anna Ivanova", "1990-01-15", {"phone": "+79000000001"}),
    ("c02", "Boris Petrov", "1988-05-05", {"phone": "+79000000002"}),
    ("c03", "Clara Sokolova", "1995-03-03", {"email": "clara@example.com"}),
    ("c04", "Dmitry Volkov", "1985-07-07", {"phone": "+79000000004"}),
    ("c05", "Eva Morozova", "1992-11-11", {"email": "eva@example.com"}),
    ("c06", "Fedor Kuznetsov", "1982-02-02", {"phone": "+79000000006"}),
    ("c07", "Galina Pavlova", "1998-08-08", {"phone": "+79000000007"}),
    ("c08", "Igor Smirnov", "1979-12-12", {"email": "igor@example.com"}),
)

ACCOUNT_PLAN = (
    ("c01", "savings", {"min_balance": "0"}),
    ("c01", "bank", {}),
    ("c02", "premium", {"commission_fixed": "0", "overdraft_limit": "5000"}),
    ("c02", "bank", {}),
    ("c03", "investment", {}),
    ("c03", "bank", {}),
    ("c04", "savings", {"min_balance": "0"}),
    ("c05", "bank", {}),
    ("c05", "premium", {"commission_fixed": "0", "overdraft_limit": "2000"}),
    ("c06", "bank", {}),
    ("c07", "savings", {"min_balance": "0"}),
    ("c07", "investment", {}),
    ("c08", "bank", {}),
)

FUNDING = {
    ("c01", 0): 40000,
    ("c01", 1): 30000,
    ("c02", 0): 20000,
    ("c02", 1): 150000,
    ("c03", 0): 25000,
    ("c03", 1): 20000,
    ("c04", 0): 20000,
    ("c05", 0): 35000,
    ("c05", 1): 15000,
    ("c06", 0): 45000,
    ("c07", 0): 18000,
    ("c07", 1): 1000,
    ("c08", 0): 28000,
}


class BankSimulation:
    def __init__(self):
        self.moment = DAY
        self.audit_log = AuditLog()
        self.risk_analyzer = RiskAnalyzer(large_amount="100000", frequent_limit=3)
        self.bank = Bank(
            clock=lambda: self.moment,
            audit_log=self.audit_log,
            risk_analyzer=self.risk_analyzer,
        )
        self.clients = []
        self.accounts = []
        self.accounts_by_client = {}
        self.transactions = []
        self.log = []
        self.balance_history = []
        self.queue = TransactionQueue(clock=lambda: self.moment)
        self.processor = TransactionProcessor(
            self.bank,
            clock=lambda: self.moment,
            max_attempts=1,
            risk_analyzer=self.risk_analyzer,
            audit_log=self.audit_log,
        )

    def build(self):
        for client_id, fio, birth_date, contacts in CLIENTS:
            client = self.bank.add_client(fio, birth_date, contacts, "secret", client_id=client_id)
            self.clients.append(client)
            self.accounts_by_client[client_id] = []
        for client_id, account_type, options in ACCOUNT_PLAN:
            account = self.bank.open_account(client_id, account_type, **options)
            self.accounts.append(account)
            self.accounts_by_client[client_id].append(account)
        for (client_id, index), amount in FUNDING.items():
            account = self.accounts_by_client[client_id][index]
            self.bank.deposit(account.account_id, amount)
        frozen = self.accounts_by_client["c07"][1]
        self.bank.freeze_account(frozen.account_id)
        self._record_balance("after funding")
        self.transactions = self._build_transactions(frozen)
        return self

    def run(self):
        for transaction in self.transactions:
            self.queue.add(transaction)
            self._record("queued", transaction, "added to queue")
        for transaction in self.processor.process(self.queue):
            if transaction.status is TransactionStatus.COMPLETED:
                self._record("executed", transaction, f"amount {transaction.amount}")
                self._record_balance(transaction.transaction_id)
            else:
                self._record("rejected", transaction, transaction.reason or transaction.status.value)
        self._show_night_rejection()
        return self

    def client_accounts(self, client_id):
        return self.bank.search_accounts(client_id=client_id)

    def history(self, client_id):
        account_ids = set(self.bank._get_client(client_id).account_ids)
        return [
            transaction for transaction in self.transactions
            if transaction.sender in account_ids or transaction.receiver in account_ids
        ]

    def suspicious_transactions(self):
        ids = {
            item.transaction_id
            for item in self.risk_analyzer.suspicious_operations()
            if item.transaction_id
        }
        return [transaction for transaction in self.transactions if transaction.transaction_id in ids]

    def is_suspicious(self, transaction):
        return any(
            item.transaction_id == transaction.transaction_id and item.level is not RiskLevel.LOW
            for item in self.risk_analyzer.suspicious_operations()
        )

    def top_clients(self, limit=3):
        return self.bank.get_clients_ranking()[:limit]

    def transaction_statistics(self):
        by_status = {}
        by_type = {}
        completed_amount_rub = Decimal("0.00")
        for transaction in self.transactions:
            by_status[transaction.status.value] = by_status.get(transaction.status.value, 0) + 1
            by_type[transaction.type.value] = by_type.get(transaction.type.value, 0) + 1
            if transaction.status is TransactionStatus.COMPLETED:
                completed_amount_rub += to_rub(transaction.amount, transaction.currency)
        return {
            "total": len(self.transactions),
            "by_status": by_status,
            "by_type": by_type,
            "completed_amount_rub": completed_amount_rub,
            "failed": by_status.get("failed", 0),
            "suspicious": len(self.suspicious_transactions()),
        }

    def total_balance(self):
        totals = {}
        for client in self.clients:
            for currency, amount in self.bank.get_total_balance(client.client_id).items():
                totals[currency] = totals.get(currency, Decimal("0.00")) + amount
        return totals

    def total_balance_rub(self):
        return sum(
            (to_rub(amount, currency) for currency, amount in self.total_balance().items()),
            Decimal("0.00"),
        )

    def render_log(self):
        return "\n".join(
            f"{event['stage']}: {event['transaction_id']} — {event['detail']}"
            for event in self.log
        )

    def _build_transactions(self, frozen):
        liquid = [account for account in self.accounts if account is not frozen]
        rich = self.accounts_by_client["c02"][1]
        poor = self.accounts_by_client["c04"][0]
        anna = self.accounts_by_client["c01"][0]
        clara = self.accounts_by_client["c03"][0]
        igor = self.accounts_by_client["c08"][0]
        eva = self.accounts_by_client["c05"][0]
        planned = []
        for index in range(24):
            sender = liquid[index % len(liquid)]
            receiver = liquid[(index + 3) % len(liquid)]
            if receiver is sender:
                receiver = liquid[(index + 4) % len(liquid)]
            planned.append((800 + (index % 5) * 100, sender, receiver, TransactionType.TRANSFER, DAY))
        planned.extend((500000, poor, anna, TransactionType.TRANSFER, DAY) for _ in range(4))
        planned.extend((100, frozen, rich, TransactionType.TRANSFER, DAY) for _ in range(2))
        planned.extend((100, anna, "00000000", TransactionType.TRANSFER, DAY) for _ in range(2))
        planned.extend((60000, rich, anna, TransactionType.TRANSFER, DAY) for _ in range(2))
        planned.append((500, anna, clara, TransactionType.TRANSFER, NIGHT))
        planned.append((700, anna, eva, TransactionType.TRANSFER, NIGHT))
        planned.extend((700, igor, None, TransactionType.EXTERNAL_OUT, DAY) for _ in range(2))
        planned.extend((900, None, eva, TransactionType.EXTERNAL_IN, DAY) for _ in range(2))
        transactions = []
        for number, (amount, sender, receiver, transaction_type, created_at) in enumerate(planned, start=1):
            transactions.append(Transaction(
                amount,
                sender,
                receiver,
                transaction_type=transaction_type,
                created_at=created_at + timedelta(seconds=number),
                transaction_id=f"{number:08d}",
                clock=lambda: self.moment,
            ))
        return transactions

    def _show_night_rejection(self):
        account = self.accounts_by_client["c06"][0]
        self.moment = NIGHT
        try:
            self.bank.withdraw(account.account_id, 10)
        except Exception as exc:
            self.log.append({
                "stage": "rejected",
                "transaction_id": account.account_id,
                "detail": f"night withdrawal — {exc}",
            })
        self.moment = DAY

    def _record(self, stage, transaction, detail):
        self.log.append({
            "stage": stage,
            "transaction_id": transaction.transaction_id,
            "detail": detail,
        })

    def _record_balance(self, label):
        self.balance_history.append({
            "label": str(label),
            "balance": self.total_balance_rub(),
        })
