from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from bank.accounts import BankAccount, InvestmentAccount, PremiumAccount, SavingsAccount
from bank.audit import RiskAnalyzer
from bank.bank import Bank
from bank.demo import BankSimulation
from bank.exceptions import (
    AccountClosedError,
    AuthenticationError,
    ClientLockedError,
    InsufficientFundsError,
    InvalidOperationError,
    NightOperationError,
)
from bank.reports import ReportBuilder
from bank.transactions import (
    RUB_PER_UNIT,
    Transaction,
    TransactionProcessor,
    TransactionQueue,
    TransactionStatus,
    TransactionType,
    to_rub,
)
from hypothesis import given, settings, strategies as st

DAY = datetime(2026, 11, 26, 15, 0)


def at(account, moment=DAY, balance=0):
    account._clock = lambda: moment
    if balance:
        account.deposit(balance)
    return account


def run(processor, *transactions):
    queue = TransactionQueue()
    for transaction in transactions:
        queue.add(transaction)
    return processor.process(queue)


@pytest.mark.parametrize("hour, minute, allowed", [
    (0, 0, False),
    (4, 59, False),
    (5, 0, True),
    (23, 59, True),
])
def test_night_window_boundaries(hour, minute, allowed):
    account = at(BankAccount("10000001", "Anna"), datetime(2026, 11, 26, hour, minute))
    if allowed:
        assert account.deposit(10) == Decimal("10")
    else:
        with pytest.raises(NightOperationError):
            account.deposit(10)


def test_transfer_to_self_is_rejected():
    with pytest.raises(InvalidOperationError):
        Transaction(10, "10000001", "10000001")


def test_transfer_to_missing_account_keeps_money():
    source = at(BankAccount("10000001", "Anna"), balance=100)
    processor = TransactionProcessor({source.account_id: source}, clock=lambda: DAY, risk_analyzer=None)
    transaction = Transaction(10, source, "99999999")
    run(processor, transaction)
    assert transaction.status is TransactionStatus.FAILED
    assert source.balance == Decimal("100")


def test_withdraw_exact_balance_then_one_kopeck_more():
    account = at(BankAccount("10000001", "Anna"), balance=100)
    assert account.withdraw(100) == Decimal("0")
    with pytest.raises(InsufficientFundsError):
        account.withdraw(Decimal("0.01"))


def test_premium_overdraft_boundary_with_commission():
    exact = at(PremiumAccount("20000001", "Boris", overdraft_limit="50", commission_fixed="10"), balance=100)
    assert exact.withdraw(140) == Decimal("-50")
    beyond = at(PremiumAccount("20000002", "Boris", overdraft_limit="50", commission_fixed="10"), balance=100)
    with pytest.raises(InsufficientFundsError):
        beyond.withdraw(Decimal("140.01"))
    assert beyond.balance == Decimal("100")


def test_cannot_close_negative_premium_or_invested_account():
    premium = at(PremiumAccount("20000003", "Boris", overdraft_limit="100", commission_fixed="0"), balance=10)
    premium.withdraw(50)
    with pytest.raises(InvalidOperationError):
        premium.close()
    investment = at(InvestmentAccount("30000001", "Clara"), balance=100)
    investment.buy_funds("stocks", 100)
    assert investment.balance == Decimal("0")
    with pytest.raises(InvalidOperationError):
        investment.close()


def test_closed_account_rejects_deposit():
    account = at(BankAccount("10000002", "Anna"))
    account.close()
    with pytest.raises(AccountClosedError):
        account.deposit(10)


def test_double_freeze_and_unfreeze_active_are_rejected():
    account = at(BankAccount("10000003", "Anna"))
    account.freeze()
    with pytest.raises(InvalidOperationError):
        account.freeze()
    account.unfreeze()
    with pytest.raises(InvalidOperationError):
        account.unfreeze()


def test_processing_same_queue_twice_does_not_double_spend():
    source = at(BankAccount("10000004", "Anna"), balance=100)
    target = at(BankAccount("10000005", "Boris"))
    processor = TransactionProcessor({source.account_id: source, target.account_id: target}, clock=lambda: DAY, risk_analyzer=None)
    queue = TransactionQueue()
    queue.add(Transaction(30, source, target))
    processor.process(queue)
    assert processor.process(queue) == []
    assert source.balance == Decimal("70")
    assert target.balance == Decimal("30")


def test_same_transaction_in_two_queues_is_executed_once():
    source = at(BankAccount("10000006", "Anna"), balance=100)
    target = at(BankAccount("10000007", "Boris"))
    processor = TransactionProcessor({source.account_id: source, target.account_id: target}, clock=lambda: DAY, risk_analyzer=None)
    transaction = Transaction(30, source, target)
    first, second = TransactionQueue(), TransactionQueue()
    first.add(transaction)
    second.add(transaction)
    processor.process(first)
    processor.process(second)
    assert source.balance == Decimal("70")


