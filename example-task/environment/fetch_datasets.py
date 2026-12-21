#!/usr/bin/env python3
"""Put a task's datasets into its image while the image is built.

This is Altadena Portal's own script. A task of a type that takes datasets carries a copy of it,
byte for byte, beside its Dockerfile, which runs it as one instruction of its own:

    RUN --mount=type=bind,target=/context python3 /context/fetch_datasets.py /context /datasets

/context is the build's own folder, the task's environment/, as the mount shows it. Nothing of
it is copied into the image by that line. On its author's machine, environment/data/ holds
the task's datasets. When the task's folder is uploaded, the portal's upload window writes
datasets.toml beside it, in what it uploads, which lists them: each one's path inside
environment/data/, its size and its SHA-256, and the https link it downloads from, or for one
its author's browser uploads to the portal, no link, and where it came from and what it holds.
The upload holds nothing of environment/data/. Each dataset lands under the folder named last
at its own path, so train/a.csv is /datasets/train/a.csv, and a later
COPY --from=<that stage> /datasets/ /data/ puts them where the task wants them. Each dataset
datasets.toml lists is taken from the first of these that has it:

1. environment/data/, at its path: the copy its author works from, or one --fill fetched.
2. The link datasets.links.json gives for its SHA-256. Altadena Portal's runner writes that
   file for one build, and a download of the task comes with one, with links to the portal's
   own copies that stop working after a while. Where there is such a file, nothing else is
   asked for a dataset the folder lacks.
3. The link its own entry names, where there is no datasets.links.json at all. A dataset its
   author uploaded from their browser has no link of its own, so without that file it has to
   be in environment/data/.

Wherever a listed dataset came from, it is checked against the size and the SHA-256 its entry
gives. One that is in none of those places, that is larger or smaller than its entry says, or
whose SHA-256 isn't its entry's, ends the script with status 1 and a line that starts with
DATASET FAILED:, which fails the build. Nothing is left where a dataset that failed would have
been.

Every other file in environment/data/ goes in too, as the folder has it, with nothing to
check it against: each one datasets.toml doesn't list, and all of them where there is no
datasets.toml, as on its author's machine. One whose path can't be a dataset's, that can't share
a folder with another, or that is empty, ends the script as a failed dataset does, as the
upload window refuses each of them. A .gitkeep or .gitignore, which keeps a folder in git, is
never a dataset, and stays out, as the upload window doesn't list one either.

To fetch every listed dataset the folder lacks into it, checked, so that later builds fetch
nothing, as whoever downloads a version of the task does:

    python3 environment/fetch_datasets.py --fill

A link is fetched only when it is a plain https address, at the usual port, with no user name
in it, and every address its host is at is a public one. Each redirect is held to the same. The
check of the addresses is made before the request, and a host that answers differently a moment
later isn't caught by it. A request that goes through a proxy leaves looking its host up to the
proxy, so nothing is checked there, but one for a host that no_proxy says to reach direct is
checked as any other. A fetch that breaks off goes on from where it stopped.

It needs Python 3.11 or later and nothing else, as it reads datasets.toml with tomllib.
"""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import sys
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# The one shape of datasets.toml this reads, as its first line says: version = 1.
MANIFEST_VERSION = 1
MANIFEST_FILE = "datasets.toml"
# The folder beside it that holds the files themselves, where they are held at all.
LOCAL_FOLDER = "data"
# Links to copies of the datasets, by SHA-256, for one build or one download.
LINKS_FILE = "datasets.links.json"
# The most datasets.toml and datasets.links.json may hold, in bytes. The portal's own check of
# an upload's datasets.toml allows the same, and a thousand links come to under 700 KB.
MOST_MANIFEST_BYTES = 512_000
MOST_LINKS_BYTES = 1_000_000
MOST_ADDRESS_CHARS = 2000
# How the line that says why a build failed starts. The portal's runner looks for it in what a
# failed build printed, so the line is what a task's author is shown.
FAILED_MARK = "DATASET FAILED:"
MOST_REDIRECTS = 5
# How long a connection may take to open, and how long it may then say nothing.
SOCKET_SECONDS = 60
PIECE_BYTES = 1024 * 1024
# How long to wait before the second try and the third, in seconds. A fetch is tried three times.
WAITS = (5, 20)
# What a redirect answers with, and what a host answers with when asking again may help.
REDIRECTS = (301, 302, 303, 307, 308)
TRY_AGAIN = (408, 425, 429)
# What a host answers with when a file needs a login, or a link's time is up.
NOT_ALLOWED = (401, 403)
USER_AGENT = "fetch_datasets.py/1"
SHA256 = re.compile(r"[0-9a-f]{64}")
# A part of a dataset's path: no space, quote or slash, so it's the same wherever it's written.
PATH_PART = re.compile(r"[A-Za-z0-9._-]+")
MOST_PATH_CHARS = 300
# How the name of a file being written ends, beside the place it's moved to once it's whole.
# No dataset's path has a +, so the file is never a listed one, and is never taken for one.
PARTIAL_SUFFIX = "+partial"
# What the portal leaves out of every upload, in any letter case: these folders with all they
# hold, and these files (app/util/zip_upload.py, DROPPED_FOLDERS and DROPPED_FILES).
DROPPED_FOLDERS = (".git", "__macosx")
DROPPED_FILES = (".ds_store",)
# The files that keep a folder in git, in any letter case, which are never a dataset. The upload
# window doesn't list them, and nothing here puts them in the image.
GIT_FILES = (".gitkeep", ".gitignore")
NAMING = (
    "A dataset's path is made of letters, digits, ., - and _, with / between folders."
)
# What to do about a file in environment/data/ that isn't the one datasets.toml lists.
CHANGED = (
    f"If you changed the file, delete {MANIFEST_FILE} once environment/{LOCAL_FOLDER}/ "
    "holds every dataset. A build then takes the folder as it is, and the portal writes a "
    "new list when the folder is uploaded."
)
# Where a dataset came from, for the line that says so, and what a wrong one from there means.
FROM_FOLDER = f"environment/{LOCAL_FOLDER}/"
FROM_COPY = "the portal's copy"
FROM_ENTRY = "the link its entry names"
NOT_THE_FILE = {
    FROM_COPY: "It isn't the file this task was uploaded with.",
    FROM_ENTRY: "The link no longer serves the file this task was written for.",
}
USAGE = (
    "usage: fetch_datasets.py <the build's folder> <folder to put the datasets in>\n"
    "       fetch_datasets.py --fill [<a task's environment folder>]"
)


