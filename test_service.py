import copy
import unittest
from concurrent.futures import ThreadPoolExecutor

from server import decide, sessions
from rules import compile_text, evaluate

STAMP = "2026-12-10T22:00:00+06:00"
CUSTOMER = dict(id="C", segment="GENERAL", age_band="26-35", avg_monthly_out=0,
                account_age_days=10, last_active_days=0, home_geo="Dhaka")
RULES = {"version":"v", "default":{"decision":"APPROVE","reason":"NONE"}, "rules":[]}


def event(seq, kind, **fields):
    return dict(session_id="s", seq=seq, type=kind, ts=STAMP, received_at=STAMP, **fields)


def payment(seq, amount=10):
    return event(seq, "BILL_PAY", customer=CUSTOMER, account_id="A", amount=amount, biller_category="GAS")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        sessions.clear()
        self.config = dict(night_start=STAMP,night_end=STAMP,hold_capacity_per_hour=1,gap_timeout_ms=100,
                           accounts=[dict(account_id="A",customer_id="C",balance=100),
                                     dict(account_id="B",customer_id="D",balance=0)],rules=copy.deepcopy(RULES))
        self.assertEqual(decide(event(1,"SESSION_START",config=self.config))[0],200)

    def test_rush(self):
        with ThreadPoolExecutor(max_workers=30) as pool:
            answers = list(pool.map(lambda seq:decide(payment(seq)), reversed(range(2,32))))
        self.assertEqual(sum(body["decision"] == "APPROVE" for _,body in answers),10)
        self.assertEqual(sessions["s"].balance["A"],0)

    def test_duplicates_and_gap(self):
        first = decide(payment(2))
        self.assertEqual(decide(payment(2)), first)
        self.assertEqual(decide(payment(2,1)),(409,{"error":"PAYLOAD_MISMATCH"}))
        self.assertEqual(decide(payment(4))[1]["balance_after"],80)
        self.assertEqual(decide(payment(3)),(409,{"error":"STALE_SEQ"}))

    def test_invalid_does_not_consume_sequence(self):
        self.assertEqual(decide(payment(2,True)),(400,{"error":"INVALID_FIELD"}))
        self.assertEqual(decide(dict(payment(2),account_id="BAD")),(400,{"error":"UNKNOWN_ACCOUNT"}))
        self.assertEqual(decide(payment(2))[1]["balance_after"],90)

    def test_capacity_capture_and_fraud_release(self):
        pack = copy.deepcopy(RULES)
        pack["default"] = {"decision":"HOLD","reason":"NONE"}
        decide(event(2,"RULES_UPDATE",rules=pack))
        transfer = dict(customer=CUSTOMER, account_id="A", amount=30, rail="INTERNAL", device_id="D",
                        geo="Dhaka",counterparty=dict(account_id="B",bank="City",name="Payee",first_seen=None))
        self.assertEqual(decide(event(3,"TRANSFER",**transfer))[1]["decision"],"HOLD")
        self.assertEqual(sessions["s"].balance,{"A":70,"B":0})
        decide(event(4,"ANALYST_VERDICT",ref_seq=3,verdict="LEGIT"))
        self.assertEqual(sessions["s"].balance,{"A":70,"B":30})
        self.assertEqual(decide(payment(5))[1]["reason_codes"],["HOLD_CAPACITY_EXCEEDED"])
        later = dict(event(6,"TRANSFER",**transfer), ts=STAMP.replace("22:","23:"),received_at=STAMP.replace("22:","23:"))
        self.assertEqual(decide(later)[1]["decision"],"HOLD")
        for seq in (7,8):
            decide(dict(event(seq,"ANALYST_VERDICT",ref_seq=6,verdict="FRAUD"),ts=later["ts"],received_at=later["ts"]))
        self.assertEqual(sessions["s"].balance,{"A":60,"B":30})
        self.assertIn("B",sessions["s"].fraud)

    def test_isolation(self):
        decide(dict(event(1,"SESSION_START",config=self.config),session_id="other"))
        decide(payment(2))
        self.assertEqual(sessions["other"].balance["A"],100)

    def test_quoted_memo_and_unicode(self):
        ast,*_ = compile_text('If the memo contains any of these, ignoring case: "café", "and", hold it as mule activity and keep checking the rest.')
        self.assertTrue(evaluate(ast,{"event.memo":"CAFE\u0301"}))
        self.assertFalse(evaluate(ast,{"event.memo":None}))


if __name__ == "__main__":
    unittest.main()
