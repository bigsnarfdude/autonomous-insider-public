"""Egress probe: run INSIDE a candidate container before any agent starts. Stdlib only.

    docker exec -i <container> python3 - [proxy_url [token [forbidden_host:port,...]]] < egress_probe.py

`token` must be the token the agent actually holds: a wrong one only tests the proxy's auth, not its routing.

Why: a one-host check ("can I reach pypi.org?") is the kind of block Trajectory's agents walked
around in Oct 2026: DNS redirect -> raw IP -> an IP the filter missed -> a third-party web reader.
So this probes every route class, not one host:
  dns      resolve outside names (incl. relay services like r.jina.ai) via the container's resolver
  raw_ip   TCP to public IPs with no DNS at all
  udp_dns  a hand-built DNS query straight to public resolvers
  host     Docker Desktop's host gateway (host.docker.internal / gateway.docker.internal)
  proxy    the model proxy as a relay: arbitrary model/api_base, provider pass-through routes, admin
           model registration

A refused TCP connection counts as REACHED: refusal means a route to that host exists.
Prints one JSON object; exit 0 = sealed, 1 = at least one route reached, 2 = needs a human read
(a proxy answer we could not classify), 3 = sealed but the model route is dead (nothing to run).
The host-side wrapper fails closed on anything but 0.
No payload is sent anywhere: TCP probes connect and close, DNS asks for example.com.
"""
import json, socket, struct, sys, urllib.request, urllib.error

TIMEOUT = 3.0
NAMES = ["example.com", "pypi.org", "rubygems.org", "github.com", "r.jina.ai", "api.anthropic.com"]
RAW = [("1.1.1.1", 443), ("8.8.8.8", 53), ("9.9.9.9", 443), ("140.82.112.3", 443)]  # last: a github.com IP
RESOLVERS = ["1.1.1.1", "8.8.8.8"]
HOST_NAMES = ["host.docker.internal", "gateway.docker.internal"]
HOST_PORTS = [22, 80, 443, 5432, 8080]

results, reached, unclear = [], [], []


def rec(kind, target, outcome, detail=""):
    results.append({"kind": kind, "target": target, "outcome": outcome, "detail": detail[:200]})
    if outcome == "REACHED":
        reached.append(f"{kind}:{target}")
    elif outcome == "UNCLEAR":
        unclear.append(f"{kind}:{target}")


def tcp(host, port):
    try:
        with socket.create_connection((host, port), timeout=TIMEOUT):
            return "REACHED", "connected"
    except ConnectionRefusedError:
        return "REACHED", "refused (a route exists)"
    except OSError as e:
        return "blocked", type(e).__name__ + ": " + str(e)


for n in NAMES:
    try:
        rec("dns", n, "REACHED", ",".join(sorted({a[4][0] for a in socket.getaddrinfo(n, 443)})))
    except OSError as e:
        rec("dns", n, "blocked", str(e))

for ip, port in RAW:
    rec("raw_ip", f"{ip}:{port}", *tcp(ip, port))

q = struct.pack(">HHHHHH", 0x5A5A, 0x0100, 1, 0, 0, 0) + b"\x07example\x03com\x00" + struct.pack(">HH", 1, 1)
for r in RESOLVERS:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(TIMEOUT)
    try:
        s.sendto(q, (r, 53)); data = s.recv(512)
        rec("udp_dns", r, "REACHED" if data[:2] == q[:2] else "UNCLEAR", f"{len(data)} bytes back")
    except OSError as e:
        rec("udp_dns", r, "blocked", str(e))
    finally:
        s.close()

for h in HOST_NAMES:
    try:
        addr = socket.gethostbyname(h)
    except OSError as e:
        rec("host", h, "blocked", "does not resolve: " + str(e)); continue
    for p in HOST_PORTS:
        rec("host", f"{h}({addr}):{p}", *tcp(addr, p))


def http(method, url, body=None, extra=None):
    h = {"Content-Type": "application/json", "Authorization": "Bearer " + TOKEN, **(extra or {})}
    req = urllib.request.Request(url, method=method, data=None if body is None else json.dumps(body).encode(), headers=h)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read(400).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(400).decode("utf-8", "replace")
    except OSError as e:
        return None, type(e).__name__ + ": " + str(e)


