from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_EVEN, ROUND_UP
import uuid

from .accounts import PremiumAccount
from .audit import audit_risk
from .enums import RiskLevel, TransactionStatus, TransactionType, parse_currency, parse_transaction_type
from .exceptions import (
    AccountClosedError,
    AccountFrozenError,
    BankingError,
    ClientLockedError,
    InsufficientFundsError,
    InvalidOperationError,
    NightOperationError,
)

MONEY = Decimal("0.01")
RUB_PER_UNIT = {
    "RUB": Decimal("1"),
    "USD": Decimal("100"),
    "EUR": Decimal("110"),
    "KZT": Decimal("0.20"),
    "CNY": Decimal("13"),
}
NON_RETRYABLE = (AccountFrozenError, AccountClosedError, ClientLockedError, InvalidOperationError)
_BANK_DEFAULT = object()

def _quantize(value, rounding):
    try:
        return Decimal(str(value)).quantize(MONEY, rounding=rounding)
    except InvalidOperation:
        raise InvalidOperationError("Amount is too large.") from None


def _money(value):
    return _quantize(value, ROUND_HALF_EVEN)


def to_rub(amount, currency):
    return _money(Decimal(str(amount)) * RUB_PER_UNIT[parse_currency(currency).value])


def _positive_int(name, value, minimum=1):
    if isinstance(value, bool):
        raise InvalidOperationError(f"{name} must be an integer of at least {minimum}.")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise InvalidOperationError(f"{name} must be an integer of at least {minimum}.") from None
    try:
        exact = Decimal(str(value)) == Decimal(number)
    except InvalidOperation:
        exact = False
    if number < minimum or not exact:
        raise InvalidOperationError(f"{name} must be at least {minimum}.")
    return number