def test_same_transaction_cannot_be_queued_twice_or_cancelled_after_completion():
    source = at(BankAccount("10000008", "Anna"), balance=100)
    target = at(BankAccount("10000009", "Boris"))
    processor = TransactionProcessor({source.account_id: source, target.account_id: target}, clock=lambda: DAY, risk_analyzer=None)
    queue = TransactionQueue()
    transaction = Transaction(10, source, target)
    queue.add(transaction)
    with pytest.raises(InvalidOperationError):
        queue.add(transaction)
    processor.process(queue)
    with pytest.raises(InvalidOperationError):
        queue.cancel(transaction.transaction_id)


def test_deferred_transaction_runs_only_after_its_time():
    source = at(BankAccount("10000010", "Anna"), balance=100)
    target = at(BankAccount("10000011", "Boris"))
    accounts = {source.account_id: source, target.account_id: target}
    queue = TransactionQueue()
    transaction = Transaction(10, source, target, execute_at=DAY + timedelta(hours=1))
    queue.add(transaction)
    TransactionProcessor(accounts, clock=lambda: DAY, risk_analyzer=None).process(queue)
    assert transaction.status is TransactionStatus.DEFERRED
    TransactionProcessor(accounts, clock=lambda: DAY + timedelta(hours=2), risk_analyzer=None).process(queue)
    assert transaction.status is TransactionStatus.COMPLETED


def test_transfer_at_night_moves_no_money():
    night = datetime(2026, 11, 26, 3, 0)
    source = at(BankAccount("10000012", "Anna"), balance=100)
    target = at(BankAccount("10000013", "Boris"))
    source._clock = target._clock = lambda: night
    processor = TransactionProcessor({source.account_id: source, target.account_id: target}, clock=lambda: night, risk_analyzer=None)
    transaction = Transaction(10, source, target, created_at=DAY)
    run(processor, transaction)
    assert transaction.status is TransactionStatus.FAILED
    assert source.balance == Decimal("100")
    assert target.balance == Decimal("0")


def test_conversion_to_zero_is_rolled_back():
    kzt = at(BankAccount("10000014", "Anna", currency="KZT"), balance=10)
    usd = at(BankAccount("10000015", "Anna", currency="USD"))
    processor = TransactionProcessor({kzt.account_id: kzt, usd.account_id: usd}, clock=lambda: DAY, max_attempts=1, risk_analyzer=None)
    transaction = Transaction(1, kzt, usd)
    run(processor, transaction)
    assert transaction.status is TransactionStatus.FAILED
    assert kzt.balance == Decimal("10")
    assert usd.balance == Decimal("0")


def client_total_rub(*accounts):
    return sum((to_rub(account.balance, account.currency) for account in accounts), Decimal("0.00"))


def test_same_currency_round_trips_keep_the_total():
    source = at(BankAccount("10000021", "Anna"), balance=100)
    target = at(BankAccount("10000022", "Boris"))
    processor = TransactionProcessor(
        {source.account_id: source, target.account_id: target},
        clock=lambda: DAY,
        max_attempts=1,
        risk_analyzer=None,
    )
    start = client_total_rub(source, target)
    for _ in range(25):
        run(processor, Transaction(Decimal("10.00"), source, target))
        run(processor, Transaction(Decimal("10.00"), target, source))
        assert client_total_rub(source, target) == start
    assert source.balance == Decimal("100.00")
    assert target.balance == Decimal("0.00")


def test_fx_round_trips_do_not_create_money():
    usd = at(BankAccount("10000016", "Anna", currency="USD"), balance=20)
    eur = at(BankAccount("10000017", "Anna", currency="EUR"), balance=20)
    processor = TransactionProcessor({usd.account_id: usd, eur.account_id: eur}, clock=lambda: DAY, max_attempts=1, risk_analyzer=None)
    start = client_total_rub(usd, eur)
    previous = start
    amounts = (Decimal("0.05"), Decimal("1.15"), Decimal("0.27"), Decimal("2.50"), Decimal("0.49"))
    for step in range(40):
        amount = amounts[step % len(amounts)]
        if usd.balance >= amount:
            run(processor, Transaction(amount, usd, eur))
        if eur.balance >= amount:
            run(processor, Transaction(amount, eur, usd))
        total = client_total_rub(usd, eur)
        assert total <= previous, f"step {step}: {total} RUB > {previous} RUB"
        previous = total
    assert previous <= start


money = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("1000000.00"), places=2, allow_nan=False, allow_infinity=False)
currencies = st.sampled_from(tuple(RUB_PER_UNIT))


