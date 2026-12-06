# Oracle Always Free A1 Capacity Grabber

A polite, long-running retry loop that keeps trying to launch Oracle Cloud
Always Free `VM.Standard.A1.Flex` instances until the free allowance is
used up, then parks itself.

It does **not** create capacity. It only retries launch attempts at a
measured pace and stops the moment the free allowance is exhausted. Whether
and when Oracle releases capacity is entirely up to Oracle; no success rate
is promised, and past results do not predict future results.

## What it does

- Launches up to two 1 OCPU / 6 GB A1 instances (2 OCPU / 12 GB total),
  the Always Free A1 allowance.
- Paces launch attempts: 95 s launch-to-launch floor with a small
  one-sided jitter, derived from measured 429 behaviour (see the header
  comment in `grab.py`). It backs off on 429s instead of hammering the API.
- Guards the free tier: 2 OCPU / 12 GB memory / 200 GB total storage
  (boot + block volumes, including orphaned volumes). If a launch would
  exceed any guard, it is not attempted.
- Idempotent replays: each launch carries an idempotency retry token and
  the exact same request body is replayed after a transport failure, so a
  retry cannot silently launch a duplicate instance.
- Creates its own network on first run: a VCN, an internet gateway, a
  route table and a public subnet, then reuses them by name.
- Writes a sentinel file (`grab_done.json`) when the allowance is full and
  then idles instead of exiting, so a process supervisor keeps it parked
  without restarting the loop. Delete the sentinel or run with `--force`
  to resume.
- Self-tests included: `--selftest` (unit checks, no OCI calls) and
  `--mocktest` (main-loop regression on a virtual clock, no OCI calls).

## Requirements

- Python 3.9+ (uses `zoneinfo`).
- Oracle Cloud Infrastructure Python SDK (`pip install oci`).
- An OCI CLI config file at `~/.oci/config` with an API key. The script
  reads credentials only from that file (`oci.config.from_file`) and uses
  the tenancy from it as the compartment. **No credentials are stored in
  this script.**
- An Oracle Cloud tenancy with Always Free A1 capacity in the target
  region, and an SSH key pair (the script generates an ed25519 key pair
  in its working directory on first run if none exists).

## Usage

```bash
python3 grab.py              # normal run: grab capacity until full, then park
python3 grab.py --selftest   # unit-level self-checks, zero OCI calls
python3 grab.py --mocktest   # main-loop regression, zero OCI calls
python3 grab.py --report     # read-only: analyse grab.log
python3 grab.py --force      # ignore the grab_done.json sentinel and resume
python3 grab.py --no-park    # exit instead of parking when done
```

State lives in the working directory (`~/workspace/oracle` by default, see
`BASE` in the script): `grab_state.json`, `grab_success.json`,
`grab_done.json`, `grab.log`, `grab.lock`, `grab_metrics.jsonl`,
`preflight_cache.json`. Keep these files out of version control; the
included `.gitignore` already excludes them.

## Before you use it: change these

All of these are hard-coded constants in `grab.py` — edit them for your
own tenancy. Search for the names in the file:

| Constant | Current value | Meaning |
|---|---|---|
| `BASE` | `~/workspace/oracle` | Working directory for state, logs and the generated SSH key |
| `AD` | `fZVV:AP-SINGAPORE-2-AD-1` | Availability domain to launch into |
| `SHAPE` | `VM.Standard.A1.Flex` | Instance shape |
| `TARGETS` | `[(1, 6)]` | Per-instance shape (OCPU, GB): two 1C/6G instances fill the allowance |
| `FREE_OCPU_CAP` / `FREE_MEM_CAP` / `STORAGE_CAP_GB` | 2.0 / 12.0 / 200.0 | Always Free guards — do not raise these unless your allowance differs |
| `BOOT_GB` | 50 | Boot volume size per instance (GB) |
| `next_display_name` | `muse-engine`, `muse-engine-2` | Deterministic instance names (no random suffix: replays must reuse the exact request body) |
| `ensure_network` | `muse-net` / `muse-public` / `muse-igw` | VCN / subnet / internet gateway names it creates and reuses |
| `INTERVAL_MIN` | 95.0 s | Launch-to-launch floor — measured against Oracle's 429 threshold; raising it only slows the loop, lowering it invites 429s |

## Security notes

- The default security list opens SSH (port 22) to `0.0.0.0/0`. Narrow
  the source CIDR in `ensure_network` to your own IP before first use.
- The generated SSH private key (`engine_ssh` in the working directory)
  has no passphrase. Protect it like any other private key and never
  commit it. The `.gitignore` excludes it.
- The script never sends email and never contacts anything except the OCI
  API. (A separate mail notifier existed in the original deployment; it is
  not part of this package.)

## Test fixtures

The `--selftest` / `--mocktest` code contains obviously fake identifiers
(such as tenancy/instance IDs ending in `.mock` / `.test`) and the
documentation IP `203.0.113.7` (TEST-NET-3, RFC 5737). These are test
doubles, not real accounts, instances or addresses. No real OCID, key,
token, email address or public IP is present in this package.

## Cost warning

The guards are designed to keep usage inside Always Free, but they only
work if the numbers above match your tenancy's actual allowance. Verify
the allowance in the Oracle Cloud console first. If a guard is wrong, the
script can in principle launch billable capacity — check your usage and
billing after the first run.

## No warranty

Provided as-is, without warranty of any kind. The authors are not
responsible for cloud charges, API rate limiting, or account actions
resulting from its use. No license file is included yet; the repository
owner should add one before publishing.
