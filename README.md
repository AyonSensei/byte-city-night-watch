# Night Watch

Night Watch processes simulated banking events over HTTP. It uses Python 3.10+ and the standard library. OpenAI Codex assisted with implementation, tests and documentation. Rule evaluation runs locally and uses no AI API or credentials at runtime.

## Run

Extract the project, open a terminal in the folder containing server.py and run:

```sh
python server.py
```

The default port is 8000. Open http://127.0.0.1:8000/health to check readiness. Send one JSON event per POST /decide. Start a night with SESSION_START.

## Test

```sh
python test_service.py
python replay.py "/path/to/Night_Watch_Night_0.json"
```

Use the practice JSON from the organizer's ZIP. The replay starts an isolated local HTTP server, follows the published wave order and compares status and all reference fields. For the unscored explanation it checks for a nonempty string. The independent tests exercise concurrency, idempotency, gap skipping, validation, isolation, Unicode memo matching, hold limits and analyst settlement.

## Host

Deploy the included Dockerfile to a host with a public HTTPS endpoint. Set the health check path to /health. The process listens on the PORT environment variable. Use one continuously running instance with one process. Threads share the session registry. Restarting the process loses in-memory sessions, and independent replicas do not share balances. Verify the public URL before submission.

## Implementation

- server.py validates envelopes and event fields. Each session has its own condition variable, sequence cursor, pending queue and response cache. Waiting requests release the lock. When the gap timer expires, the cursor advances to the lowest available sequence. Valid duplicates return the first response.
- facts.py computes balances, calendar and historical facts using the event's simulated time. History includes approved, held and declined transactions. Rule replacement preserves this history.
- rules.py interprets spoken conditions as expression trees and evaluates them using typed comparisons. Enabled rules run in priority and ID order. The service collects facts even for rules after a matching stop rule.
- The ledger credits income, checks freezes and funds, runs rules, enforces hourly hold capacity and applies debits or reservations. A legitimate internal hold credits its recipient on capture. A fraudulent hold releases funds back to the sender.

## Coverage and assumptions

The English parser recognizes phrases and grammatical patterns. Unseen paraphrases, value lists and nested clauses can be misinterpreted. The practice night covers only three rule texts across two versions. It cannot establish hidden-night accuracy. For multiple matching rules the implementation chooses DECLINE before HOLD before APPROVE and retains distinct fraud reasons in evaluation order. The supplied documents do not clearly specify that tie behavior.

## বাংলা ভিডিওর সংক্ষিপ্ত স্ক্রিপ্ট

“আমাদের API-তে প্রতিটি রাতের আলাদা হিসাব আছে। প্রথমে health endpoint দেখাচ্ছি। এবার practice replay চালাচ্ছি। ৪ নম্বর event আগে এলেও সার্ভিস ৩ নম্বরের জন্য অপেক্ষা করে। তাই একই টাকা দুইবার খরচ হয় না। নিয়ম বদলানোর পরও আগের দুইবার ব্যর্থ login-এর তথ্য থাকে। ৬ নম্বর transfer-এর সময় SIM বদলানোর ১৫ মিনিট হয়েছে। এই দুই তথ্যের জন্য ১৫ হাজার টাকা HOLD হয়। শুরুতে ব্যালান্স ছিল ৮০ হাজার, এখন খরচ করা যায় ৬৫ হাজার। শেষে replay-এর ফল দেখাচ্ছি।”
