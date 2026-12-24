# fios-router-graph

Traffic graphs and a device list for a Verizon Fios router, which has no SNMP.
It reads the router's web admin API (or its UPnP counters, without the admin
password) and keeps the history in MongoDB.

Not affiliated with or endorsed by Verizon.

**Status:** early development; it only serves a placeholder page so far.

## Run

```bash
just install
just local
```

This starts a throwaway MongoDB with
[mongodb-runner](https://www.npmjs.com/package/mongodb-runner) when none is
running (needs Node.js), applies migrations and opens <http://127.0.0.1:8000/>.
Set `MONGODB_URI` to use your own MongoDB.

`fios-router-graph django <command>` runs any Django manage.py command, for
example `fios-router-graph django createsuperuser`.

## Test

```bash
just test
```

## Stack

Django with [django-mongodb-backend](https://www.mongodb.com/docs/languages/python/django-mongodb/current/).
