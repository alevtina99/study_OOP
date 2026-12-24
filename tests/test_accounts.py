from datetime import datetime
from decimal import Decimal

import pytest

from bank.accounts import BankAccount, InvestmentAccount, PremiumAccount, SavingsAccount
from bank.enums import InvestmentType
from bank.exceptions import AccountFrozenError, InsufficientFundsError, InvalidOperationError

DAY = datetime(2026, 11, 26, 15, 0)


def at_day(account):
    account._clock = lambda: DAY
    return account


def test_deposit_and_withdraw():
    account = at_day(BankAccount("12345678", "John Doe"))
    assert account.deposit(200) == Decimal("200.00")
    assert account.withdraw(100) == Decimal("100.00")


def test_frozen_account_rejects_deposit():
    account = at_day(BankAccount("12345678", "Jane Smith", account_status="frozen"))
    with pytest.raises(AccountFrozenError):
        account.deposit(100)


def test_invalid_amount():
    account = at_day(BankAccount("12345678", "John Doe"))
    with pytest.raises(InvalidOperationError):
        account.deposit(0)
    with pytest.raises(InvalidOperationError):
        account.deposit(True)


def test_insufficient_funds():
    account = at_day(BankAccount("12345678", "John Doe"))
    account.deposit(50)
    with pytest.raises(InsufficientFundsError):
        account.withdraw(100)


def test_default_currency_is_rub():
    account = BankAccount("12345678", "John Doe")
    assert account.currency.value == "RUB"


def test_account_accepts_currency():
    usd = BankAccount("12345678", "John Doe", currency="USD")
    eur = SavingsAccount("10000001", "Anna", currency="EUR")
    assert usd.currency.value == "USD"
    assert eur.currency.value == "EUR"


def test_negative_commission_and_limits_are_rejected():
    with pytest.raises(InvalidOperationError):
        PremiumAccount("20000001", "Boris", commission_fixed=-10)
    with pytest.raises(InvalidOperationError):
        PremiumAccount("20000001", "Boris", overdraft_limit=-1)
    with pytest.raises(InvalidOperationError):
        SavingsAccount("10000001", "Anna", min_balance=-5)
    with pytest.raises(InvalidOperationError):
        SavingsAccount("10000001", "Anna", interest_rate=-0.01)


def test_savings_interest_and_minimum_balance():
    account = at_day(SavingsAccount("10000001", "Anna", interest_rate="0.01", min_balance="40"))
    account.deposit(100)
    assert account.apply_monthly_interest() == Decimal("1.00")
    assert account.balance == Decimal("101.00")
    account.withdraw(61)
    assert account.balance == Decimal("40.00")
    with pytest.raises(InsufficientFundsError):
        account.withdraw(1)


def test_interest_is_applied_once_per_month():
    account = at_day(SavingsAccount("10000004", "Anna", interest_rate="0.01"))
    account.deposit(100)
    account.apply_monthly_interest()
    with pytest.raises(InvalidOperationError):
        account.apply_monthly_interest()
    with pytest.raises(InvalidOperationError):
        SavingsAccount("10000005", "Anna", interest_rate=5)


def test_non_finite_and_too_precise_amounts_are_rejected():
    account = at_day(BankAccount("12345679", "John Doe"))
    for amount in (float("nan"), float("inf"), 0.001):
        with pytest.raises(InvalidOperationError):
            account.deposit(amount)
    assert account.balance == Decimal("0.00")


def test_portfolio_cannot_be_changed_from_outside():
    account = at_day(InvestmentAccount("30000005", "Clara"))
    account.get_account_info()["portfolio"][InvestmentType.STOCKS] = Decimal("1000000")
    assert account.total_value() == Decimal("0.00")


def test_frozen_savings_rejects_interest():
    account = at_day(SavingsAccount("10000002", "Anna", account_status="frozen"))
    with pytest.raises(AccountFrozenError):
        account.apply_monthly_interest()


def test_premium_overdraft_and_commission():
    account = at_day(PremiumAccount("20000001", "Boris", overdraft_limit="50", commission_fixed="10"))
    account.deposit(100)
    assert account.withdraw(100) == Decimal("-10.00")
    with pytest.raises(InsufficientFundsError):
        account.withdraw(50)


