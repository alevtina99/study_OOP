from enum import Enum

from .exceptions import InvalidOperationError


class AccountStatus(Enum):
    """Available account statuses"""

    ACTIVE = "active"
    FROZEN = "frozen"
    CLOSED = "closed"

class Currency(Enum):
    """Available currencies"""

    RUB = "RUB"
    USD = "USD"
    EUR = "EUR"
    KZT = "KZT"
    CNY = "CNY"

class InvestmentType(Enum):
    """Available investment types"""

    STOCKS = "STOCKS"
    BONDS = "BONDS"
    ETF = "ETF"


_INVESTMENT_ALIASES = {
    "STOCK": InvestmentType.STOCKS,
    "STOCKS": InvestmentType.STOCKS,
    "BOND": InvestmentType.BONDS,
    "BONDS": InvestmentType.BONDS,
    "ETF": InvestmentType.ETF,
}

class ClientStatus(Enum):
    """Available client statuses"""

    ACTIVE = "active"
    SLEEPING = "sleeping"
    GONE = "gone"

class TransactionType(Enum):
    TRANSFER = "transfer"
    EXTERNAL_OUT = "external_out"
    EXTERNAL_IN = "external_in"


class TransactionStatus(Enum):
    PENDING = "pending"
    DEFERRED = "deferred"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

class AuditLevel(Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"

class RiskLevel(Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

def parse_account_status(value):
    if isinstance(value, AccountStatus):
        return value
    try:
        return AccountStatus(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(item.value for item in AccountStatus)
        raise InvalidOperationError(
            f"Unknown account status: {value!r}. Expected: {allowed}."
        ) from None

def parse_currency(value):
    if isinstance(value, Currency):
        return value
    try:
        return Currency(str(value).strip().upper())
    except ValueError:
        allowed = ", ".join(item.value for item in Currency)
        raise InvalidOperationError(
            f"Unsupported currency: {value!r}. Expected: {allowed}."
        ) from None

def parse_investment_type(value):
    if isinstance(value, InvestmentType):
        return value
    key = str(value).strip().upper()
    try:
        return _INVESTMENT_ALIASES[key]
    except KeyError:
        allowed = ", ".join(item.value for item in InvestmentType)
        raise InvalidOperationError(
            f"Unsupported investment type: {value!r}. Expected: {allowed}."
        ) from None

def parse_client_status(value):
    if isinstance(value, ClientStatus):
        return value
    try:
        return ClientStatus(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(item.value for item in ClientStatus)
        raise InvalidOperationError(
            f"Unknown client status: {value!r}. Expected: {allowed}."
        ) from None

def parse_audit_level(value):
    if isinstance(value, AuditLevel):
        return value
    try:
        return AuditLevel(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(item.value for item in AuditLevel)
        raise InvalidOperationError(
            f"Unknown audit level: {value!r}. Expected: {allowed}."
        ) from None

def parse_risk_level(value):
    if isinstance(value, RiskLevel):
        return value
    try:
        return RiskLevel(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(item.value for item in RiskLevel)
        raise InvalidOperationError(
            f"Unknown risk level: {value!r}. Expected: {allowed}."
        ) from None

def parse_transaction_type(value):
    if isinstance(value, TransactionType):
        return value
    try:
        return TransactionType(str(value).strip().lower())
    except ValueError:
        allowed = ", ".join(item.value for item in TransactionType)
        raise InvalidOperationError(
            f"Unknown transaction type: {value!r}. Expected: {allowed}."
        ) from None