class Refused(Exception):
    """A dataset, or one of the two files about them, isn't as it has to be. Says why, for the
    build's log."""


class NotTheFile(Refused):
    """What came whole from a place isn't the file its entry describes: it's larger, or its
    SHA-256 is another. Asking again wouldn't change it."""


class Unreached(Exception):
    """A fetch that didn't get its file this time, and may if it's tried again."""


@dataclass(frozen=True)
class Dataset:
    # Its path inside environment/data/, which is also its path under the folder it lands in.
    path: str
    # The link its entry names, or empty for one with no url, which its author uploaded to the
    # portal from their browser.
    url: str
    sha256: str
    size: int


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Follows no redirect, so each one comes back to be checked before it's followed."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def is_dataset_path(path: str) -> bool:
    """Whether a path is one a dataset can have inside environment/data/: with nothing in
    it that would mean another place, or that a shell or a Dockerfile reads as more than a
    name, and nothing the portal leaves out of an upload."""
    parts = path.split("/")
    lowered = [part.lower() for part in parts]
    return (
        len(path) <= MOST_PATH_CHARS
        and all(PATH_PART.fullmatch(part) and part not in (".", "..") for part in parts)
        and lowered[-1] not in DROPPED_FILES
        and not any(part in DROPPED_FOLDERS for part in lowered)
    )


def find_clash(path: str, others: list[str]) -> str | None:
    """The path among the others that this one can't share a folder with: the same path in any
    letter case, as a Mac or Windows laptop takes those as one, or a path inside the other."""
    same = path.lower()
    for other in others:
        low = other.lower()
        if same == low or same.startswith(f"{low}/") or low.startswith(f"{same}/"):
            return other
    return None