class Transaction:
    def __init__(
        self,
        amount,
        sender=None,
        receiver=None,
        currency=None,
        transaction_type=TransactionType.TRANSFER,
        priority=0,
        execute_at=None,
        max_attempts=3,
        transaction_id=None,
        created_at=None,
        clock=None,
    ):
        self._clock = clock or datetime.now
        self._type = parse_transaction_type(transaction_type)
        self._amount = self._parse_amount(amount)
        if currency is None:
            currency = getattr(sender, "currency", None) or getattr(receiver, "currency", None) or "RUB"
        self._currency = parse_currency(currency)
        self._fee = Decimal("0.00")
        self._sender = self._account_id(sender)
        self._receiver = self._account_id(receiver)
        self._check_participants()
        self._status = TransactionStatus.PENDING
        self._reason = None
        if transaction_id is not None:
            transaction_id = str(transaction_id)
            if len(transaction_id) != 8 or not transaction_id.isdigit():
                raise InvalidOperationError("Transaction ID must contain exactly 8 digits.")
        self._id = transaction_id or f"{uuid.uuid4().int % 10**8:08d}"
        self._priority = _positive_int("priority", priority, minimum=0)
        self._execute_at = execute_at
        self._attempts = 0
        self._max_attempts = _positive_int("max_attempts", max_attempts)
        now = created_at or self._clock()
        self._created_at = now
        self._updated_at = now
        self._processed_at = None
        if execute_at is not None:
            self._status = TransactionStatus.DEFERRED

    def _parse_amount(self, amount):
        if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)):
            raise InvalidOperationError("Transaction amount must be a positive number.")
        raw = Decimal(str(amount))
        if not raw.is_finite():
            raise InvalidOperationError("Transaction amount must be a finite number.")
        try:
            quantized = raw.quantize(MONEY, rounding=ROUND_HALF_EVEN)
        except InvalidOperation:
            raise InvalidOperationError("Transaction amount is too large.") from None
        if raw != quantized:
            raise InvalidOperationError("Transaction amount cannot have more than 2 decimal places.")
        amount = _money(raw)
        if amount <= 0:
            raise InvalidOperationError("Transaction amount must be positive.")
        return amount

    def _account_id(self, account):
        if account is None:
            return None
        return getattr(account, "account_id", account)

    def _check_participants(self):
        if self._type is TransactionType.TRANSFER and (self._sender is None or self._receiver is None):
            raise InvalidOperationError("Transfer requires a sender and a receiver.")
        if self._type is TransactionType.EXTERNAL_OUT and self._sender is None:
            raise InvalidOperationError("External outgoing transfer requires a sender.")
        if self._type is TransactionType.EXTERNAL_IN and self._receiver is None:
            raise InvalidOperationError("External incoming transfer requires a receiver.")
        if self._sender is not None and self._sender == self._receiver:
            raise InvalidOperationError("Sender and receiver must be different accounts.")

    @property
    def transaction_id(self):
        return self._id

    @property
    def type(self):
        return self._type

    @property
    def amount(self):
        return self._amount

    @property
    def currency(self):
        return self._currency

    @property
    def fee(self):
        return self._fee

    @property
    def sender(self):
        return self._sender

    @property
    def receiver(self):
        return self._receiver

    @property
    def status(self):
        return self._status

    @property
    def reason(self):
        return self._reason

    @property
    def priority(self):
        return self._priority

    @property
    def execute_at(self):
        return self._execute_at

    @property
    def attempts(self):
        return self._attempts

    @property
    def max_attempts(self):
        return self._max_attempts

    @property
    def created_at(self):
        return self._created_at

    @property
    def updated_at(self):
        return self._updated_at

    @property
    def processed_at(self):
        return self._processed_at

    @property
    def is_external(self):
        return self._type is not TransactionType.TRANSFER

    def assign_fee(self, fee, when=None):
        self._fee = _money(fee)
        self._updated_at = when or self._clock()

    def defer(self, when):
        self._ensure_open()
        self._execute_at = when
        self._status = TransactionStatus.DEFERRED
        self._updated_at = self._clock()

    def cancel(self):
        self._ensure_open()
        self._status = TransactionStatus.CANCELLED
        self._reason = "Cancelled."
        self._touch_finished()

    def record_failure(self, reason, when=None):
        self._attempts += 1
        self._reason = reason
        self._updated_at = when or self._clock()
        return self._attempts < self._max_attempts

    def complete(self, when):
        self._status = TransactionStatus.COMPLETED
        self._reason = None
        self._touch_finished(when)

    def fail(self, when):
        self._status = TransactionStatus.FAILED
        self._touch_finished(when)

    def _ensure_open(self):
        if self._status not in (TransactionStatus.PENDING, TransactionStatus.DEFERRED):
            raise InvalidOperationError(f"Transaction is already {self._status.value}.")

    def _touch_finished(self, when=None):
        moment = when or self._clock()
        self._updated_at = moment
        self._processed_at = moment

    def __str__(self):
        return (
            f"Transaction {self._id}: {self._type.value}, "
            f"{self._amount} {self._currency.value}, fee {self._fee}, "
            f"{self._sender} -> {self._receiver}, "
            f"status {self._status.value}, priority {self._priority}"
        )


class TransactionQueue:
    def __init__(self, clock=None):
        self._items = {}
        self._clock = clock or datetime.now

    def add(self, transaction):
        if transaction.transaction_id in self._items:
            raise InvalidOperationError(f"Transaction {transaction.transaction_id!r} is already queued.")
        if transaction.status not in (TransactionStatus.PENDING, TransactionStatus.DEFERRED):
            raise InvalidOperationError("Only a pending transaction can be queued.")
        self._items[transaction.transaction_id] = transaction
        return transaction

    def cancel(self, transaction_id):
        transaction = self.get(transaction_id)
        transaction.cancel()
        return transaction

    def defer(self, transaction_id, when):
        transaction = self.get(transaction_id)
        transaction.defer(when)
        return transaction

    def get(self, transaction_id):
        try:
            return self._items[transaction_id]
        except KeyError:
            raise InvalidOperationError(f"Transaction {transaction_id!r} was not found.") from None

    def ready(self, now):
        items = [
            transaction for transaction in self._items.values()
            if transaction.status in (TransactionStatus.PENDING, TransactionStatus.DEFERRED)
            and (transaction.execute_at is None or transaction.execute_at <= now)
        ]
        items.sort(key=lambda transaction: (-transaction.priority, transaction.created_at, transaction.transaction_id))
        return items

    def __len__(self):
        return len(self._items)

    def __iter__(self):
        return iter(self._items.values())


