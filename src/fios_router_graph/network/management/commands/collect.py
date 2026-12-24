"""`collect`: read the router and scan the network until stopped.

Two loops run side by side, each in its own thread:

- the sampler reads byte counters every 30 s (router API) or 10 s (UPnP);
- the scanner looks for devices every 5 minutes.

The router's admin password comes from --router-password-file or the
FRG_ROUTER_PASSWORD environment variable. Without it, only the WAN is
counted (over UPnP) and devices come from the scan alone.
"""

import logging
import os
import signal
import threading
import time

from django.core.management.base import BaseCommand, CommandError

from fios_router_graph import discovery
from fios_router_graph.network.collector import SCAN_SECONDS, Sampler, Scanner
from fios_router_graph.router import Router

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Read the router's counters and scan the network for devices, until stopped."

    def add_arguments(self, parser):
        parser.add_argument("--iface", help="LAN interface (default: the default route's)")
        parser.add_argument("--router", help="router address (default: the default gateway)")
        parser.add_argument(
            "--router-password-file",
            help="file holding the router's admin password (default: $FRG_ROUTER_PASSWORD)",
        )
        parser.add_argument(
            "--oui-file",
            default=discovery.DEFAULT_OUI_FILE,
            help="IEEE OUI list, for device vendors (default: %(default)s)",
        )
        parser.add_argument(
            "--once",
            action="store_true",
            help="scan once and sample for one interval, then exit",
        )

    def handle(self, *args, **options):
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

        lan = discovery.find_lan(options["iface"])
        host = options["router"] or lan.gateway
        password = self._password(options["router_password_file"])
        router = Router(host, password) if password else None
        if not router:
            log.info("no router password: counting the WAN over UPnP, devices from the scan")
        log.info("collecting on %s (%s, gateway %s)", lan.iface, lan.network, lan.gateway)

        sampler = Sampler(lan.iface, router, discovery.UpnpWan(host), discovery.iface_counters)
        scanner = Scanner(lan, router, discovery.load_oui(options["oui_file"]))

        try:
            if options["once"]:
                self._once(sampler, scanner)
            else:
                self._forever(sampler, scanner)
        finally:
            if router:
                router.logout()  # free one of the router's 5 admin sessions

    def _password(self, path):
        if path:
            try:
                with open(path) as f:
                    return f.read().strip()
            except OSError as e:
                raise CommandError(f"can't read the router password: {e}") from e
        return os.environ.get("FRG_ROUTER_PASSWORD", "")

    def _once(self, sampler, scanner):
        sampler.sample()  # the first reading of each counter is only a baseline
        scanner.scan()
        time.sleep(sampler.interval)
        for sample in sampler.sample():
            self.stdout.write(f"{sample.iface}: {sample.rx} bytes in, {sample.tx} bytes out")

    def _forever(self, sampler, scanner):
        stop = threading.Event()

        def every(seconds, task, name):
            """Run task() every seconds() seconds until stopped, surviving failures."""

            def loop():
                while not stop.is_set():
                    start = time.monotonic()
                    try:
                        task()
                    except Exception:
                        log.exception("%s failed", name)
                    stop.wait(max(1, seconds() - (time.monotonic() - start)))

            thread = threading.Thread(target=loop, name=name, daemon=True)
            thread.start()
            return thread

        threads = [
            every(lambda: sampler.interval, sampler.sample, "sampler"),
            every(lambda: SCAN_SECONDS, scanner.scan, "scanner"),
        ]
        # Stop cleanly on Ctrl+C or `systemctl stop` (SIGTERM).
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        try:
            while not stop.is_set():
                stop.wait(1)
        except KeyboardInterrupt:
            stop.set()
        log.info("stopping")
        for thread in threads:
            thread.join(timeout=30)