def read_manifest(file: Path) -> list[Dataset] | None:
    """The datasets a datasets.toml lists, None when the build's folder has no such file, or
    Refused saying what's wrong with it. The portal checks an upload's the same way, and more:
    this is for a file it never saw."""
    try:
        raw = file.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Refused(f"{file.name} can't be read: {error}") from None
    if len(raw) > MOST_MANIFEST_BYTES:
        raise Refused(f"{file.name} is over {MOST_MANIFEST_BYTES // 1000} KB.")
    try:
        written = tomllib.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Refused(f"{file.name} isn't valid TOML.") from None
    if written.get("version") != MANIFEST_VERSION:
        raise Refused(f"{file.name} has to say version = {MANIFEST_VERSION}.")
    listed = written.get("datasets", [])
    if not isinstance(listed, list):
        raise Refused(f"{file.name} has datasets that aren't a list of tables.")
    found: list[Dataset] = []
    sizes: dict[str, int] = {}
    for place, entry in enumerate(listed, 1):
        dataset = _read_dataset(entry, place)
        clash = find_clash(dataset.path, [each.path for each in found])
        if clash is not None:
            raise Refused(
                f"{dataset.path} and {clash} can't both be files of one folder."
            )
        if sizes.setdefault(dataset.sha256, dataset.size) != dataset.size:
            raise Refused(
                f"{dataset.path} has another dataset's sha256 and not its size."
            )
        found.append(dataset)
    return found


def _read_dataset(entry: object, place: int) -> Dataset:
    """One dataset's entry, checked for everything this script goes by. An entry with no url
    is one its author uploaded from their browser, which has no link of its own. What else an
    entry says of a file, its page, provenance and details, is for people."""
    where = f"Dataset {place}"
    if not isinstance(entry, dict):
        raise Refused(f"{where} isn't a table.")
    path, url = entry.get("path"), entry.get("url", "")
    sha256, size = entry.get("sha256"), entry.get("size")
    if not isinstance(path, str) or not is_dataset_path(path):
        raise Refused(f"{where} has no path this can take. {NAMING}")
    where = f"{where}, {path},"
    if "url" in entry:
        if not isinstance(url, str):
            raise Refused(f"{where} has a url that isn't text.")
        try:
            _check_url(url)
        except Refused as refused:
            raise Refused(f"{where} has a url this won't fetch. {refused}") from None
    if not isinstance(sha256, str) or not SHA256.fullmatch(sha256):
        raise Refused(f"{where} has no sha256 of 64 lower-case hex digits.")
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise Refused(f"{where} has no size, in bytes.")
    return Dataset(path, url, sha256, size)


def read_links(file: Path) -> dict[str, str] | None:
    """The link for each SHA-256 that datasets.links.json gives, and None when there is no
    such file, as on its author's machine."""
    try:
        raw = file.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Refused(f"{file.name} can't be read: {error}") from None
    if len(raw) > MOST_LINKS_BYTES:
        raise Refused(f"{file.name} is over {MOST_LINKS_BYTES // 1000} KB.")
    try:
        written = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Refused(f"{file.name} isn't valid JSON.") from None
    links = written.get("links") if isinstance(written, dict) else None
    if not isinstance(links, dict) or written.get("version") != MANIFEST_VERSION:
        raise Refused(
            f"{file.name} has to say version {MANIFEST_VERSION}, and give its links by "
            "SHA-256."
        )
    if not all(isinstance(link, str) for link in links.values()):
        raise Refused(f"{file.name} gives a link that isn't an address.")
    return links


def _check_url(url: str) -> str:
    """The host an address names, or Refused unless it's a plain https address: at the usual
    port, with no user name or password in it."""
    if (
        len(url) > MOST_ADDRESS_CHARS
        or not url.isascii()
        or not url.isprintable()
        or " " in url
    ):
        raise Refused("An address isn't one this can read.")
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise Refused("An address isn't one this can read.") from None
    host = parts.hostname
    if parts.scheme != "https" or not host:
        # Never the address itself: a link's query can be what makes it work.
        raise Refused("An address isn't an https one.")
    if parts.username is not None or parts.password is not None:
        raise Refused(f"The address at {host} has a user name or a password in it.")
    if port not in (None, 443):
        raise Refused(
            f"The address at {host} names port {port}, and only 443 is fetched."
        )
    return host


def _goes_through_proxy(url: str) -> bool:
    """Whether a request for this address goes to a proxy, which looks its host up itself.
    Decided as the ProxyHandler that build_opener() adds decides it, from the same settings
    and the same host: there is a proxy for https, and the request's host isn't one the proxy
    is bypassed for, by no_proxy or by the system's own settings."""
    if not urllib.request.getproxies().get("https"):
        return False
    host = urllib.request.Request(url).host
    return not (host and urllib.request.proxy_bypass(host))


def _check_host_is_public(host: str) -> None:
    """Refuse a host that is at any address that isn't a public one: a private network's, this
    machine's own, or a cloud's metadata address."""
    try:
        found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as error:
        raise Unreached(f"{host} can't be looked up: {error}") from None
    for *_, address in found:
        written = str(address[0]).partition("%")[0]
        if not ipaddress.ip_address(written).is_global:
            raise Refused(f"{host} is at {written}, which isn't a public address.")


