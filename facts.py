from datetime import datetime, date
import re

OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
IN = {"SALARY_CREDIT", "REMITTANCE_IN"}


def path(event, key):
    value = event
    for field in key.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(field)
    return value


# Feature definitions: event types, grouping key, aggregate, field, filter, include current.
FEATURES = {}


def register(names, types, key="account_id", aggregate="count", field="amount", where=None, current=False):
    for name in names.split():
        FEATURES["f." + name] = (types, key, aggregate, field, where, current)


def failed(e):
    return e.get("success") is False


cust = "customer.id"
payee = "counterparty.account_id"
card = {"CARD_TXN"}
cash = {"MFS_CASHOUT"}
login = {"LOGIN"}
transfer = {"TRANSFER"}
register("agents_90m", cash, aggregate="distinct", field="agent_id", current=True)
register("bills_20m", {"BILL_PAY"})
register("card_30m card_cnt_5m card_count_10m card_txn_15m", card, "card_id")
register("card_max_120m", card, "card_id", "max", current=True)
register("card_max_30m", card, "card_id", "max")
register("cash_count_60m", cash, cust)
register("cash_max_45m", cash, aggregate="max")
register("cashouts_10m", cash)
register("cp_senders_30m senders_15m senders_to_cp_60m", transfer, payee, "distinct", "account_id", current=True)
register("payers_60m", transfer, payee, "distinct", "account_id")
register("cust_amt_60m", transfer | login, cust, "sum")
register("dev_big_60m", transfer | cash, "device_id", where=lambda e: e["amount"] >= 10000)
register("dev_fail_30m", login, "device_id", where=failed)
register("dev_people_60m", login | transfer, "device_id", "distinct", cust)
register("devices_60m", login, cust, "distinct", "device_id")
register("failed_25m failed_logins_20m failed_logins_30m failed_logins_45m failed_logins_60m", login, cust, where=failed)
register("last_memo", transfer, aggregate="last", field="memo")
register("last_out_memo", transfer | cash, aggregate="last", field="memo")
register("last_reset_method", {"PASSWORD_RESET"}, cust, "last", "method")
register("new_device", {"DEVICE_CHANGE"}, cust, "last", "new_device_id")
register("mins_since_device_change", {"DEVICE_CHANGE"}, cust, "since")
register("mins_since_fail", login, cust, "since", where=failed)
register("mins_since_login", login, cust, "since", where=lambda e: e.get("success") is True)
register("mins_since_out", OUT, aggregate="since")
register("mins_since_reset", {"PASSWORD_RESET"}, cust, "since")
register("mins_since_sim_swap", {"SIM_SWAP"}, cust, "since")
register("out_cnt_60m out_count_10m out_count_15m out_count_20m out_count_25m out_count_30m", OUT)
register("out_new_sum_90m", transfer, aggregate="sum", where=lambda e: path(e, "counterparty.first_seen") is None)
register("out_sum_30m_inc", OUT, aggregate="sum", current=True)
register("out_sum_15m out_sum_30m out_sum_60m out_sum_90m", OUT, aggregate="sum")
register("small_card_10m", card, "card_id", where=lambda e: e["amount"] <= 100)
register("tr_max_60m", transfer, aggregate="max")


def fact(name, e, bank):
    if name.startswith("event."):
        return path(e, name[6:])
    now = datetime.fromisoformat(e["ts"])
    if name == "account.balance":
        return bank.balance[e["account_id"]]
    if name == "txn.hour":
        return now.hour
    if name == "txn.geo_is_home":
        return e["geo"] == e["customer"]["home_geo"] if "geo" in e else None
    if name == "txn.amount_pct_of_monthly_avg":
        return e["amount"] * 100 // max(1, e["customer"]["avg_monthly_out"])
    if name.startswith("counterparty."):
        if e["type"] != "TRANSFER":
            return None
        cp = e["counterparty"]
        if name.endswith(".is_new"):
            return cp["first_seen"] is None
        if name.endswith(".confirmed_fraud"):
            return cp["account_id"] in bank.fraud
        if name.endswith(".first_seen_days") and cp["first_seen"]:
            return (now.date() - date.fromisoformat(cp["first_seen"])).days
        if name.endswith(".mins_since_beneficiary_add"):
            previous = bank.beneficiaries.get((e["customer"]["id"], cp["account_id"]))
            return int((now - previous).total_seconds()) // 60 if previous else None
    if name not in FEATURES:
        return None
    types, key, agg, field, predicate, include = FEATURES[name]
    group = path(e, key)
    if group is None:
        return None
    window = re.search(r"_(\d+)m", name)
    seconds = int(window[1]) * 60 if window else None
    values = []
    def qualifies(item):
        return item["type"] in types and (predicate is None or predicate(item))
    if include and qualifies(e):
        values.append(path(e, field))
    for stamp, item in reversed(bank.history):
        age = int((now - stamp).total_seconds())
        if seconds is not None and age > seconds:
            break
        if path(item, key) != group or not qualifies(item):
            continue
        if agg == "since":
            return age // 60
        if agg == "last":
            return path(item, field)
        values.append(path(item, field))
    if agg == "count":
        return len(values)
    values = [v for v in values if v is not None]
    if agg == "distinct":
        return len(set(values))
    if agg == "sum":
        return sum(values)
    if agg == "max":
        return max(values, default=None)
    return None
