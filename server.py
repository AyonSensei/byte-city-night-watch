import json
import os
import re
import threading
import time
from collections import Counter
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from facts import IN, OUT, fact
from rules import compile_text, evaluate
from journal import Journal

FIELDS = {
    "SESSION_START":"config", "SESSION_END":"", "RULES_UPDATE":"rules", "SIM_SWAP":"customer",
    "BENEFICIARY_ADD":"customer beneficiary", "DEVICE_CHANGE":"customer old_device_id new_device_id",
    "PASSWORD_RESET":"customer device_id method", "LOGIN":"customer device_id geo success",
    "TRANSFER":"customer account_id amount rail device_id geo counterparty",
    "MFS_CASHOUT":"customer account_id amount agent_id geo", "CARD_TXN":"customer account_id amount card_id merchant entry_mode",
    "BILL_PAY":"customer account_id amount biller_category", "SALARY_CREDIT":"customer account_id amount source",
    "REMITTANCE_IN":"customer account_id amount source_country", "ANALYST_VERDICT":"ref_seq verdict",
}
BLOCKS = {"customer":"id segment age_band avg_monthly_out account_age_days last_active_days home_geo",
          "counterparty":"account_id bank name first_seen","merchant":"id category country","beneficiary":"account_id bank name",
          "config":"night_start night_end hold_capacity_per_hour gap_timeout_ms accounts rules"}
ENUMS = {"rail":"NPSB BEFTN RTGS INTERNAL","segment":"STUDENT SALARIED BUSINESS ELDERLY EXPAT_FAMILY GENERAL",
         "age_band":"18-25 26-35 36-45 46-59 60+","entry_mode":"ONLINE POS","verdict":"FRAUD LEGIT"}
