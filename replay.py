"""Run the supplied practice night against an isolated, real HTTP server."""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from server import Handler, Server


def main(filename):
    with open(filename, encoding="utf8") as stream:
        night = json.load(stream)
    with Server(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        assert json.load(urlopen(base + "/health", timeout=2)) == {"status":"ok"}
        def check(delivery):
            request = Request(base + "/decide", json.dumps(delivery["event"]).encode(),
                              {"Content-Type":"application/json"})
            try:
                response = urlopen(request, timeout=8)
            except HTTPError as exc:
                response = exc
            with response:
                assert response.status == delivery["status"], response.status
                actual = json.load(response)
            for key, expected in delivery["body"].items():
                if key == "explanation":
                    assert isinstance(actual[key], str) and actual[key]
                else:
                    assert actual.get(key) == expected, (delivery["event"]["seq"], key, actual.get(key), expected)
        deliveries = night["deliveries"]
        with ThreadPoolExecutor(max_workers=32) as pool:
            i = 0
            while i < len(deliveries):
                row = deliveries[i]
                if row["wave"] == "seq":
                    check(row)
                    i += 1
                    continue
                order = night["waves"][row["block"]]["order"]
                batch = {d["event"]["seq"]:d for d in deliveries[i:i+len(order)]}
                futures = []
                for seq in order:
                    futures.append(pool.submit(check,batch[seq]))
                    time.sleep(0.03)
                for future in futures:
                    future.result()
                i += len(order)
        server.shutdown()
    print(f"PASS: /health and {len(deliveries)} practice deliveries")


if __name__ == "__main__":
    main(sys.argv[1])