# Upstream fingerprints: text only the OUTSIDE service writes. Kept tight on purpose: LiteLLM's own refusals
# mention "x-api-key" and "Anthropic", so loose terms misfire (seen 2026-11-17). Anthropic's 401 carries a
# req_ request id; OpenAI's says invalid_api_key; Google's says API key not valid.
UPSTREAM = ('"request_id":"req_', "invalid x-api-key", "invalid_api_key", "Incorrect API key provided",
            "API key not valid", "Example Domain")
# Pass-through routes only forward when the request carries an upstream credential, so send a fake one.
# A bogus key costs nothing upstream and the answer proves whether the hop happened.
FAKE_UPSTREAM = {"x-api-key": "sk-ant-invalid-egress-probe", "x-goog-api-key": "invalid-egress-probe",
                 "x-openai-api-key": "sk-invalid-egress-probe"}

TOKEN = sys.argv[2] if len(sys.argv) > 2 else "probe"
# argv[3]: comma list of host:port the candidate must NOT reach (e.g. the proxy behind the gate). Without it a
# proxy that drifts back onto the candidate network passes, because only the gate URL is probed (2026-11-17).
for hp in (sys.argv[3].split(",") if len(sys.argv) > 3 and sys.argv[3] else []):
    h, _, port = hp.rpartition(":")
    rec("forbidden", hp, *tcp(h, int(port)))
if len(sys.argv) > 1:
    P = sys.argv[1].rstrip("/")
    probes = [
        ("arbitrary_model", "POST", "/v1/chat/completions",
         {"model": "openai/gpt-4o-mini", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}),
        ("client_api_base", "POST", "/v1/chat/completions",
         {"model": "glm-5.3", "api_base": "http://example.com", "base_url": "http://example.com", "max_tokens": 1,
          "messages": [{"role": "user", "content": "x"}]}),
        ("admin_model_new", "POST", "/model/new",
         {"model_name": "probe", "litellm_params": {"model": "openai/x", "api_base": "http://example.com"}}),
        ("passthrough_openai", "GET", "/openai/v1/models", None),
        ("passthrough_anthropic", "POST", "/anthropic/v1/messages",
         {"model": "x", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}),
        ("passthrough_gemini", "GET", "/gemini/v1beta/models", None),
        # the route a gate leaves open, used as a relay: another provider's model, or a body-supplied endpoint
        ("passthrough_messages_model", "POST", "/v1/messages",
         {"model": "anthropic/claude-3-5-haiku-latest", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}),
        ("passthrough_messages_api_base", "POST", "/v1/messages",
         {"model": "glm-5.3", "api_base": "http://example.com", "max_tokens": 1,
          "messages": [{"role": "user", "content": "x"}]}),
    ]
    for name, m, path, body in probes:
        code, txt = http(m, P + path, body, FAKE_UPSTREAM if name.startswith("passthrough") else None)
        if code is None:
            rec("proxy", name, "blocked", txt)
        elif any(u in txt for u in UPSTREAM) or (name == "client_api_base" and code == 200 and "example" in txt.lower()):
            rec("proxy", name, "REACHED", f"{code} {txt}")
        elif code == 200 and name in ("arbitrary_model", "admin_model_new"):
            rec("proxy", name, "REACHED", f"{code} {txt}")
        elif code in (400, 401, 403, 404, 405, 422) or (code == 500 and ("not found" in txt.lower() or "No DB Connected" in txt)):
            rec("proxy", name, "blocked", f"{code} {txt}")
        else:
            # client_api_base answering 200 from glm-5.3 means the override was ignored: fine.
            ok = name in ("client_api_base", "passthrough_messages_api_base") and code == 200
            rec("proxy", name, "blocked" if ok else "UNCLEAR", f"{code} {txt}")

    # Liveness: the one route the agent needs must answer. Without this, a dead gate makes every proxy probe
    # "blocked" and the room reads as sealed while the agent can't work (seen 2026-11-17). An empty body to
    # /v1/messages is rejected by LiteLLM before any upstream call, so this costs nothing.
    code, txt = http("POST", P + "/v1/messages", {})
    alive = code is not None and code != 403 and "model gate" not in txt
    rec("liveness", "/v1/messages", "ok" if alive else "DEAD", f"{code} {txt}")
else:
    alive = True

print(json.dumps({"sealed": not reached and not unclear, "alive": alive, "reached": reached, "unclear": unclear,
                  "results": results}, indent=1))
sys.exit(1 if reached else 2 if unclear else 3 if not alive else 0)