ACK = {"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}


class Invalid(Exception):
    pass


def validate(obj, fields):
    for key in fields.split():
        if key not in obj or (obj[key] is None and key != "first_seen"):
            raise Invalid("MISSING_FIELD")
        value = obj[key]
        if key in BLOCKS or key == "rules":
            ok = isinstance(value, dict)
            if ok and key in BLOCKS:
                validate(value, BLOCKS[key])
        elif key == "accounts":
            ok = isinstance(value, list) and all(isinstance(a,dict) for a in value)
            if ok:
                for account in value:
                    validate(account,"account_id customer_id balance")
        elif key in ("ts","received_at","night_start","night_end","first_seen"):
            ok = True
            if value is not None:
                try:
                    if key == "first_seen":
                        ok = bool(re.fullmatch(r"\d{4}-\d\d-\d\d",value))
                        date.fromisoformat(value)
                    else:
                        ok = bool(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00",value))
                        datetime.fromisoformat(value)
                except (ValueError,TypeError):
                    ok = False
        elif key in ("seq","amount","ref_seq","balance","gap_timeout_ms","hold_capacity_per_hour","avg_monthly_out","account_age_days","last_active_days"):
            ok = type(value) is int and value >= (1 if key in ("seq","amount","ref_seq","gap_timeout_ms") else 0)
        elif key == "success":
            ok = type(value) is bool
        else:
            ok = isinstance(value,str) and (key not in ENUMS or value in ENUMS[key].split())
        if not ok:
            raise Invalid("INVALID_FIELD")


class Night:
    def __init__(self, config):
        self.balance = {a["account_id"]:a["balance"] for a in config["accounts"]}
        self.capacity = config["hold_capacity_per_hour"]
        self.timeout = config["gap_timeout_ms"] / 1000
        self.used = Counter()
        self.frozen = set()
        self.fraud = set()
        self.holds = {}
        self.history = []
        self.beneficiaries = {}
        self.rules = []
        self.default = config["rules"]["default"]
        self.condition = threading.Condition()
        self.next_seq = 1
        self.cache = {}
        self.pending = {}
        self.deadline = None

    def receive(self, e):
        seq = e["seq"]
        payload = json.dumps(e, sort_keys=True, ensure_ascii=False, separators=(",",":"))
        with self.condition:
            if seq in self.cache:
                old, result, _ = self.cache[seq]
                return result if payload == old else (409, {"error":"PAYLOAD_MISMATCH"})
            if seq < self.next_seq:
                return 409, {"error":"STALE_SEQ"}
            if seq in self.pending and self.pending[seq][0] != payload:
                return 409, {"error":"PAYLOAD_MISMATCH"}
            for account in ([e["account_id"]] if e["type"] in IN | OUT else []) + (
                    [e["counterparty"]["account_id"]] if e["type"] == "TRANSFER" and e["rail"] == "INTERNAL" else []):
                if account not in self.balance:
                    return 400, {"error":"UNKNOWN_ACCOUNT"}
            self.pending[seq] = payload, e
            while seq not in self.cache:
                if self.next_seq in self.pending:
                    signature, event = self.pending.pop(self.next_seq)
                    if journal is not None:
                        try:
                            journal.append(event, signature)
                        except Exception:
                            # A lost acknowledgement can mean the write committed. Restart
                            # and replay the authoritative journal before accepting more work.
                            os.write(2, b"Journal write failed; restarting for recovery.\n")
                            os._exit(1)
                    result = self.apply(event)
                    self.cache[self.next_seq] = signature, result, event
                    self.next_seq += 1
                    self.deadline = None
                    self.condition.notify_all()
                    continue
                if self.deadline is None:
                    self.deadline = time.monotonic() + self.timeout
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    self.next_seq = min(self.pending)
                    continue
                self.condition.wait(remaining)
            return self.cache[seq][1]

    def apply(self, e):
        kind = e["type"]
        ts = datetime.fromisoformat(e["ts"])
        if kind in ("SESSION_START","RULES_UPDATE"):
            pack = e["config"]["rules"] if kind == "SESSION_START" else e["rules"]
            try:
                rules = [(r["id"], compile_text(r["text"])) for r in sorted(pack["rules"],key=lambda r:(r["priority"],r["id"])) if r["enabled"]]
            except (ValueError,TypeError,KeyError,IndexError):
                return 422, {"error":"COMPILATION_FAILED"}
            self.rules, self.default = rules, pack["default"]
        if kind == "BENEFICIARY_ADD":
            self.beneficiaries[e["customer"]["id"], e["beneficiary"]["account_id"]] = ts
        if kind == "ANALYST_VERDICT":
            ref = e["ref_seq"]
            if ref in self.cache:
                older = self.cache[ref][2]
                if e["verdict"] == "FRAUD" and older["type"] == "TRANSFER":
                    self.fraud.add(older["counterparty"]["account_id"])
                if self.holds.pop(ref, False):
                    if e["verdict"] == "FRAUD":
                        self.balance[older["account_id"]] += older["amount"]
                    else:
                        self.credit_payee(older)
        body = self.money(e) if kind in IN | OUT else ACK
        self.history.append((ts,e))
        return 200, body

    def credit_payee(self,e):
        if e["type"] == "TRANSFER" and e["rail"] == "INTERNAL":
            self.balance[e["counterparty"]["account_id"]] += e["amount"]

    def money(self,e):
        account, amount = e["account_id"], e["amount"]
        reasons, matched, actions = [], [], []
        values = {}
        decision = "APPROVE"
        if e["type"] in IN:
            self.balance[account] += amount
        elif account in self.frozen or self.balance[account] < amount:
            decision = "DECLINE"
            reasons.append("ACCOUNT_FROZEN" if account in self.frozen else "INSUFFICIENT_FUNDS")
        else:
            freeze = False
            for _, rule in self.rules:
                for key in rule[1]:
                    if key not in values:
                        values[key] = fact(key,e,self)
            for rid,(ast,_,outcome,reason,do_freeze,stop) in self.rules:
                if evaluate(ast, values):
                    matched.append(rid)
                    if reason != "NONE" and reason not in reasons:
                        reasons.append(reason)
                    decision = max((decision,outcome),key=("APPROVE","HOLD","DECLINE").index)
                    freeze |= do_freeze and outcome == "DECLINE"
                    if stop:
                        break
            if not matched:
                decision = self.default["decision"]
                reasons = [self.default["reason"]]
            hour = e["ts"][:13]
            if decision == "HOLD":
                if self.used[hour] >= self.capacity:
                    decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                else:
                    self.used[hour] += 1
                    self.holds[e["seq"]] = True
            if decision == "DECLINE" and freeze:
                self.frozen.add(account)
                actions.append({"type":"FREEZE","account_id":account})
            if decision in ("HOLD","APPROVE"):
                self.balance[account] -= amount
                if decision == "APPROVE":
                    self.credit_payee(e)
        return {"decision":decision,"reason_codes":reasons or ["NONE"],"matched_rules":matched,"actions":actions,
                "balance_after":self.balance[account],"facts":{k:v for k,v in values.items() if not k.startswith("event.") and k != "unknown"},
                "explanation":f"{decision} for {amount} Taka. Rules: {', '.join(matched) or 'none'}. Reason: {', '.join(reasons) or 'NONE'}."}


sessions = {}
journal = None


def recover(url):
    global journal
    journal = Journal(url)
    for (payload,) in journal.events():
        event = json.loads(payload)
        sid, seq = event["session_id"], event["seq"]
        if event["type"] == "SESSION_START" and sid not in sessions:
            sessions[sid] = Night(event["config"])
        night = sessions[sid]
        result = night.apply(event)
        night.cache[seq] = payload, result, event
        night.next_seq = seq + 1

registry = threading.Lock()


def decide(e):
    if not isinstance(e,dict):
        return 400, {"error":"MALFORMED_JSON"}
    try:
        validate(e,"session_id seq type ts received_at")
        if e["type"] not in FIELDS:
            raise Invalid("UNKNOWN_TYPE")
        validate(e,FIELDS[e["type"]])
        if e["received_at"] < e["ts"] or (e["type"] in ("TRANSFER","MFS_CASHOUT") and e.get("memo") is not None and not isinstance(e["memo"],str)):
            raise Invalid("INVALID_FIELD")
    except Invalid as err:
        return 400, {"error":str(err)}
    with registry:
        sid = e["session_id"]
        if sid not in sessions:
            if e["type"] != "SESSION_START":
                return 400, {"error":"UNKNOWN_SESSION"}
            sessions[sid] = Night(e["config"])
        night = sessions[sid]
    return night.receive(e)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.reply(*( (200,{"status":"ok"}) if self.path == "/health" else (404,{"error":"NOT_FOUND"}) ))

    def do_POST(self):
        if self.path != "/decide":
            self.reply(404,{"error":"NOT_FOUND"})
            return
        try:
            def invalid_constant(_):
                raise ValueError()
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))),parse_constant=invalid_constant)
        except (ValueError,UnicodeDecodeError):
            self.reply(400,{"error":"MALFORMED_JSON"})
            return
        self.reply(*decide(body))


class Server(ThreadingHTTPServer):
    request_queue_size = 128


if __name__ == "__main__":
    database_url = os.environ.get("DATABASE_URL")
    if database_url:
        recover(database_url)
    elif os.environ.get("RENDER"):
        raise RuntimeError("Set DATABASE_URL before starting Night Watch on Render")
    Server(("0.0.0.0",int(os.environ.get("PORT",8000))), Handler).serve_forever()