def _ask(url: str, start: int) -> Any:
    """One request for an address, from this byte on, following no redirect. The answer,
    whatever its status."""
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    if start:
        headers["Range"] = f"bytes={start}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        return urllib.request.build_opener(_NoRedirects).open(
            request, timeout=SOCKET_SECONDS
        )
    except urllib.error.HTTPError as answer:
        # Every status but 200 and 206 arrives this way, a redirect included, as none is
        # followed.
        return answer


def _open_checked(url: str, start: int) -> Any:
    """The answer that holds the file at an address, from this byte on, with each redirect on
    the way checked as the address itself is. Its status is 206 when the host sent only the
    rest, and 200 when it sent the whole file. Only hosts are ever named, as a link's address
    can be what makes it work."""
    for _ in range(MOST_REDIRECTS + 1):
        host = _check_url(url)
        if not _goes_through_proxy(url):
            # A request that goes to a proxy has no address here to check: the proxy looks
            # the name up. One that goes to the host direct, no_proxy's among them, has.
            _check_host_is_public(host)
        answer = _ask(url, start)
        status = answer.status
        onward = answer.headers.get("Location")
        if status in REDIRECTS and onward:
            answer.close()
            url = urllib.parse.urljoin(url, onward)
            continue
        if status == 200 or (status == 206 and start):
            return answer
        answer.close()
        if status in TRY_AGAIN or status >= 500:
            raise Unreached(f"{host} answered {status}.")
        if status in NOT_ALLOWED:
            raise Refused(
                f"{host} answered {status}, as a host does when a file needs a login, or "
                "when a link's time is up."
            )
        raise Refused(f"{host} answered {status}.")
    raise Refused(f"The address redirects more than {MOST_REDIRECTS} times.")


def _write_piece(out: Any, piece: bytes) -> None:
    """Write a piece of a dataset, or Refused: a disk that is full stays full however often
    the dataset is tried."""
    try:
        out.write(piece)
    except OSError as error:
        raise Refused(f"couldn't be written: {error}") from None


def _hash_file(file: Path) -> str:
    digest = hashlib.sha256()
    with file.open("rb") as held:
        while piece := held.read(PIECE_BYTES):
            digest.update(piece)
    return digest.hexdigest()


def _copy_file(held: Path, partial: Path) -> str:
    """Copy a file the build's folder holds, and give its SHA-256 as copied."""
    digest = hashlib.sha256()
    with held.open("rb") as file, partial.open("wb") as out:
        while piece := file.read(PIECE_BYTES):
            digest.update(piece)
            _write_piece(out, piece)
    return digest.hexdigest()


def read_link(url: str, size: int, partial: Path) -> str:
    """Read the file at a link to its end, into a file, and give its SHA-256. Never more than a
    piece past its size is read, and a file that ends before it is asked for again. A fetch
    that broke off or met a busy host is tried three times in all, each from where the last
    one stopped when the host will send the rest alone."""
    digest = hashlib.sha256()
    came = 0
    why = ""
    for wait in (0, *WAITS):
        time.sleep(wait)
        try:
            with _open_checked(url, came) as answer:
                if came and answer.status != 206:
                    # The host sent the file from its start, so what came before is dropped.
                    digest, came = hashlib.sha256(), 0
                with partial.open("ab" if came else "wb") as out:
                    while piece := answer.read(PIECE_BYTES):
                        if came + len(piece) > size:
                            raise NotTheFile(
                                f"it's larger than the {size:,} bytes its entry says."
                            )
                        _write_piece(out, piece)
                        digest.update(piece)
                        came += len(piece)
        except (Unreached, OSError, http.client.HTTPException) as error:
            why = str(error) or type(error).__name__
            continue
        if came == size:
            return digest.hexdigest()
        why = f"it ended after {came:,} of {size:,} bytes."
    raise Refused(f"couldn't be fetched in {len(WAITS) + 1} tries: {why}")


def _refuse_unless_file(held: Path, path: str) -> None:
    """Refuse what is in the folder under a dataset's path and isn't a file of its own."""
    if held.is_symlink() or (held.exists() and not held.is_file()):
        raise Refused(
            f"{LOCAL_FOLDER}/{path} is a link or a folder, and a dataset is a file of "
            "its own."
        )


