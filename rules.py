import re
import operator
import json
import unicodedata
from facts import FEATURES

FAMILIES = ["account takeover", "mule activity", "social engineering scam", "card testing", "dormant reactivation"]
TYPES = {"transfer": "TRANSFER", "mfs cash-out": "MFS_CASHOUT", "card payment": "CARD_TXN",
         "bill payment": "BILL_PAY", "incoming remittance": "REMITTANCE_IN", "salary credit": "SALARY_CREDIT"}
FIELDS = [
    ("counterparty.confirmed_fraud", r"confirmed.*fraud|payee.*fraudster"),
    ("counterparty.mins_since_beneficiary_add", r"beneficiar.*add|added.*(?:payee|beneficiar)|saved.*payee"),
    ("counterparty.first_seen_days", r"days.*first paid|first paid.*days"),
    ("counterparty.is_new", r"never paid|new payee|payee is new|payee.*new to"),
    ("account.balance", r"balance|could still spend"),
    ("txn.amount_pct_of_monthly_avg", r"percent|percentage|%"),
    ("txn.hour", r"hour.*(?:clock|day|transaction|dhaka)|dhaka.*hour|local hour"),
    ("txn.geo_is_home", r"(?:matches|same as|at|in|equals).*home (?:city|district|location)|whether.*home"),
    ("event.customer.avg_monthly_out", r"average monthly|monthly average"),
    ("event.customer.last_active_days", r"last active|inactiv|dormant for"),
    ("event.customer.account_age_days", r"account.*(?:days old|opened|age)|days since.*opened"),
    ("event.customer.age_band", r"age band|aged|years old"),
    ("event.customer.segment", r"segment|elderly|student|salaried|expat family|business customer|general customer"),
    ("event.merchant.country", r"merchant.*country|country of.*merchant"),
    ("event.merchant.category", r"merchant.*category|category of.*merchant"),
    ("event.merchant.id", r"merchant.*(?:identifier|\bid\b)"),
    ("event.biller_category", r"biller|bill category"),
    ("event.counterparty.bank", r"payee.*bank|bank of.*payee"),
    ("event.counterparty.name", r"payee.*name|name of.*payee"),
    ("event.counterparty.first_seen", r"date.*first paid|first paid.*date"),
    ("event.counterparty.account_id", r"payee.*account"),
    ("event.entry_mode", r"entry mode|online|point of sale"),
    ("event.rail", r"\brail\b|\b(?:rtgs|npsb|beftn|internal)\b"),
    ("event.customer.home_geo", r"home city|home district|home location"),
    ("event.geo", r"location|city|district"),
    ("event.customer.id", r"customer.*(?:identifier|\bid\b)"),
    ("event.source_country", r"remittance.*country|source country"),
    ("event.source", r"salary.*(?:source|payer)|who paid the salary"),
    ("event.method", r"reset method"),
    ("event.success", r"whether.*login.*(?:worked|succeeded)"),
    ("event.ref_seq", r"referenced sequence|earlier event.*sequence"),
    ("event.verdict", r"verdict"),
    ("event.memo", r"memo"),
    ("event.device_id", r"device"),
    ("event.card_id", r"card.*(?:identifier|id)"),
    ("event.agent_id", r"agent"),
    ("event.account_id", r"own account|source account"),
    ("event.amount", r"amount|taka"),
]


def keyword(s):
    window = re.search(r"(?:in|during|within|over|past|last|preceding|previous)\s+(?:the\s+)?(?:last\s+|past\s+|preceding\s+|previous\s+)?(\d+)[ -]minutes?\b", s)
    if not window:
        window = re.search(r"(\d+)[ -]minutes?\s+(?:before|preceding|prior)", s)
    w = int(window[1]) if window else None
    outgoing = "outgoing" in s or all(x in s for x in ("transfer", "cash-out", "card payment", "bill payment"))
    failure = bool(re.search(r"fail|unsuccessful|did not succeed", s))
    if w is not None:
        current = bool(re.search(r"including (?:this|the current)|current .*counts|also counts|counting this", s)) and "does not count" not in s
        if outgoing:
            if re.search(r"\bsum\b|total|combined", s):
                feature = f"out_sum_{w}m" + ("_inc" if current else "")
            else:
                feature = f"out_cnt_{w}m" if w == 60 else f"out_count_{w}m"
        elif failure:
            feature = f"dev_fail_{w}m" if "device" in s else (f"failed_{w}m" if w == 25 else f"failed_logins_{w}m")
        elif re.search(r"different|distinct|unique", s):
            if "agent" in s:
                feature = f"agents_{w}m"
            elif "device" in s:
                feature = f"dev_people_{w}m" if re.search(r"(?:distinct|different|unique) (?:people|customers)", s) else f"devices_{w}m"
            else:
                feature = {15:"senders_15m", 30:"cp_senders_30m", 60:"senders_to_cp_60m" if current else "payers_60m"}.get(w, "?")
        elif "card" in s:
            if re.search(r"maximum|largest|biggest|highest", s):
                feature = f"card_max_{w}m"
            elif "100" in s:
                feature = f"small_card_{w}m"
            else:
                feature = {5:"card_cnt_5m", 10:"card_count_10m", 15:"card_txn_15m", 30:"card_30m"}.get(w, "?")
        elif "10000" in s and "device" in s:
            feature = f"dev_big_{w}m"
        elif "cash" in s:
            feature = ("cash_max" if re.search(r"maximum|largest|highest", s) else "cash_count" if "customer" in s else "cashouts") + f"_{w}m"
        elif "bill" in s:
            feature = f"bills_{w}m"
        elif "transfer" in s:
            feature = ("tr_max" if re.search(r"maximum|largest|highest", s) else "cust_amt" if "login" in s or "log in" in s else "out_new_sum") + f"_{w}m"
        else:
            feature = "?"
        name = "f." + feature
        return name if name in FEATURES else "unknown"
    for pattern, name in [(r"sim.*(?:swap|replac)", "mins_since_sim_swap"), (r"reset.*method|method.*reset","last_reset_method"),
                          (r"password.*reset", "mins_since_reset"), (r"(?:new device.*latest|latest.*new device)", "new_device"),
                          (r"device.*chang", "mins_since_device_change"), (r"(?:latest|last|previous).*memo|memo.*(?:latest|last|previous)", "last_out_memo" if "cash" in s else "last_memo"),
                          (r"failed (?:log|sign)|failed to log", "mins_since_fail"), (r"successful log|logged in successfully", "mins_since_login")]:
        if re.search(pattern, s):
            return "f." + name
    if outgoing:
        return "f.mins_since_out"
    for name, pattern in FIELDS:
        if re.search(pattern, s):
            return name
    if "event type" in s or any(t in s for t in TYPES):
        return "event.type"
    return "unknown"


