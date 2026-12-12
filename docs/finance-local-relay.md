# Yahoo through a host-side finance relay

This deployment reaches Yahoo Finance through a relay that runs on the same
host, because the machine's own egress IP is blocked by Yahoo (every request
answers `429 Too Many Requests`, from any resolver and any Yahoo edge IP). The
relay itself lives outside this repo — see the `mimo-relay` repo, `docs/finance-local-intercept.md`.

Nothing here is needed for a default install; without it the app talks to Yahoo
directly and works as long as the egress IP is not blocked.

## The chain

```
backend container / sandbox container
        │  DNS or /etc/hosts pins query[12].finance.yahoo.com → host gateway
        ▼
host :443  (OpenResty, wildcard listen + ssl_preread on SNI → :7443)
        │  TLS terminated with the finance-relay local CA
        ▼
finance-relay :19543  (worker tier → Cloudflare Worker → Yahoo, or direct tier)
```

Two properties make this work and are easy to break:

* The client must **trust the relay's local CA**. The relay terminates TLS for
  real Yahoo hostnames, so the certificate is locally issued.
* The client must **resolve the hostnames to the host gateway**, not to Yahoo's
  edge IPs (a container's `127.0.0.1` is itself; the gateway is the host).

The relay is transparent: it forwards paths, query strings and headers as-is,
so yfinance/akshare need no code change.

## What this repo configures

Containers come from two different places, so the same routing is declared twice.

**Compose services** (`docker-compose.local.yml`, symlinked to
`docker-compose.override.yml` so it loads automatically): backend gets the two
`extra_hosts` entries, the three CA environment variables, and the host trust
bundle mounted over both `/etc/ssl/certs/ca-certificates.crt` and the venv's
`certifi/cacert.pem` — `src/server/app/setup.py` pins SSL to `certifi.where()`,
so the system bundle alone is not enough.

**Sandbox containers** are created by the backend through the Docker API
(`src/ptc_agent/core/sandbox/providers/docker.py`) and never read compose. The
same routing is declared in `agent_config.yaml` under `sandbox.docker`
(`extra_hosts` + `volumes`), merged into the container's `ExtraHosts` at create
time. Change one side without the other and the sandboxes silently fall back to
direct egress, where Yahoo answers 429.

The `certifi` mount path in `agent_config.yaml` names the sandbox image's Python
(`/usr/local/lib/python3.12/dist-packages/certifi/cacert.pem`). If
`Dockerfile.sandbox` moves to another Python version, that path has to move with
it, or requests/akshare inside the sandbox fail with
`self-signed certificate in certificate chain`.

## Host prerequisites

Not managed by this repo, but the config here is meaningless without them:

* `/etc/hosts` (and the cloud-init template, or cloud-init rewrites it) maps the
  Yahoo hostnames to `127.0.0.1` for host-local clients.
* OpenResty listens `:443`, routes by SNI (`ssl_preread` → `:7443`), and its
  certificate for those hostnames is signed by the local CA.
* The local CA is installed in the host trust store
  (`/usr/local/share/ca-certificates/`, then `update-ca-certificates`) — that is
  why mounting the host bundle is enough to trust the relay.
* `finance-relay` is running and its worker tier is healthy; the status page is
  `http://127.0.0.1:19544/status`.

## Verifying

```bash
# backend: 200 through the relay (remote_ip is the host gateway)
docker compose exec backend curl -so /dev/null -w '%{http_code} %{remote_ip}\n' \
  -A 'Mozilla/5.0 Chrome/131' \
  'https://query1.finance.yahoo.com/v8/finance/chart/AAPL?range=1d&interval=1d'

# sandbox: same, from inside the sandbox container; expect rows, not YFRateLimitError
docker exec <sandbox-container> python -c \
  "import yfinance as yf; print(len(yf.Ticker('AAPL').history(period='5d')))"
```

Both should return `200` / a row count. `429` means the request went direct;
`SSL: CERTIFICATE_VERIFY_FAILED` means the CA mount is missing.