def _land(target: Path, make: Callable[[Path], str], wanted: str | None) -> str:
    """Write a file at its place through a file beside it, which make() fills and gives the
    SHA-256 of, and which is only moved into place when that is the one wanted. Nothing is
    left when it isn't, or when make() fails. The SHA-256 of what landed."""
    partial = target.with_name(f"{target.name}{PARTIAL_SUFFIX}")
    try:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise Refused(f"couldn't be written: {error}") from None
        sha256 = make(partial)
        if wanted is not None and sha256 != wanted:
            raise NotTheFile(f"its SHA-256 is {sha256}, and its entry says {wanted}.")
        partial.replace(target)
        target.chmod(0o644)
        return sha256
    finally:
        partial.unlink(missing_ok=True)


def _fetch_into(dataset: Dataset, url: str, target: Path, came_from: str) -> None:
    """Fetch a listed dataset through a link to its place, checked, or Refused saying what a
    wrong file from there means."""
    try:
        _land(
            target,
            lambda partial: read_link(url, dataset.size, partial),
            dataset.sha256,
        )
    except NotTheFile as wrong:
        raise Refused(f"{wrong} {NOT_THE_FILE[came_from]}") from None


def pick_link(dataset: Dataset, links: dict[str, str] | None) -> tuple[str, str]:
    """The link to fetch a dataset the folder lacks through, and where that is: the portal's
    copy where there is a datasets.links.json, and the link its own entry names where there
    is none, which one its author uploaded from their browser doesn't have."""
    if links is None:
        if not dataset.url:
            raise Refused(
                f"it isn't in {FROM_FOLDER}, and it has no link of its own, as its author "
                "uploaded it to the portal from their browser. Put the version's "
                f"{LINKS_FILE} from its page in environment/, or the file in {FROM_FOLDER}, "
                "and run this again."
            )
        return dataset.url, FROM_ENTRY
    if dataset.sha256 not in links:
        raise Refused(
            f"it isn't in {FROM_FOLDER}, and {LINKS_FILE} has no link for it. Put the "
            f"file there, at that path: it is {dataset.size:,} bytes, and its SHA-256 is "
            f"{dataset.sha256}."
        )
    return links[dataset.sha256], FROM_COPY


def place_dataset(
    dataset: Dataset, context: Path, links: dict[str, str] | None, into: Path
) -> str:
    """Put one listed dataset at its path under a folder, from the first place that has it, or
    Refused saying why it isn't there. Where it came from, for the line that says so."""
    held = context / LOCAL_FOLDER / dataset.path
    target = into.joinpath(*dataset.path.split("/"))
    _refuse_unless_file(held, dataset.path)
    if held.is_file():
        size = held.stat().st_size
        if size != dataset.size:
            raise Refused(
                f"{LOCAL_FOLDER}/{dataset.path} is {size:,} bytes, and its entry says "
                f"{dataset.size:,}. {CHANGED}"
            )
        try:
            _land(target, lambda partial: _copy_file(held, partial), dataset.sha256)
        except NotTheFile as wrong:
            raise Refused(f"{wrong} {CHANGED}") from None
        return FROM_FOLDER
    url, came_from = pick_link(dataset, links)
    _fetch_into(dataset, url, target, came_from)
    return came_from


def list_held_files(context: Path) -> list[str]:
    """Every file environment/data/ holds, by its path inside it, in order, without what
    the portal leaves out of an upload, without a .gitkeep or .gitignore, without links, and
    without a file this was writing when it was stopped."""
    folder = context / LOCAL_FOLDER
    found: list[str] = []
    if not folder.is_dir():
        return found
    for at, folders, files in os.walk(folder, followlinks=False):
        inside = Path(at).relative_to(folder)
        for name in files:
            here = Path(at) / name
            path = (inside / name).as_posix()
            if name.lower() not in DROPPED_FILES + GIT_FILES and here.is_file():
                if not here.is_symlink() and not name.endswith(PARTIAL_SUFFIX):
                    found.append(path)
        folders[:] = [name for name in folders if name.lower() not in DROPPED_FOLDERS]
    return sorted(found)


