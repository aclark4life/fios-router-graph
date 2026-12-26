Overview
========

Home routers usually report their traffic over :term:`SNMP`, which graphing
tools like MRTG read. Verizon Fios routers don't offer SNMP, so it's hard to
see how much a household downloads, which part of the network the traffic is
on, or which devices are connected. fios-router-graph collects that
information another way and shows it on one web page.

How it works
------------

It has two parts:

``collect``
   Runs on any Linux or macOS computer on the home :term:`LAN` and stores
   what it finds in MongoDB. It does two jobs:

   - **Traffic.** Reads the router's :term:`byte counters <byte counter>` and
     stores how many bytes each :term:`segment` moved since the last
     reading. It also counts the computer's own :term:`interface`.
   - **Devices.** Every 5 minutes, :term:`ARPs <ARP>` every address in the
     :term:`subnet` to see who's online, then looks up names from the router,
     :term:`mDNS`, :term:`UPnP` and :term:`reverse DNS`, and vendors from
     the :term:`OUI` list.

The web page
   A Django site that draws graphs from the stored history.

What it can read depends on whether you give it the router's admin password
(``FRG_ROUTER_PASSWORD``):

.. list-table::
   :header-rows: 1
   :stub-columns: 1

   * -
     - With the admin password
     - Without it
   * - Traffic source
     - The router's web admin API, every 30 s
     - The router's :term:`UPnP` counters, every 10 s
   * - Segments graphed
     - :term:`WAN`, each Wi-Fi :term:`band`, :term:`Ethernet`, :term:`coax`
     - The :term:`WAN` only
   * - Device names
     - The names the router knows, plus the other sources
     - Only from :term:`mDNS`, :term:`UPnP` and :term:`reverse DNS`; many
       devices have none
   * - :term:`Guest network`
     - Listed
     - Not seen
   * - Wi-Fi details
     - :term:`Signal <RSSI>`, :term:`link rate` and :term:`airtime`
     - None

The router allows only 5 admin sessions at once, so ``collect`` uses one
and logs out when it stops.

What the page shows
-------------------

- **Tiles:** download and upload speed now (the last 90 seconds), the amount
  downloaded and uploaded since midnight, and how many devices are online.
- **Traffic graph:** download and upload :term:`bit rate` for any
  :term:`segment`, over a day, week, month or year. Each point averages
  5 minutes, 30 minutes, 2 hours or a day, as MRTG's graphs do.
- **Devices:** how many were online over time, and a table of every device
  with its name, vendor, :term:`IP address`, :term:`MAC address` and how
  it's connected. Click a device for its own history.

History
-------

Traffic and device history are kept for 400 days. A device that hasn't been
online for 24 hours is forgotten, history and all, until it comes back.

Getting started
---------------

.. code-block:: bash

   just install
   just local                      # migrate, start the server, open the page
   export FRG_ROUTER_PASSWORD=...  # optional
   just collect                    # in another terminal, until stopped

Set ``MONGODB_URI`` to use your own MongoDB. Otherwise every command shares
one local MongoDB that `mongodb-runner
<https://www.npmjs.com/package/@mongodb-js/mongodb-runner>`_ starts on first use (it
needs Node.js); ``just mongo-stop`` stops it.

Device vendors come from the IEEE OUI list at ``/usr/share/ieee-data/oui.txt``
(on Debian, ``apt install ieee-data``); pass ``--oui-file`` to ``collect``
for another path.