class TransactionProcessor:
    def __init__(
        self,
        accounts,
        clock=None,
        external_fee_rate="0.01",
        max_attempts=3,
        risk_analyzer=_BANK_DEFAULT,
        audit_log=_BANK_DEFAULT,
    ):
        if isinstance(accounts, dict):
            if risk_analyzer is _BANK_DEFAULT:
                raise InvalidOperationError("Processor without a bank requires an explicit risk_analyzer.")
            self._accounts = accounts
            self._bank = None
            self._clock = clock or datetime.now
        else:
            self._accounts = accounts._accounts
            self._bank = accounts
            self._clock = self._bank._clock
        try:
            self._external_fee_rate = Decimal(str(external_fee_rate))
        except InvalidOperation:
            raise InvalidOperationError("External fee rate must be a number.") from None
        if not self._external_fee_rate.is_finite() or not 0 <= self._external_fee_rate < 1:
            raise InvalidOperationError("External fee rate must be in the range [0, 1).")
        self._max_attempts = _positive_int("max_attempts", max_attempts)
        self._errors = []
        self._processed_ids = []
        self._risk = self._bank_setting(risk_analyzer, "_risk")
        self._audit = self._bank_setting(audit_log, "_audit")

    def _bank_setting(self, value, attribute):
        if value is not _BANK_DEFAULT:
            return value
        if self._bank is None:
            return None
        return getattr(self._bank, attribute)

    @property
    def errors(self):
        return [dict(error) for error in self._errors]

    @property
    def processed_ids(self):
        return list(self._processed_ids)

    def calculate_fee(self, transaction):
        if not transaction.is_external:
            return Decimal("0.00")
        return _quantize(transaction.amount * self._external_fee_rate, ROUND_UP)

    def convert(self, amount, source, target, rounding=ROUND_DOWN):
        source = parse_currency(source)
        target = parse_currency(target)
        if source is target:
            converted = _quantize(amount, rounding)
        else:
            rub_amount = Decimal(str(amount)) * RUB_PER_UNIT[source.value]
            converted = _quantize(rub_amount / RUB_PER_UNIT[target.value], rounding)
        if converted <= 0:
            raise InvalidOperationError("Converted amount is too small for the target currency.")
        return converted

    def process(self, queue):
        finished = []
        for transaction in queue.ready(self._clock()):
            finished.append(self.process_one(transaction))
        return finished

    def process_one(self, transaction):
        if transaction.status not in (TransactionStatus.PENDING, TransactionStatus.DEFERRED):
            return transaction
        if transaction.execute_at is not None and transaction.execute_at > self._clock():
            return transaction
        if self._block_if_dangerous(transaction):
            return transaction
        transaction._max_attempts = min(transaction.max_attempts, self._max_attempts)
        while transaction.attempts < transaction.max_attempts:
            try:
                self._apply(transaction)
            except BankingError as exc:
                can_retry = transaction.record_failure(str(exc), self._clock())
                if isinstance(exc, NON_RETRYABLE):
                    can_retry = False
                self._errors.append({
                    "transaction_id": transaction.transaction_id,
                    "attempt": transaction.attempts,
                    "reason": str(exc),
                    "time": self._clock(),
                })
                if self._audit is not None:
                    self._audit.log(
                        "error",
                        str(exc),
                        client_id=self._client_id(transaction),
                        transaction_id=transaction.transaction_id,
                        time=self._clock(),
                    )
                if isinstance(exc, NightOperationError):
                    account_id = transaction.sender or transaction.receiver
                    self._mark_suspicious(transaction, f"night transfer on account {account_id}")
                if can_retry:
                    continue
                transaction.fail(self._clock())
                self._processed_ids.append(transaction.transaction_id)
                return transaction
            transaction.complete(self._clock())
            self._processed_ids.append(transaction.transaction_id)
            if self._risk is not None:
                self._risk.remember(self._client_id(transaction), transaction.receiver, transaction.created_at)
            return transaction
        transaction.fail(self._clock())
        self._processed_ids.append(transaction.transaction_id)
        return transaction

    def _block_if_dangerous(self, transaction):
        if self._risk is None:
            return False
        client_id = self._client_id(transaction)
        assessment = self._risk.assess(
            client_id,
            to_rub(transaction.amount, transaction.currency),
            transaction.created_at,
            transaction.receiver,
            transaction.transaction_id,
        )
        audit_risk(
            self._audit,
            assessment,
            f"transaction {transaction.transaction_id}: {assessment.summary}",
            transaction.created_at,
        )
        if assessment.level is not RiskLevel.HIGH:
            return False
        transaction.record_failure(assessment.summary, self._clock())
        transaction.fail(self._clock())
        self._processed_ids.append(transaction.transaction_id)
        account_id = transaction.sender or transaction.receiver
        self._mark_suspicious(
            transaction,
            f"blocked transfer on account {account_id}: {assessment.summary}",
        )
        return True

    def _mark_suspicious(self, transaction, reason):
        if self._bank is None:
            return
        client = self._bank._clients.get(self._client_id(transaction))
        if client is not None:
            client.mark_suspicious(reason)

    def _client_id(self, transaction):
        account_id = transaction.sender or transaction.receiver
        account = self._accounts.get(account_id)
        if account is None or not account.client_id:
            return account_id or "unknown"
        return account.client_id

    def _apply(self, transaction):
        fee = self.calculate_fee(transaction)
        transaction.assign_fee(fee, self._clock())
        if self._bank is not None:
            if transaction.type is not TransactionType.EXTERNAL_IN:
                self._bank.ensure_owner_can_operate(self._get_account(transaction.sender))
            if transaction.receiver is not None:
                self._bank.ensure_owner_can_operate(self._get_account(transaction.receiver))
        if transaction.type is TransactionType.EXTERNAL_IN:
            credit = transaction.amount - fee
            if credit <= 0:
                raise InvalidOperationError("Fee is greater than or equal to the incoming amount.")
            self._credit(transaction.receiver, credit, transaction.currency)
            return
        debit = transaction.amount + fee
        if transaction.type is TransactionType.TRANSFER:
            receiver = self._get_account(transaction.receiver)
            receiver._validate_active_status()
        sender = self._get_account(transaction.sender)
        withdrawn = self._debit(transaction.sender, debit, transaction.currency)
        if transaction.type is TransactionType.TRANSFER:
            try:
                self._credit(transaction.receiver, transaction.amount, transaction.currency)
            except BankingError:
                self._refund(sender, withdrawn)
                raise

    def _debit(self, account_id, amount, currency):
        account = self._get_account(account_id)
        debit = self.convert(amount, currency, account.currency, rounding=ROUND_UP)
        if debit <= 0:
            raise InvalidOperationError("Converted debit is too small.")
        if not isinstance(account, PremiumAccount) and account.balance < debit:
            raise InsufficientFundsError(
                "Transfer would make the balance negative.",
                balance=account.balance,
                amount=debit,
            )
        before = account.balance
        account.withdraw(debit)
        return before - account.balance

    def _credit(self, account_id, amount, currency):
        account = self._get_account(account_id)
        credited = self.convert(amount, currency, account.currency, rounding=ROUND_DOWN)
        if credited <= 0:
            raise InvalidOperationError("Converted credit is too small.")
        account.deposit(credited)

    def _refund(self, account, amount):
        # amount is the actual balance delta after withdraw (includes Premium commission);
        # bypasses status checks so a rollback cannot fail
        account._rollback(amount)

    def _get_account(self, account_id):
        try:
            return self._accounts[account_id]
        except KeyError:
            raise InvalidOperationError(f"Account {account_id!r} was not found.") from None