def place_listed(context: Path, into: Path) -> None:
    """Put each dataset datasets.toml lists in place, checked, then each other file
    environment/data/ holds, as the folder has it: every file there when there is no
    datasets.toml, as on the author's machine."""
    datasets = read_manifest(context / MANIFEST_FILE)
    held = list_held_files(context)
    if not datasets and not held:
        print(f"No datasets: {MANIFEST_FILE} lists none, and {FROM_FOLDER} holds none.")
        return
    links = read_links(context / LINKS_FILE) if datasets else None
    for dataset in datasets or ():
        try:
            came_from = place_dataset(dataset, context, links, into)
        except Refused as refused:
            raise Refused(f"{dataset.path}: {refused}") from None
        print(
            f"{dataset.path}: {dataset.size:,} bytes, from {came_from}, with the SHA-256 "
            "its entry says.",
            flush=True,
        )
    placed = [dataset.path for dataset in datasets or ()]
    for path in held:
        if _is_placed(context, path, placed):
            continue
        size = _place_unlisted_file(context, path, into, placed)
        placed.append(path)
        # A file the list names had a SHA-256 to be checked against, and this has none.
        unlisted = (
            f" {MANIFEST_FILE} doesn't list it. An upload of the task's folder will."
            if datasets is not None
            else ""
        )
        print(
            f"{path}: {size:,} bytes, from {FROM_FOLDER}, as the folder has it.{unlisted}",
            flush=True,
        )


def _is_placed(context: Path, path: str, placed: list[str]) -> bool:
    """Whether a file environment/data/ holds is one already placed: at a path that was,
    or, on a disk that takes two paths in other letter cases as one, the very file at one."""
    if path in placed:
        return True
    folder = context / LOCAL_FOLDER
    for other in placed:
        if other.lower() == path.lower() and (folder / other).is_file():
            if (folder / other).samefile(folder / path):
                return True
    return False


def _place_unlisted_file(
    context: Path, path: str, into: Path, others: list[str]
) -> int:
    """Put a file environment/data/ holds that datasets.toml doesn't list in place, as
    _land() puts any, with no SHA-256 to check it against, and give its size. Refused when its
    path can't be a dataset's, when it can't share a folder with one of the others, or when
    it's empty, as the upload window refuses each, so a build on the author's machine takes
    what an upload of the folder would list."""
    if not is_dataset_path(path):
        raise Refused(f"{path[:200]!r} can't be a dataset's path. {NAMING} Rename it.")
    clash = find_clash(path, others)
    if clash is not None:
        raise Refused(f"{path} and {clash} can't both be files of one folder.")
    held = context / LOCAL_FOLDER / path
    size = held.stat().st_size
    if not size:
        raise Refused(f"{LOCAL_FOLDER}/{path} is empty, and a dataset holds something.")
    try:
        _land(
            into.joinpath(*path.split("/")),
            lambda partial: _copy_file(held, partial),
            None,
        )
    except Refused as refused:
        raise Refused(f"{path}: {refused}") from None
    return size


def fill_folder(context: Path) -> None:
    """Fetch each listed dataset that environment/data/ doesn't hold yet into it, checked,
    and check each one it holds, so the task then builds with nothing to fetch."""
    datasets = read_manifest(context / MANIFEST_FILE)
    if not datasets:
        raise Refused(
            f"{context} has no {MANIFEST_FILE} that lists a dataset, so there is "
            "nothing to fetch."
        )
    links = read_links(context / LINKS_FILE)
    for dataset in datasets:
        held = context / LOCAL_FOLDER / dataset.path
        try:
            _refuse_unless_file(held, dataset.path)
            if held.is_file():
                if (
                    held.stat().st_size != dataset.size
                    or _hash_file(held) != dataset.sha256
                ):
                    raise Refused(
                        "the file that's there isn't the one its entry names. Delete "
                        "it, and run this again."
                    )
                said = "already there"
            else:
                url, came_from = pick_link(dataset, links)
                _fetch_into(dataset, url, held, came_from)
                said = f"fetched from {came_from}"
        except Refused as refused:
            raise Refused(f"{dataset.path}: {refused}") from None
        print(f"{dataset.path}: {dataset.size:,} bytes, {said}.", flush=True)


def main(arguments: list[str], here: Path | None = None) -> int:
    """Run as the Dockerfile's line runs it, or as --fill. `here` is the folder the script is
    in, a task's environment/, which --fill works on unless it's given another."""
    here = here or Path(__file__).resolve().parent
    try:
        if arguments[:1] == ["--fill"] and len(arguments) in (1, 2):
            fill_folder(Path(arguments[1]) if arguments[1:] else here)
        elif len(arguments) == 2 and not arguments[0].startswith("-"):
            place_listed(Path(arguments[0]), Path(arguments[1]))
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except Refused as refused:
        print(f"{FAILED_MARK} {refused}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
