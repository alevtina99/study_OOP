from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN
import uuid

from .exceptions import (
    AccountFrozenError,
    AccountClosedError,
    InvalidOperationError,
    InsufficientFundsError,
    NightOperationError,
)
from .enums import AccountStatus, InvestmentType, parse_account_status, parse_currency, parse_investment_type


MONEY = Decimal("0.01")


def _to_decimal(name, value):
    if isinstance(value, bool):
        raise InvalidOperationError(f"{name} must be a number.")
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise InvalidOperationError(f"{name} must be a number.") from None
    if not amount.is_finite():
        raise InvalidOperationError(f"{name} must be a finite number.")
    return amount


def _require_non_negative(name, value, maximum=None):
    amount = _to_decimal(name, value)
    if amount < 0:
        raise InvalidOperationError(f"{name} cannot be negative.")
    if maximum is not None and amount > Decimal(str(maximum)):
        raise InvalidOperationError(f"{name} cannot be greater than {maximum}.")
    return amount


def _quantize_money(name, amount):
    try:
        return amount.quantize(MONEY, rounding=ROUND_HALF_EVEN)
    except InvalidOperation:
        raise InvalidOperationError(f"{name} is too large.") from None


def _require_money(name, value):
    amount = _require_non_negative(name, value)
    if amount != _quantize_money(name, amount):
        raise InvalidOperationError(f"{name} cannot have more than 2 decimal places.")
    return amount


def _require_account_id(account_id):
    value = str(account_id)
    if len(value) != 8 or not value.isdigit():
        raise InvalidOperationError("Account ID must contain exactly 8 digits.")
    return value


class AbstractAccount(ABC):
    def __init__(self, account_id=None, account_holder="", account_status="active"):
        self._id = _require_account_id(account_id) if account_id else self._generate_account_id()
        self._holder = account_holder
        self._balance = Decimal("0.00") # Используем Decimal для точного представления денежных сумм
        self._status = parse_account_status(account_status)
        self._client_id = None
        self._clock = datetime.now

    @property
    def balance(self):
        return self._balance

    @property
    def account_id(self):
        return self._id

    @property
    def holder(self):
        return self._holder

    @property
    def status(self):
        return self._status

    @property
    def client_id(self):
        return self._client_id

    def total_value(self):
        return self._balance

    def freeze(self):
        if self._status is AccountStatus.CLOSED:
            raise AccountClosedError("Closed account cannot be frozen.")
        if self._status is AccountStatus.FROZEN:
            raise InvalidOperationError("Account is already frozen.")
        self._status = AccountStatus.FROZEN

    def unfreeze(self):
        if self._status is not AccountStatus.FROZEN:
            raise InvalidOperationError("Only a frozen account can be unfrozen.")
        self._status = AccountStatus.ACTIVE

    def close(self):
        if self._status is AccountStatus.CLOSED:
            raise AccountClosedError("Account is already closed.")
        if self.total_value() != 0:
            raise InvalidOperationError("Account can be closed only when its total value is zero.")
        self._status = AccountStatus.CLOSED

    def _rollback(self, amount):
        self._balance += Decimal(str(amount))
        return self._balance

    def _generate_account_id(self) -> str:
        return f"{uuid.uuid4().int % 10**8:08d}" # str(uuid.uuid4())[:8] or uuid.uuid4().hex[:8] if characters allowed
    
    @abstractmethod
    def deposit(self, amount):
        pass

    @abstractmethod
    def withdraw(self, amount):
        pass

    @abstractmethod
    def get_account_info(self):
        pass


class BankAccount(AbstractAccount):
    def __init__(self, account_id=None, account_holder="", account_status="active", currency="RUB"):
        super().__init__(account_id, account_holder, account_status)
        self._currency = parse_currency(currency)

    @property
    def currency(self):
        return self._currency

    def __str__(self):
        return (
            f"{type(self).__name__}: "
            f"Account holder: {self._holder}, "
            f"Account ID: *{self._id[-4:]}, "
            f"Status: {self._status.value}, "
            f"Balance: {self._balance} {self._currency.value}")

    def _validate_operating_hours(self):
        if 0 <= self._clock().hour < 5:
            raise NightOperationError()

    def _validate_active_status(self):
        self._validate_operating_hours()
        if self._status == AccountStatus.FROZEN:
            raise AccountFrozenError("Operation cannot be performed on a frozen account.")
        elif self._status == AccountStatus.CLOSED:
            raise AccountClosedError("Operation cannot be performed on a closed account.")

    def _validate_amount(self, amount):
        if isinstance(amount, bool) or not isinstance(amount, (int, float, Decimal)):
            raise InvalidOperationError(f"Amount must be a positive number. Got {type(amount).__name__}.")
        value = _to_decimal("Amount", amount)
        if value <= 0:
            raise InvalidOperationError("Amount must be positive.")
        if value != _quantize_money("Amount", value):
            raise InvalidOperationError("Amount cannot have more than 2 decimal places.")
        return value

    def deposit(self, amount):
        amount = self._validate_amount(amount)
        self._validate_active_status()
        self._balance += amount
        return self._balance

    def withdraw(self, amount):
        amount = self._validate_amount(amount)
        self._validate_active_status()
        if amount > self._balance:
            raise InsufficientFundsError("Insufficient funds for withdrawal.", balance=self._balance, amount=amount)
        self._balance -= amount
        return self._balance

    def get_account_info(self):
        return {
            "account_id": self._id,
            "account_holder": self._holder,
            "client_id": self._client_id,
            "status": self._status,
            "balance": self._balance,
            "currency": self._currency
        }


