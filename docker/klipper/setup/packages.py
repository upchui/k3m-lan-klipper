"""Gets the packages of Anycubic and Rinkhals onto this server and checks them, before anything on the printer
is touched. They stay here only for the time of the update, and are nowhere in this project or its images.
"""
import hashlib
import pathlib
import shutil
import urllib.parse
import urllib.request

import versions
from ssh import SetupError

FOLDER = pathlib.Path("/opt/printer_data/run/packages")
# Nothing is loaded from anywhere else, no matter what a list or a redirect says
HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
         "cdn.cloud-universe.anycubic.com", "rinkhals.firmwareforge.org")
MOST = 400 << 20    # bytes


def check_address(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS or parts.port not in (None, 443):
        raise SetupError("host_not_allowed", parts.hostname or "")
    return url


class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, url):
        if not versions.LISTS:      # in the tests, everything comes from one server
            check_address(url)
        return super().redirect_request(request, file, code, message, headers, url)


def sums(path):
    md5, sha256 = hashlib.md5(), hashlib.sha256()
    with open(path, "rb") as file:
        while part := file.read(1 << 20):
            md5.update(part)
            sha256.update(part)
    return {"md5": md5.hexdigest(), "sha256": sha256.hexdigest()}


def is_right(path, wanted):
    """Rinkhals' releases have a size and a SHA256, Rinkhals' list of Anycubic's firmware has an MD5."""
    known = {name: wanted[name] for name in ("sha256", "md5") if wanted.get(name)}
    if not known:
        raise SetupError("no_checksum", wanted["version"])
    if wanted.get("size") and path.stat().st_size != wanted["size"]:
        return False
    found = sums(path)
    return all(found[name] == value for name, value in known.items())


def load(kind, wanted, progress=lambda percent: None):
    """Returns the path of the checked package."""
    FOLDER.mkdir(exist_ok=True)
    path = FOLDER / ("%s-%s.swu" % (kind, wanted["version"]))
    if path.exists():
        if is_right(path, wanted):
            return path
        path.unlink()
    part = path.with_suffix(".part")
    last = None
    # The same file from the project of Rinkhals: Anycubic does not keep the earlier ones
    for url in [wanted["url"]] + ([versions.MIRROR % wanted["version"]] if kind == "firmware" else []):
        check_address(url)
        try:
            request = urllib.request.Request(versions.address(url), headers={"User-Agent": "k3m-lan-klipper"})
            with urllib.request.build_opener(Redirects).open(request, timeout=30) as reply, open(part, "wb") as file:
                size, done = int(reply.headers.get("Content-Length") or wanted.get("size") or 0), 0
                if shutil.disk_usage(FOLDER).free < size + (200 << 20):
                    raise SetupError("server_space", str(size >> 20))
                while data := reply.read(1 << 18):
                    done += len(data)
                    if done > MOST:
                        raise SetupError("damaged", path.name)
                    file.write(data)
                    progress(done * 100 // size if size else 0)
            if is_right(part, wanted):
                part.replace(path)
                return path
            last = SetupError("damaged", path.name)
        except OSError as error:
            last = SetupError("download", str(error))
        finally:
            part.unlink(missing_ok=True)
    raise last


def forget():
    shutil.rmtree(FOLDER, ignore_errors=True)
