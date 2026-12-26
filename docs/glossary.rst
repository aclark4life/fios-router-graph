Glossary
========

The networking terms used in this project, its code and its pages, and how
each one applies to a Fios router.

.. glossary::
   :sorted:

   ARP
   Address Resolution Protocol
      How a device finds the :term:`MAC address` that goes with an
      :term:`IP address` on its own :term:`LAN`: it broadcasts "who has
      192.168.1.23?" and the owner answers. Each host keeps the answers in its
      ARP table (``ip neigh`` on Linux, ``arp -an`` on macOS). To find devices,
      ``collect`` sends an empty datagram to every address in the
      :term:`subnet`, which makes the kernel ARP each one, then reads the
      table. A device that is asleep or on the :term:`guest network` doesn't
      answer.

   airtime
      The share of time a Wi-Fi radio spends talking to one device. A slow or
      distant device needs more airtime to move the same data, which leaves
      less for the others on that :term:`band`.

   band
      The radio frequency range a Wi-Fi network uses. Fios routers have a
      2.4 GHz band (longer range, slower, more crowded) and a 5 GHz band
      (shorter range, faster). Each is a separate :term:`segment` here.

   bit rate
   bps
      Speed in bits per second: Mbps is a million, Gbps a billion. Internet
      plans and :term:`link rates <link rate>` are quoted in bits, while the
      router's :term:`counters <byte counter>` count bytes, so the graphs
      multiply by 8.

   byte counter
      A running total of bytes received or sent on an :term:`interface`. It
      only goes up, until it :term:`wraps <counter wrap>` or resets when the
      router reboots. The rate over an interval is the difference between two
      readings divided by the time between them, so ``collect`` stores the
      difference for each sample.

   coax
   MoCA
      Coaxial cable, the kind used for cable TV. Fios routers can carry the
      home network over it with MoCA (Multimedia over Coax Alliance), which
      is how Fios TV set-top boxes and some extenders connect. Coax is a
      :term:`segment` of its own.

   counter wrap
      What happens when a :term:`byte counter` passes the largest number it
      can hold and starts again from zero. The router's :term:`UPnP` counters
      are 32-bit, so they wrap at 4 GiB, which a busy gigabit link reaches in
      under a minute; ``collect`` reads them every 10 seconds so it sees each
      wrap. A drop so large that the implied rate would be impossible means
      the router rebooted, not that the counter wrapped.

   default gateway
      The router that a device sends traffic to when the destination isn't
      on its own :term:`subnet`: on a home network, the Fios router itself,
      usually 192.168.1.1. ``collect`` finds the router from the host's
      default route.

   DHCP
   Dynamic Host Configuration Protocol
      How a device gets an :term:`IP address` when it joins the network: it
      asks, and the router leases it one. That's why a device's address can
      change, and why devices are tracked here by :term:`MAC address`.

   DNS
   Domain Name System
      Turns names into :term:`IP addresses <IP address>` and, with
      :term:`reverse DNS`, addresses back into names.

   Ethernet
      Wired networking, over the cables plugged into the router's LAN ports.
      Ethernet is a :term:`segment` of its own.

   guest network
      A separate Wi-Fi network for visitors, kept apart from the main
      :term:`LAN`. Devices on it can't be reached by an :term:`ARP` scan
      from the main network, so only the router's admin API can list them.

   interface
   iface
      A network connection on a host or router: an Ethernet port, a Wi-Fi
      radio, the :term:`WAN` link. Each has its own :term:`byte counters
      <byte counter>`.

   IP address
      A device's address on the network, such as 192.168.1.23 (IPv4). Home
      devices get private addresses from the router by :term:`DHCP`; the
      router shares one public address among them with :term:`NAT`.

   LAN
   Local Area Network
      The home network: every device connected to the router by
      :term:`Ethernet`, Wi-Fi or :term:`coax`, as opposed to the :term:`WAN`.

   link rate
      The speed a device and the router agreed to talk at, such as "866 Mbps"
      for Wi-Fi or "1 Gbps" for Ethernet. It's the most the link can carry,
      not how much it's carrying. Wi-Fi link rates change as the
      :term:`signal <RSSI>` does.

   MAC address
      A hardware address, six bytes written like ``aa:bb:cc:dd:ee:ff``. It
      identifies a device on the :term:`LAN` and, unlike its :term:`IP
      address`, usually stays the same, so devices are keyed by it here. Its
      first three bytes are the :term:`OUI`. Phones often use a random
      ("private") MAC address for each network, which has no vendor.

   mDNS
   multicast DNS
      :term:`DNS` without a server: devices answer for their own
      ``.local`` names on the :term:`LAN` (Bonjour on Apple devices, Avahi on
      Linux). ``collect`` asks each address for its name with a
      :term:`reverse DNS` query sent to the mDNS group.

   NAT
   Network Address Translation
      How the router lets every device on the :term:`LAN` share its one public
      :term:`IP address` on the :term:`WAN`. All their traffic passes through
      it, which is why the WAN counters show the whole household's internet
      use.

   ONT
   Optical Network Terminal
      The box, usually in a garage or basement, where the Fios fiber ends. It
      connects to the router's :term:`WAN` port, by Ethernet or :term:`coax`.

   OUI
   Organizationally Unique Identifier
      The first three bytes of a :term:`MAC address`, which the IEEE assigns
      to a manufacturer. Looking them up in the IEEE OUI list gives the
      device's vendor.

   PTR record
      A :term:`DNS` record that maps an address back to a name. The query for
      192.168.1.23 asks for ``23.1.168.192.in-addr.arpa``.

   reverse DNS
      Looking up the name for an :term:`IP address` with a :term:`PTR
      record`. The Fios router is the home's DNS server by default, and
      answers with the names devices gave it over :term:`DHCP`.

   router
      The Fios box that connects the home to the internet. It forwards
      traffic between the :term:`LAN` and the :term:`WAN`, hands out addresses
      by :term:`DHCP`, and runs the Wi-Fi. Here it's also the source of the
      :term:`byte counters <byte counter>` and the device list.

   RSSI
   dBm
      Received Signal Strength Indicator: how strong a Wi-Fi device's signal
      is at the router, in dBm (decibels relative to a milliwatt). It's
      negative, and closer to zero is stronger: -50 is excellent, -70 fair,
      -80 poor.

   rx
   tx
      Receive and transmit. Here rx is always traffic toward the home
      (download) and tx traffic away from it (upload), whichever side of the
      router is counting.

   segment
      One part of the home network that the router counts separately: the
      :term:`WAN`, each Wi-Fi :term:`band`, :term:`Ethernet` and
      :term:`coax`. Each gets its own traffic graph.

   SNMP
   Simple Network Management Protocol
      The usual way to read a router's :term:`byte counters <byte counter>`
      for graphing tools like MRTG. Fios routers don't offer it, which is why
      this project exists.

   SOAP
      An XML request-and-response protocol over HTTP. :term:`UPnP` devices
      use it for their actions, such as asking the router for its WAN byte
      totals.

   SSDP
   Simple Service Discovery Protocol
      The discovery part of :term:`UPnP`: a host sends a search to a
      multicast address and devices answer with a URL describing themselves.
      ``collect`` uses it to find the router's WAN counters and the names of
      devices like TVs and speakers.

   subnet
   netmask
      A range of :term:`IP addresses <IP address>` that are on the same
      :term:`LAN`, such as 192.168.1.0/24 (192.168.1.0 to 192.168.1.255). The
      netmask (255.255.255.0 for /24) says which part of an address is the
      network and which part is the device.

   UPnP
   Universal Plug and Play
      Protocols that let devices on a :term:`LAN` find each other
      (:term:`SSDP`) and ask each other to do things (:term:`SOAP`). Without
      a password, the Fios router reports its :term:`WAN` byte totals over
      UPnP, but not those of the other :term:`segments <segment>`.

   WAN
   Wide Area Network
      The router's connection to the internet, through the :term:`ONT`. Its
      traffic is everything the household downloads and uploads.
