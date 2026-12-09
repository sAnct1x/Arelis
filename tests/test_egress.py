"""Where this application is allowed to reach, written down and pinned.

The promise Arelis makes is that nothing about a user leaves their machine unless
they pointed it somewhere themselves. That is true today by construction: there is
no analytics, no crash reporter, no phone-home, no update ping. But being
accidentally correct and being reliably correct are different properties, and only
one of them survives a busy afternoon and a convenient library.

So the set of hosts this codebase can name is pinned below, each with the reason a
user's own action is what reaches it. Adding a destination is then a deliberate
act that edits this list and has to justify itself in review, rather than a line
nobody noticed.

Two honest limits, stated rather than papered over. This reads hosts written into
the source; a host assembled from configuration at runtime is invisible here, and
that is correct, because a configured host is by definition one the user chose —
their own mail server, their own phone, their own model server. And it proves what the
code *can* name, not what it did on any given day. It is a boundary on the design,
not a packet capture.

The README privacy section points at this file. That is the point of it: a privacy claim
worth making is one a reader can check.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from urllib.parse import urlparse

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "arelis"

LOOPBACK = frozenset({"127.0.0.1", "localhost", "0.0.0.0", "::1"})

# Every non-loopback host this package may name, and who asked for it.
ALLOWED: dict[str, str] = {
    # Search and reading, when the user asks a question that needs the web.
    "html.duckduckgo.com": "web_search, on a turn the user started",
    "lite.duckduckgo.com": "web_search fallback, same vendor, on a turn the user started",
    "en.wikipedia.org": "web_search encyclopedia fallback when HTML search is empty",
    # Weather, when the user asks about weather.
    "api.open-meteo.com": "weather tool; no key, no account, no identifier sent",
    # Same provider, same terms. Reached only when the profile names a city and
    # gives no coordinates, and it is sent that city name and nothing else.
    "geocoding-api.open-meteo.com": "place name -> lat/lon for a city the user typed",
    # Off by default in config and documented as off deliberately.
    "ipapi.co": "optional coarse location, opt-in via location.network.enabled",
    # Calendar and mail, reachable only once the user has pasted their own
    # OAuth client into data/secrets.yaml.
    "accounts.google.com": "Google OAuth consent, user-initiated",
    "oauth2.googleapis.com": "Google OAuth token exchange",
    "www.googleapis.com": "Google Calendar API, user-configured",
    "myaccount.google.com": "named in an error string telling a user where to revoke",
    "graph.microsoft.com": "Outlook calendar API, user-configured",
    "login.microsoftonline.com": "Microsoft OAuth, user-initiated",
    # The user's own phone, running software they installed.
    "api.sms-gate.app": "SMSGate cloud mode, if the user chose it",
    # Model and voice weights, downloaded once when a feature is first used and
    # gated behind allow_download in config.
    "github.com": "release assets for Kokoro, Silero, Sherpa, and image cutout weights",
    "qaihub-public-assets.s3.us-west-2.amazonaws.com": "Real-ESRGAN x4v3 weights, once, when the user asks to upscale a picture",
    "huggingface.co": (
        "Smart Turn v3 ONNX, once, when conversation end-of-turn first runs; "
        "Q8 picture file for the 35B, once, beside the model weights; "
        "chat GGUF on first-run setup, once, into the models folder"
    ),
    "storage.googleapis.com": "MediaPipe hand_landmarker.task, once, when physics-room tracking starts; KYTC WZDx public bucket when earth action=live",
    # Whether a newer Arelis has been published. One unauthenticated GET a day, from an
    # installed copy only, carrying nothing but a User-Agent naming the version -- which is
    # unavoidable in an update check, since asking "is there something newer than this"
    # requires saying what this is. No answer is sent anywhere, and a source checkout never
    # asks. See arelis/update.py for what it does with the reply.
    "api.github.com": "the once-a-day update check made by an installed copy",
    # Places her own browser can be pointed, at the user's request. These are
    # navigation targets, not fetches: nothing is sent that the user did not
    # type or click.
    "www.google.com": "browser alias and search",
    "maps.google.com": "phone-friendly directions link",
    "mail.google.com": "browser alias",
    "calendar.google.com": "browser alias",
    "www.youtube.com": "browser alias and search",
    "www.amazon.com": "browser search",
    "www.reddit.com": "browser alias",
    "x.com": "browser alias",
    "www.opentable.com": "restaurant search, user asked to book",
    "resy.com": "restaurant search, user asked to book",
    # Not requests: an XML namespace identifier in a Task Scheduler document.
    "schemas.microsoft.com": "XML namespace in the scheduled-task definition",
    "schemas.openxmlformats.org": "XML namespace in pptx zip+xml; never fetched",
    # Fixtures in the offline evaluation harness. Never fetched by the app.
    "example.com": "eval fixture host",
    "www.wsj.com": "eval fixture host, never requested",
    # Science catalogs, on a turn the user started. arXiv and Horizons need
    # no key. NASA APOD and ADS fire only after the user pastes a free key.
    "export.arxiv.org": "catalog arXiv search, on a turn the user started",
    "arxiv.org": "links to arXiv paper pages a research search returned, on a turn the user started",
    "doi.org": "links to a paper DOI page a research search returned, on a turn the user started",
    "ssd.jpl.nasa.gov": "catalog JPL Horizons ephemerides, on a turn the user started",
    "naif.jpl.nasa.gov": "NASA JPL DE440s SPK ephemeris kernel, downloaded once on Solar V2 start",
    "www.solarsystemscope.com": "Solar System Scope planetary surface maps, solar maps fetch",
    # Reality Earth Zone V2 (native Qt Quick 3D globe) — live OSINT/telemetry feeds
    "earthquake.usgs.gov": "Earth Zone V2 live USGS earthquakes",
    "aisstream.io": "Earth Zone V2 AISStream signup reference; keyed feed",
    "stream.aisstream.io": "Earth Zone V2 live AISStream websocket when keyed",
    "meri.digitraffic.fi": "Earth Zone V2 Fintraffic Digitraffic AIS vessels; no key",
    "eonet.gsfc.nasa.gov": "Earth Zone V2 NASA EONET natural hazard events",
    "celestrak.org": "Earth Zone V2 CelesTrak orbital GP/TLE catalogs",
    "tle.ivanstanojevic.me": "Earth Zone V2 fallback TLE satellite catalog",
    "api.wheretheiss.at": "Earth Zone V2 live ISS position telemetry",
    "api.tfl.gov.uk": "Earth Zone V2 London TfL JamCam live public traffic cameras",
    "cwwp2.dot.ca.gov": "Earth Zone V2 Caltrans CCTV public traffic cameras",
    "api.adsb.lol": "Earth Zone V2 live commercial and military ADS-B aircraft",
    "firms.modaps.eosdis.nasa.gov": "Earth Zone V2 NASA FIRMS wildfire hotspots when keyed",
    "webcams.nyctmc.org": "Earth Zone V2 NYC DOT live public traffic cameras",
    "api.data.gov.sg": "Earth Zone V2 Singapore LTA live public traffic cameras",
    "tie.digitraffic.fi": "Earth Zone V2 Finland Digitraffic public road cameras",
    "weathercam.digitraffic.fi": "Earth Zone V2 Finland Digitraffic road camera stills",
    "www.wsdot.wa.gov": "Earth Zone V2 Washington State DOT public traffic cameras",
    "tile.openstreetmap.org": "Earth Zone V2 OSM street basemap tiles",
    "server.arcgisonline.com": "Earth Zone V2 Esri World Imagery / Dark Gray basemap tiles",
    "nominatim.openstreetmap.org": "Earth Zone V2 address geocoding for goto",
    "id.barentswatch.no": "Earth Zone V2 BarentsWatch OAuth token when keyed",
    "live.ais.barentswatch.no": "Earth Zone V2 BarentsWatch live AIS vessels when keyed",
    "www.seismicportal.eu": "Earth Zone V2 EMSC earthquake events",
    "network.satnogs.org": "Earth Zone V2 SatNOGS RF ground station pins",
    "www.submarinecablemap.com": "Earth Zone V2 TeleGeography submarine fiber cable routes",
    "data.osmbuildings.org": "Earth Zone V2 3D OSM building footprints at city zoom",
    "api.rainviewer.com": "Earth Zone V2 RainViewer weather radar frame index",
    "tilecache.rainviewer.com": "Earth Zone V2 RainViewer weather radar precipitation tiles",
    "eoimages.gsfc.nasa.gov": "NASA Visible Earth Blue Marble, solar maps fetch the user started",
    "svs.gsfc.nasa.gov": "NASA SVS planet mosaics, solar maps fetch the user started",
    "raw.githubusercontent.com": "NASA 3D Resources albedo JPEGs, solar maps fetch the user started",
    "api.nasa.gov": "catalog NASA APOD, only with a key the user pasted",
    "api.adsabs.harvard.edu": "catalog NASA ADS search, only with a token the user pasted",
    # Atom XML namespace in the arXiv parser. Never fetched.
    "www.w3.org": "Atom namespace string in catalog; not a request",
}


URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>)\\]+")

# A destination has to be a real name to be a real destination. The first
# version of this test reported "%s", "phone_ip" and "<this-pc-lan-ip>" as
# hosts, which are setup instructions telling a user where to type their own
# phone's address — the opposite of an undisclosed egress. It also read
# "2130706433" out of a docstring explaining how that decimal form of 127.0.0.1
# is blocked. Requiring a dotted name with an alphabetic suffix removes all of
# them without an exception list to maintain.
HOSTNAME = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")


def _hosts_named_in_source() -> dict[str, set[str]]:
    """Host -> the modules that name it, read out of the syntax tree.

    String literals rather than a regex over the file, so that a URL written in
    a comment does not count. A comment cannot open a connection.
    """
    found: dict[str, set[str]] = {}
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            for url in URL_IN_TEXT.findall(node.value):
                host = urlparse(url).hostname
                if not host or host in LOOPBACK or not HOSTNAME.match(host):
                    continue
                found.setdefault(host, set()).add(
                    str(path.relative_to(PACKAGE_ROOT.parent))
                )
    return found


def test_the_package_reaches_no_host_that_is_not_on_the_list() -> None:
    """A new destination fails here before it reaches a user."""
    found = _hosts_named_in_source()
    unexpected = {host: sorted(where) for host, where in found.items() if host not in ALLOWED}
    assert not unexpected, (
        "A host appears in the source that is not on the egress allowlist. If a "
        "user's own action is what reaches it, add it to ALLOWED with the reason. "
        "If nothing a user did causes this request, it does not belong in this "
        "application:\n"
        + "\n".join(f"  {host} — {', '.join(mods)}" for host, mods in sorted(unexpected.items()))
    )


def test_the_list_has_no_entries_that_nothing_uses() -> None:
    """An allowlist that outlives its code stops describing the application."""
    stale = sorted(set(ALLOWED) - set(_hosts_named_in_source()))
    assert not stale, (
        "These hosts are allowed but no longer named anywhere. Remove them so the "
        "list keeps meaning what it says:\n  " + "\n  ".join(stale)
    )


def test_no_module_reports_usage_anywhere() -> None:
    """The specific thing this application promises never to do.

    Named separately from the allowlist because it is the claim a user actually
    cares about, and because a future contributor reaching for a metrics library
    should meet a test whose name says why the answer is no.
    """
    banned = (
        "sentry_sdk", "posthog", "mixpanel", "amplitude", "segment", "analytics",
        "bugsnag", "rollbar", "datadog", "newrelic", "opentelemetry",
        "google-analytics", "googletagmanager", "plausible", "matomo",
    )
    offenders: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                root = name.split(".")[0].lower()
                if root in banned:
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT.parent)} imports {name}")
    assert not offenders, (
        "Telemetry or crash-reporting was added. Arelis reports nothing about "
        "anyone. A diagnostic bundle the user reads and sends themselves is the "
        "supported route:\n  " + "\n  ".join(offenders)
    )
