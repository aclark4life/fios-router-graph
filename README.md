# fios-router-graph

Traffic graphs and a device list for a Verizon Fios router, which has no SNMP.
It reads the router's web admin API (or its UPnP counters, without the admin
password) and keeps the history in MongoDB.

Not affiliated with or endorsed by Verizon.

**Status:** early development.

Docs, including a glossary of networking terms:
<https://fios-router-graph.readthedocs.io/>

## Run

```bash
just install
just local
```

This applies migrations and opens <http://127.0.0.1:8000/>: traffic graphs
for each router segment (day, week, month, year) and the device list. Run
`just collect` alongside it to fill them.

Set `MONGODB_URI` to use your own MongoDB. Otherwise, with nothing on
localhost:27017, every command shares one local MongoDB that
[mongodb-runner](https://www.npmjs.com/package/@mongodb-js/mongodb-runner) starts on
first use (needs Node.js) and keeps running until `just mongo-stop`.

`fios-router-graph django <command>` runs any Django manage.py command, for
example `fios-router-graph django createsuperuser`.

## Collect

```bash
export FRG_ROUTER_PASSWORD=...   # optional: the router's admin password
just collect-once                # one scan and one sample, to try it out
just collect                     # until stopped
```

`collect` reads the router's byte counters every 30 s and looks for devices
every 5 minutes: it ARPs every address on the subnet, then asks the router,
mDNS, UPnP and reverse DNS for their names. History is kept for 400 days.
A device that hasn't been online for 24 hours is forgotten, history and all,
until it comes back.

Without the admin password it counts only the WAN, over UPnP every 10 s, and
finds devices by the scan alone (no names for most, and none on the guest
network). The router allows 5 admin sessions; `collect` logs out when it stops.

Device vendors come from the IEEE OUI list at `/usr/share/ieee-data/oui.txt`
(Debian: `apt install ieee-data`); pass `--oui-file` for another path.

## Test

```bash
just test
```

## Stack

Django with [django-mongodb-backend](https://www.mongodb.com/docs/languages/python/django-mongodb/current/).