class SavingsAccount(BankAccount):
    def __init__(
        self,
        account_id=None,
        account_holder="",
        account_status="active",
        interest_rate=0.01,
        min_balance=0,
        currency="RUB",
    ):
        super().__init__(account_id, account_holder, account_status, currency=currency)
        self._min_balance = _require_money("min_balance", min_balance)
        self._interest_rate = _require_non_negative("interest_rate", interest_rate, maximum=1)
        self._last_interest_month = None

    def __str__(self):
        return (
            super().__str__() + ", "
            f"Interest Rate: {self._interest_rate * 100}%, "
            f"Minimum Balance: {self._min_balance} {self._currency.value}")

    def apply_monthly_interest(self):
        self._validate_active_status()
        now = self._clock()
        month = (now.year, now.month)
        if month == self._last_interest_month:
            raise InvalidOperationError("Interest has already been applied this month.")
        interest = _quantize_money("Interest", self._balance * self._interest_rate)
        if interest <= 0:
            return Decimal("0.00")
        self._balance += interest
        self._last_interest_month = month
        return interest

    def withdraw(self, amount):
        amount = self._validate_amount(amount)
        self._validate_active_status()
        if (self._balance - amount) < self._min_balance:
            raise InsufficientFundsError("Withdrawal would breach minimum balance requirement.",
                                            balance=self._balance, amount=amount, min_balance=self._min_balance)
        self._balance -= amount
        return self._balance

    def get_account_info(self):
        info = super().get_account_info()
        info.update({
            "interest_rate": self._interest_rate,
            "min_balance": self._min_balance
        })
        return info


class PremiumAccount(BankAccount):
    def __init__(
        self,
        account_id=None,
        account_holder="",
        account_status="active",
        overdraft_limit=1000,
        commission_fixed=0.01,
        currency="RUB",
    ):
        super().__init__(account_id, account_holder, account_status, currency=currency)
        self._overdraft_limit = _require_money("overdraft_limit", overdraft_limit)
        self._commission_fixed = _require_money("commission_fixed", commission_fixed)

    @property
    def commission_fixed(self):
        return self._commission_fixed

    def __str__(self):
        return (
            super().__str__() + ", "
            f"Overdraft Limit: {self._overdraft_limit} {self._currency.value}, "
            f"Commission Fixed: {self._commission_fixed} {self._currency.value}")

    def withdraw(self, amount):
        amount = self._validate_amount(amount)
        self._validate_active_status()
        total = amount + self._commission_fixed
        if (self._balance - total) < -self._overdraft_limit:
            raise InsufficientFundsError("Withdrawal would exceed overdraft limit.",
                                            balance=self._balance, amount=total, overdraft_limit=-self._overdraft_limit)
        self._balance -= total
        return self._balance

    def get_account_info(self):
        info = super().get_account_info()
        info.update({
            "overdraft_limit": self._overdraft_limit,
            "commission_fixed": self._commission_fixed
        })
        return info


class AmountMap(dict):
    def __str__(self):
        parts = (
            f"{key.value if isinstance(key, InvestmentType) else key}: {Decimal(value):.2f}"
            for key, value in self.items()
        )
        return "{" + ", ".join(parts) + "}"

    __repr__ = __str__


class InvestmentAccount(BankAccount):
    def __init__(self, account_id=None, account_holder="", account_status="active", currency="RUB"):
        super().__init__(account_id, account_holder, account_status, currency=currency)
        self._portfolio = AmountMap({
            InvestmentType.STOCKS: Decimal("0.00"),
            InvestmentType.BONDS: Decimal("0.00"),
            InvestmentType.ETF: Decimal("0.00"),
        })

    def __str__(self):
        return (
            super().__str__() + ", " +
            f"Portfolio: {self._portfolio}")

    def buy_funds(self, investment_type, amount):
        investment_type = parse_investment_type(investment_type)
        amount = self._validate_amount(amount)
        self._validate_active_status()
        if amount > self._balance:
            raise InsufficientFundsError("Not enough balance to buy.", balance=self._balance, amount=amount)
        self._portfolio[investment_type] += amount
        self._balance -= amount
        return self._balance

    def sell_funds(self, investment_type, amount):
        investment_type = parse_investment_type(investment_type)
        amount = self._validate_amount(amount)
        self._validate_active_status()
        if self._portfolio[investment_type] < amount:
            raise InsufficientFundsError("Not enough funds to sell.", amount=amount)
        self._portfolio[investment_type] -= amount
        self._balance += amount
        return self._balance

    def withdraw(self, amount):
        amount = self._validate_amount(amount)
        self._validate_active_status()
        if amount > self._balance:
            raise InsufficientFundsError("Insufficient funds for withdrawal.", balance=self._balance, amount=amount)
        self._balance -= amount
        return self._balance

    def project_yearly_growth(self, growth_rates):
        self._validate_active_status()
        growth_rates = {
            parse_investment_type(key): _require_non_negative("growth_rate", value)
            for key, value in growth_rates.items()
        }
        projected_growth = AmountMap()
        for investment_type, amount in self._portfolio.items():
            if investment_type not in growth_rates:
                raise InvalidOperationError(f"Growth rate for {investment_type} not provided.")
            growth_rate = growth_rates[investment_type]
            projected_growth[investment_type] = amount * growth_rate
        return projected_growth

    def total_value(self):
        invested = sum(self._portfolio.values(), Decimal("0.00"))
        return self._balance + invested

    def get_account_info(self):
        info = super().get_account_info()
        info.update({
            "portfolio": AmountMap(self._portfolio)
        })
        return info