@settings(max_examples=80, deadline=None)
@given(amount=money, source=currencies, target=currencies)
def test_no_free_money_loop(amount, source, target):
    processor = TransactionProcessor({}, risk_analyzer=None)
    try:
        converted = processor.convert(amount, source, target)
        back = processor.convert(converted, target, source)
    except InvalidOperationError:
        return
    assert back <= amount


def test_external_fee_rounds_up_to_the_next_kopeck():
    source = at(BankAccount("10000018", "Anna"), balance=100)
    processor = TransactionProcessor({source.account_id: source}, clock=lambda: DAY, risk_analyzer=None)
    small = Transaction(Decimal("0.49"), source, transaction_type=TransactionType.EXTERNAL_OUT)
    assert processor.calculate_fee(small) == Decimal("0.01")


def test_huge_amount_gives_domain_error():
    account = at(BankAccount("10000019", "Anna"))
    with pytest.raises(InvalidOperationError):
        account.deposit(10**26)


def test_huge_transaction_amount_gives_domain_error():
    with pytest.raises(InvalidOperationError):
        Transaction(10**26, "10000001", "10000002")


def test_non_numeric_priority_gives_domain_error():
    with pytest.raises(InvalidOperationError):
        Transaction(10, "10000001", "10000002", priority="high")
    with pytest.raises(InvalidOperationError):
        Transaction(10, "10000001", "10000002", priority=True)
    assert Transaction(10, "10000001", "10000002", priority=0).priority == 0


def test_large_amount_threshold_boundary():
    analyzer = RiskAnalyzer(large_amount="100000", frequent_limit=100)
    below = analyzer.assess("anna", Decimal("99999.99"), DAY)
    exact = analyzer.assess("boris", Decimal("100000"), DAY)
    assert "large amount" not in below.signals
    assert "large amount" in exact.signals


def test_client_turns_eighteen_exactly_today():
    bank = Bank(clock=lambda: DAY)
    assert bank.add_client("Adult Person", "2008-11-26", {"phone": "1"}, "secret").age == 18
    with pytest.raises(InvalidOperationError):
        bank.add_client("Almost Adult", "2008-11-27", {"phone": "2"}, "secret")


def test_successful_login_resets_failed_attempts():
    bank = Bank(clock=lambda: DAY)
    anna = bank.add_client("Anna Ivanova", "2000-01-01", {"phone": "1"}, "secret")
    for _ in range(2):
        with pytest.raises(AuthenticationError):
            bank.authenticate_client(anna.client_id, "wrong")
    bank.authenticate_client(anna.client_id, "secret")
    for _ in range(2):
        with pytest.raises(AuthenticationError):
            bank.authenticate_client(anna.client_id, "wrong")
    assert not anna.is_locked


def test_locked_client_cannot_login_with_correct_password():
    bank = Bank(clock=lambda: DAY)
    anna = bank.add_client("Anna Ivanova", "2000-01-01", {"phone": "1"}, "secret")
    for _ in range(3):
        with pytest.raises((AuthenticationError, ClientLockedError)):
            bank.authenticate_client(anna.client_id, "wrong")
    with pytest.raises(ClientLockedError):
        bank.authenticate_client(anna.client_id, "secret")


def test_duplicate_client_id_is_rejected():
    bank = Bank(clock=lambda: DAY)
    bank.add_client("Anna Ivanova", "2000-01-01", {"phone": "1"}, "secret", client_id="c01")
    with pytest.raises(InvalidOperationError):
        bank.add_client("Boris Petrov", "1990-05-05", {"phone": "2"}, "secret", client_id="c01")


def test_client_collections_cannot_be_changed_from_outside():
    bank = Bank(clock=lambda: DAY)
    anna = bank.add_client("Anna Ivanova", "2000-01-01", {"phone": "1"}, "secret")
    anna.account_ids.append("12345678")
    anna.contacts["phone"] = "hacked"
    assert anna.account_ids == []
    assert anna.contacts == {"phone": "1"}


def test_interest_is_allowed_again_next_month():
    account = at(SavingsAccount("10000020", "Anna", interest_rate="0.01"), balance=100)
    account.apply_monthly_interest()
    account._clock = lambda: datetime(2026, 12, 1, 15, 0)
    assert account.apply_monthly_interest() == Decimal("1.01")


def test_growth_requires_every_investment_type():
    account = at(InvestmentAccount("30000002", "Clara"))
    with pytest.raises(InvalidOperationError):
        account.project_yearly_growth({"stocks": "0.1", "bonds": "0.05"})


def test_reports_work_for_empty_simulation(tmp_path):
    builder = ReportBuilder(BankSimulation(), tmp_path)
    assert builder.bank_report()["summary"]["transactions"] == 0
    assert builder.risk_report()["rows"] == []
    charts = builder.save_charts()
    assert all(path.exists() for path in charts)
