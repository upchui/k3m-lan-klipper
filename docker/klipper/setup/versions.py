"""Which update fits this printer? Knows Rinkhals' list of Anycubic's firmware, the releases of Rinkhals,
and which firmware each of them supports. decide() is the rule, look() gets the lists from the internet.

A firmware that Rinkhals does not know leaves the printer without Rinkhals, so also without SSH and
without the tunnel. So a new firmware is only offered together with a release that supports the old and the
new one: it goes first, and has to start with both.

GitHub is asked without a login, and gets nothing but the question.
"""
import json
import os
import re
import urllib.error
import urllib.request

RAW = "https://raw.githubusercontent.com/rinkhals-community/"
FIRMWARES = RAW + "Rinkhals.Firmwares/refs/heads/main/manifests-anycubic/manifest-%s.json"
RELEASES = "https://api.github.com/repos/rinkhals-community/Rinkhals/releases?per_page=30"
# The project of Rinkhals has copies of Anycubic's packages for this model
MIRROR = "https://rinkhals.firmwareforge.org/firmware/Kobra%%203%%20Max/K3M_%s.swu"
SUPPORTED = RAW + "Rinkhals/%s/files/3-rinkhals/manifest.json"
# Rinkhals has no release for the Kobra 3 Max V2 yet, so there is nothing to offer for it
PACKAGES = {"K3M": "update-k3m.swu"}
# With these, Klipper's config and the touchscreen were tried, in emulation or on a printer
TRIED = {"K3M": ("2.5.2.8", "2.5.3.4")}
# "20261214_01" and "20261214_01_test". Others, like "..._patcher_test", are for a special purpose
TAG = re.compile(r"(\d{8})_(\d{2})(_test)?")
VERSION = re.compile(r"\d+(\.\d+){1,5}")
LISTS = os.environ.get("K3M_TEST_LISTS", "")
MOST = 4 << 20      # bytes of a list


def firmware_key(version):
    """2.5.10 is newer than 2.5.9.9"""
    return [int(part) for part in version.split(".")] if VERSION.fullmatch(version or "") else []


def rinkhals_key(tag):
    """A stable release is newer than the test with the same number."""
    found = TAG.fullmatch(tag or "")
    return [int(found[1]), int(found[2]), not found[3]] if found else []


def is_test(tag):
    return not re.fullmatch(r"\d{8}_\d{2}", tag or "")


def choose(now, firmwares, releases):
    """The best that these releases allow: {"firmware": ..., "rinkhals": ...}, each None if it stays."""
    old, installed = now["firmware"], rinkhals_key(now["rinkhals"])
    # Not one that is older than the installed one
    usable = sorted((r for r in releases if old in r["supported"] and rinkhals_key(r["version"]) >= installed),
                    key=lambda r: rinkhals_key(r["version"]))
    newer = (f for f in firmwares if firmware_key(f["version"]) > firmware_key(old))
    for firmware in sorted(newer, key=lambda f: firmware_key(f["version"]), reverse=True):
        fits = [r for r in usable if firmware["version"] in r["supported"]]
        if fits:
            break
    else:
        firmware, fits = None, usable
    release = fits[-1] if fits else None
    if release and rinkhals_key(release["version"]) == installed:
        release = None
    return {"firmware": firmware, "rinkhals": release} if firmware or release else None


def decide(now, firmwares, releases):
    """now: what is on the printer, {"model", "firmware", "rinkhals"}. Answers with
      stable    the update that Mainsail may ask for, only with stable releases of Rinkhals
      test      a better one that needs a test release. Never a reason to ask
      blocked   the newest firmware, if there is no way to it yet, not even with a test release
    """
    nothing = {"stable": None, "test": None, "blocked": None}
    if now.get("model") not in PACKAGES or not firmware_key(now.get("firmware")) or not rinkhals_key(now.get("rinkhals")):
        return nothing
    firmwares = [f for f in firmwares if firmware_key(f["version"])]
    stable = choose(now, firmwares, [r for r in releases if not is_test(r["version"])])
    # With all of them. It only counts if it leads further
    test = choose(now, firmwares, releases)

    def goal(update):
        return tuple((update and update[name] or {"version": now[name]})["version"] for name in ("firmware", "rinkhals"))
    if goal(test) == goal(stable):
        test = None
    newest = max(firmwares, key=lambda f: firmware_key(f["version"]), default=None)
    reached = [firmware_key(goal(update)[0]) for update in (stable, test)]
    return {"stable": stable, "test": test,
            "blocked": newest if newest and firmware_key(newest["version"]) > max(reached) else None}


# The lists

def address(url):
    """The tests have lists of their own, so that they do not depend on what is released today."""
    return url.replace("https://", LISTS + "/", 1) if LISTS else url


def get(url):
    request = urllib.request.Request(address(url), headers={"User-Agent": "k3m-lan-klipper"})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return reply.read(MOST + 1)[:MOST]


def supported(text, model):
    """Rinkhals' manifest has comments, which JSON does not know. Addresses in it contain // as well."""
    text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
    return [str(version) for version in json.loads(text)["supported_models"].get(model, [])]


def look(model, installed, known=None):
    """(firmwares, releases). known: {tag: supported firmware} from before, they do not change."""
    if model not in PACKAGES:
        return [], []
    known = {} if known is None else known
    firmwares = [{"version": str(f["version"]), "changes": str(f.get("changes") or "").strip(), "md5": str(f["md5"]).lower(),
                  "url": str(f["url"]), "tried": str(f["version"]) in TRIED[model]} for f in json.loads(get(FIRMWARES % model.lower()))["firmwares"]
                 if model in f.get("supported_models", [model])]
    releases = []
    for entry in json.loads(get(RELEASES)):
        tag = entry["tag_name"]
        package = next((a for a in entry["assets"] if a["name"] == PACKAGES[model]), None)
        # A release that is marked as a test counts as one, whatever its name is
        if entry["draft"] or not package or not rinkhals_key(tag) or entry["prerelease"] != is_test(tag) \
                or rinkhals_key(tag) < rinkhals_key(installed):
            continue
        releases.append({"version": tag, "changes": str(entry.get("body") or "").strip()[:4000],
                         "page": "https://github.com/rinkhals-community/Rinkhals/releases/tag/" + tag,
                         "url": package["browser_download_url"], "size": package["size"],
                         "sha256": str(package.get("digest") or "").removeprefix("sha256:")})
    if rinkhals_key(installed) and not any(r["version"] == installed for r in releases):
        releases.append({"version": installed})     # an old one, or it was taken back
    for release in list(releases):
        tag = release["version"]
        if tag not in known:
            try:
                known[tag] = supported(get(SUPPORTED % tag).decode(), model)
            except urllib.error.HTTPError as error:
                if error.code != 404:
                    raise
                known[tag] = []
        release["supported"] = known[tag]
    return firmwares, releases