def test_premium_float_overdraft_raises_insufficient_funds():
    account = at_day(PremiumAccount("20000009", "Boris", overdraft_limit="0", commission_fixed="10"))
    account.deposit(100)
    with pytest.raises(InsufficientFundsError):
        account.withdraw(95.0)


def test_interest_uses_bankers_rounding():
    even = at_day(SavingsAccount("10000008", "Anna", interest_rate="0.01"))
    even.deposit(Decimal("100.50"))
    assert even.apply_monthly_interest() == Decimal("1.00")
    odd = at_day(SavingsAccount("10000009", "Anna", interest_rate="0.01"))
    odd.deposit(Decimal("101.50"))
    assert odd.apply_monthly_interest() == Decimal("1.02")


def test_zero_interest_does_not_lock_the_month():
    account = at_day(SavingsAccount("10000006", "Anna", interest_rate="0.01"))
    assert account.apply_monthly_interest() == Decimal("0.00")
    account.deposit(100)
    assert account.apply_monthly_interest() == Decimal("1.00")


def test_money_parameters_reject_extra_decimals_and_bad_ids():
    with pytest.raises(InvalidOperationError):
        SavingsAccount("10000007", "Anna", min_balance="0.001")
    with pytest.raises(InvalidOperationError):
        PremiumAccount("20000008", "Boris", commission_fixed="0.001")
    with pytest.raises(InvalidOperationError):
        BankAccount("abc", "John Doe")


def test_investment_moves_cash_and_portfolio():
    account = at_day(InvestmentAccount("30000001", "Clara"))
    account.deposit(1000)
    with pytest.raises(InsufficientFundsError):
        account.buy_funds("stocks", 1001)
    account.buy_funds("stocks", 500)
    account.buy_funds("bonds", 200)
    account.buy_funds("etf", 100)
    assert account.balance == Decimal("200")
    assert account.get_account_info()["portfolio"] == {
        InvestmentType.STOCKS: Decimal("500"),
        InvestmentType.BONDS: Decimal("200"),
        InvestmentType.ETF: Decimal("100"),
    }
    with pytest.raises(InvalidOperationError):
        account.buy_funds("crypto", 10)
    with pytest.raises(InsufficientFundsError):
        account.sell_funds("stock", 501)
    account.sell_funds("etf", 40)
    assert account.balance == Decimal("240")
    account.withdraw(40)
    assert account.balance == Decimal("200")
    assert account.get_account_info()["portfolio"][InvestmentType.ETF] == Decimal("60")


def test_investment_aliases_stock_and_bond():
    account = at_day(InvestmentAccount("30000004", "Clara"))
    account.deposit(300)
    account.buy_funds("stock", 100)
    account.buy_funds("bond", 50)
    assert account.get_account_info()["portfolio"][InvestmentType.STOCKS] == Decimal("100")
    assert account.get_account_info()["portfolio"][InvestmentType.BONDS] == Decimal("50")


def test_investment_yearly_growth():
    account = at_day(InvestmentAccount("30000002", "Clara"))
    account.deposit(800)
    account.buy_funds("stock", 500)
    account.buy_funds("bond", 200)
    account.buy_funds("etf", 100)
    assert account.project_yearly_growth({
        "stock": "0.10",
        "bond": "0.04",
        "etf": "0.07",
    }) == {
        InvestmentType.STOCKS: Decimal("50.00"),
        InvestmentType.BONDS: Decimal("8.00"),
        InvestmentType.ETF: Decimal("7.00"),
    }
    with pytest.raises(InvalidOperationError):
        account.project_yearly_growth({
            "stock": "-0.10",
            "bond": "0.04",
            "etf": "0.07",
        })


def test_polymorphic_withdraw_and_info():
    savings = at_day(SavingsAccount("10000003", "Anna", min_balance="0"))
    premium = at_day(PremiumAccount("20000002", "Boris", commission_fixed="0", overdraft_limit="0"))
    investment = at_day(InvestmentAccount("30000003", "Clara"))
    for account in (savings, premium, investment):
        account.deposit(100)
        account.withdraw(30)
        info = account.get_account_info()
        assert info["balance"] == Decimal("70")
        assert info["account_holder"] == account.holder
        assert type(account).__name__ in str(account)