def compile_text(text):
    quotes = []
    def protect(match):
        quotes.append(json.loads(match[0]))
        return f" @q{len(quotes)-1}@ "
    s = re.sub(r'"(?:\\.|[^"\\])*"', protect, text).lower().replace("’", "'")
    outcome = re.search(r"\b(approve|hold|decline) it\b", s)
    if not outcome:
        raise ValueError("decision")
    decision = outcome[1].upper()
    reason = next((f.upper().replace(" ", "_") for f in FAMILIES if f in s), "NONE")
    prefix = s[:outcome.start()].strip(" ,")
    condition = prefix if re.search(r"\b(?:if|when|whenever|provided that)\b",prefix) else re.split(r"\b(?:when|if|whenever|provided that)\b", s, maxsplit=1)[-1]
    condition = re.split(r"\.\s*(?:once|then|and|keep|don't)", condition)[0]
    condition = re.sub(r"\([^()]*\)", lambda m: " outgoing payments " if "bill payment" in m[0] and "cash-out" in m[0] else m[0], condition)
    condition = re.sub(r"\b(?:or more|or less|or null|or equal)\b", lambda m:m[0].replace(" ", "_"), condition)
    condition = re.sub(r"on top of both of those|three things come together:|,\s*then\b", "", condition)
    condition = re.sub(r",?\s*(?:and )?(?:keep checking the rest|don't check any further rules).*?$", "", condition)
    condition = re.sub(r",\s*ignoring case", " ignoring case", condition)
    # Separators joining quoted values belong to the operand, even inside a larger condition.
    condition = re.sub(r"(@q\d+@)\s*(?:,\s*(?:and |or )?|(?:and|or)\s+)(?=\s*@q)", r"\1 ", condition)
    facts = set()

    def leaf(raw):
        phrase = raw.replace("or_", "or ").strip(" ,.")
        if "empty list of conditions" in phrase:
            return ("const", "always true" in phrase)
        name = keyword(phrase)
        facts.add(name)
        if "missing or null" in phrase:
            return ("leaf", name, "missing", None)
        quoted = [quotes[int(i)] for i in re.findall(r"@q(\d+)@", phrase)]
        masked = re.sub(r"@q\d+@", "", phrase)
        nums = [int(x) for x in re.findall(r"(?<!\w)-?\d+(?!\w)", masked)]
        enum = []
        for k,v in TYPES.items():
            if k in phrase:
                enum.append(v)
        if name != "event.type":
            enum = [v for v in ("STUDENT SALARIED BUSINESS ELDERLY EXPAT_FAMILY GENERAL NPSB BEFTN RTGS INTERNAL ONLINE POS").split()
                    if re.search(r"\b" + v.lower().replace("_"," ") + r"\b", phrase)]
            if "point of sale" in phrase:
                enum.append("POS")
            if name == "event.customer.age_band":
                enum = re.findall(r"18-25|26-35|36-45|46-59|60\+", phrase) or (["60+"] if "60 or more" in phrase else [])
        for signal, op in [("contains any","contains"), ("none of","not_in"), ("one of","in")]:
            if signal in phrase:
                return ("leaf", name, op, [] if "empty list" in phrase else quoted or enum or nums)
        value = (quoted or enum or nums or [True])[0]
        # Window widths and filter constants describe the feature. The equality
        # threshold may appear later in the sentence.
        equality = re.search(r"(?:equals?|equal to|something other than|exactly)\s+(?:the number )?(-?\d+)\b",phrase)
        if equality and not quoted:
            value = int(equality[1])
        if re.search(r"\bfalse\b", phrase):
            value = False
        if name in ("counterparty.is_new","txn.geo_is_home","counterparty.confirmed_fraud") and "number" not in phrase and not quoted:
            value = "false" not in phrase
        op = "eq"
        for pattern, symbol in [(r"(?:at least)\s*(-?\d+)|(-?\d+)(?: taka| minutes?(?: ago)?)? or more","gte"),
                                (r"(?:at most|no more than)\s*(-?\d+)|(-?\d+)(?: taka| minutes?(?: ago)?)? or less","lte"),
                                (r"more than\s*(-?\d+)","gt"),(r"less than\s*(-?\d+)","lt")]:
            matches = list(re.finditer(pattern, phrase))
            if matches:
                m = matches[-1]
                op, value = symbol, int(next(x for x in m.groups() if x is not None))
                break
        if "not equal to" in phrase or "something other than" in phrase:
            op = "neq"
        if re.search(r"the number -?\d+",phrase):
            value = int(re.search(r"the number (-?\d+)", phrase)[1])
        return ("leaf", name, op, value)

    def tree(raw):
        raw = raw.strip(" ,.")
        raw = re.sub(r"^(?:if|when)\s+", "", raw)
        # A binary spoken group consumes precisely two children, so an inner
        # "either" cannot absorb a sibling belonging to an outer "both".
        if re.match(r"(?:both|either)\s",raw) and not re.search(r"(?:all|any one) of these:",raw):
            chunks = re.split(r"\s*,?\s+\b(and|or)\b\s+",raw)
            def consume(index, fragment):
                if fragment.startswith("it is not the case that "):
                    child, end = consume(index,fragment.removeprefix("it is not the case that "))
                    return ("not",child), end
                marker = re.match(r"(both|either)\s+",fragment)
                if not marker:
                    return leaf(fragment), index + 1
                left, index = consume(index,fragment[marker.end():])
                separator = "and" if marker[1] == "both" else "or"
                if index + 1 >= len(chunks) or chunks[index] != separator:
                    raise ValueError("group separator")
                right, index = consume(index+1,chunks[index+1])
                return ("all" if separator == "and" else "any",[left,right]), index
            try:
                node, end = consume(0,chunks[0])
                if end == len(chunks):
                    return node
            except ValueError:
                pass
        if raw.startswith("it is not the case that "):
            return ("not", tree(raw.removeprefix("it is not the case that ")))
        group = re.match(r"(either |both |any one of these:\s*|all of these:\s*)", raw)
        # Split the outer list before descending into an explicitly introduced subgroup.
        nested = re.search(r"(?:,\s*(?:and |or )?|\s+(?:and|or)\s+)(?=(?:either |both |any one of these:|all of these:|it is not the case that))", raw)
        if nested:
            join = "any" if (group and group[1].startswith(("either","any"))) or "or" in nested[0] else "all"
            return (join, [tree(raw[:nested.start()]), tree(raw[nested.end():])])
        if group:
            raw = raw[group.end():]
        op = "any" if group and group[1].startswith(("either","any")) else "all"
        # Protect punctuation and conjunctions within value lists.
        if re.search(r"contains any|(?:one|none) of (?:these|an empty list)", raw) and not group and not re.search(r"@\s*,?\s*(?:and|or)\s+(?!\s*@q)", raw):
            return leaf(raw)
        if group or re.search(r",|\s(?:and|or)\s", raw):
            parts = [p for p in re.split(r",\s*(?:(?:and|or)\s+)?|\s+(?:and|or)\s+", raw) if p.strip()]
            if len(parts) > 1:
                if not group and re.search(r"\sor\s", raw):
                    op = "any"
                return (op, [tree(p) for p in parts])
        return leaf(raw)
    ast = tree(condition)
    return ast, facts, decision, reason, "freeze the account" in s, "don't check any further rules" in s


def evaluate(ast, values):
    tag, *args = ast
    if tag == "const":
        return args[0]
    if tag == "not":
        return not evaluate(args[0], values)
    if tag in ("any", "all"):
        return (any if tag == "any" else all)(evaluate(child, values) for child in args[0])
    key, op, test = args
    actual = values[key]
    if op == "missing":
        return actual is None
    if actual is None:
        return False
    if op in ("in", "not_in"):
        match = any(type(actual) is type(item) and actual == item for item in test)
        return match if op == "in" else not match
    if op == "contains":
        norm = lambda x: unicodedata.normalize("NFC", x).lower()
        return isinstance(actual, str) and any(norm(item) in norm(actual) for item in test if isinstance(item,str))
    if type(actual) is not type(test) or (op not in ("eq","neq") and type(actual) is not int):
        return False
    return {"eq":operator.eq,"neq":operator.ne,"gt":operator.gt,"lt":operator.lt,
            "gte":operator.ge,"lte":operator.le}[op](actual, test)
