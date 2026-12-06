#!/usr/bin/env python3
"""Archive completed, consented Jaro search feedback batches to HDFS."""

from datetime import date, datetime, timezone
from hashlib import sha256
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path, PurePosixPath
import json
import os
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen


DATE_PARTS = re.compile(r"^(\d{4})/(\d{2})/(\d{2})$")
ID = re.compile(r"^[0-9a-f]{32}$")
REASONS = {"matched", "similar", "different", "unreadable", "unindexed", "low_similarity", "no_match"}
IMAGE_SUFFIXES = {".png", ".jpg", ".webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


class WebHDFS:
    """Small WebHDFS client for the NameNode and its redirected DataNodes."""

    def __init__(self, endpoint, user, *, timeout=30):
        parsed = urlsplit(endpoint)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("WebHDFS endpoint must be an HTTP(S) URL")
        self.endpoint = endpoint.rstrip("/")
        self.user = user
        self.timeout = timeout
        self.no_redirect = build_opener(NoRedirect())

    def _name_node(self, method, path, operation, params=None, data=None):
        query = {"op": operation, "user.name": self.user, **(params or {})}
        url = f"{self.endpoint}/webhdfs/v1{quote(path, safe='/')}?{urlencode(query)}"
        request = Request(url, data=data, method=method)
        try:
            with self.no_redirect.open(request, timeout=self.timeout) as response:
                return response.status, response.headers, response.read()
        except HTTPError as error:
            return error.code, error.headers, error.read()

    def exists(self, path):
        status, _, _ = self._name_node("GET", path, "GETFILESTATUS")
        if status == 404:
            return False
        if status != 200:
            raise RuntimeError(f"WebHDFS GETFILESTATUS failed with HTTP {status}")
        return True

    def mkdirs(self, path):
        status, _, body = self._name_node("PUT", path, "MKDIRS")
        if status != 200 or json.loads(body or b"{}").get("boolean") is not True:
            raise RuntimeError(f"WebHDFS MKDIRS failed with HTTP {status}")

    def set_permission(self, path, permission="700"):
        status, _, _ = self._name_node("PUT", path, "SETPERMISSION", {"permission": permission})
        if status != 200:
            raise RuntimeError(f"WebHDFS SETPERMISSION failed with HTTP {status}")

    def upload(self, path, data):
        status, headers, _ = self._name_node("PUT", path, "CREATE", {"overwrite": "true"}, data=b"")
        if status != 307 or not headers.get("Location"):
            raise RuntimeError(f"WebHDFS CREATE did not redirect to a DataNode (HTTP {status})")
        location = headers["Location"]
        parsed = urlsplit(location)
        connection_type = HTTPSConnection if parsed.scheme == "https" else HTTPConnection
        connection = connection_type(parsed.hostname, parsed.port, timeout=self.timeout)
        target = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        try:
            connection.putrequest("PUT", target)
            connection.putheader("Content-Type", "application/octet-stream")
            connection.putheader("Content-Length", str(len(data)))
            connection.endheaders()
            connection.send(data)
            response = connection.getresponse()
            response.read()
            if response.status != 201:
                raise RuntimeError(f"WebHDFS DataNode upload failed with HTTP {response.status}")
        finally:
            connection.close()


def _parse_day(folder, root):
    relative = folder.relative_to(root).as_posix()
    match = DATE_PARTS.fullmatch(relative)
    if not match:
        return None
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        return None


def _load_day(folder, day, hdfs_root):
    records = []
    images = []
    for path in sorted(folder.glob("*.json")):
        metadata = json.loads(path.read_text(encoding="utf-8"))
        identifier = metadata.get("id", "")
        if not ID.fullmatch(identifier) or path.stem != identifier:
            raise ValueError(f"Invalid feedback event ID in {path.name}")
        if metadata.get("reason") not in REASONS:
            raise ValueError(f"Invalid feedback reason in {path.name}")
        created = datetime.fromisoformat(str(metadata.get("created_at", "")).replace("Z", "+00:00"))
        if created.tzinfo is None or created.astimezone(timezone.utc).date() != day:
            raise ValueError(f"Feedback timestamp does not match its date folder: {path.name}")

        image_path = None
        local_image = metadata.get("image_file")
        if metadata.get("consent"):
            if not isinstance(local_image, str) or PurePosixPath(local_image).name != local_image:
                raise ValueError(f"Consented feedback image is missing from {path.name}")
            image = folder / local_image
            if image.suffix.lower() not in IMAGE_SUFFIXES or not image.is_file():
                raise ValueError(f"Invalid feedback image reference in {path.name}")
            raw = image.read_bytes()
            digest = sha256(raw).hexdigest()
            if len(raw) > MAX_IMAGE_BYTES or digest != metadata.get("image_sha256"):
                raise ValueError(f"Feedback image failed size or hash validation: {image.name}")
            image_path = f"{hdfs_root}/images/{day:%Y/%m/%d}/{image.name}"
            images.append((image_path, raw))
        elif local_image is not None:
            raise ValueError(f"Image without consent in {path.name}")

        records.append({
            "id": identifier,
            "created_at": created.astimezone(timezone.utc).isoformat(),
            "reason": metadata["reason"],
            "recognized_text": metadata.get("recognized_text"),
            "suggested_family": metadata.get("suggested_family") or None,
            "candidate_id": metadata.get("candidate_id"),
            "similarity": metadata.get("similarity"),
            "consent": bool(metadata.get("consent")),
            "image_sha256": metadata.get("image_sha256"),
            "image_path": image_path,
        })
    return records, images


def sync_feedback(root, hdfs, hdfs_root, *, today=None):
    root = Path(root)
    today = today or datetime.now(timezone.utc).date()
    root_path = PurePosixPath(hdfs_root)
    if root_path.parts[:2] != ("/", "user") or len(root_path.parts) < 3 or ".." in root_path.parts:
        raise ValueError("Feedback HDFS path must be below /user")
    hdfs_root = str(root_path)
    ready_root = f"{hdfs_root}/complete"
    hdfs.mkdirs(hdfs_root)
    hdfs.set_permission(hdfs_root)
    totals = {"days": 0, "events": 0, "images": 0}
    for folder in sorted(path for path in root.glob("[0-9][0-9][0-9][0-9]/[0-9][0-9]/[0-9][0-9]")
                         if path.is_dir()):
        day = _parse_day(folder, root)
        if day is None or day >= today:
            continue
        event_files = sorted(folder.glob("*.json"))
        if not event_files:
            continue
        ready_path = f"{ready_root}/{day:%Y/%m/%d}.json"
        if hdfs.exists(ready_path):
            continue

        records, images = _load_day(folder, day, hdfs_root)
        if not records:
            continue
        event_folder = f"{hdfs_root}/events/{day:%Y/%m}"
        image_folder = f"{hdfs_root}/images/{day:%Y/%m/%d}"
        hdfs.mkdirs(f"{hdfs_root}/events")
        hdfs.mkdirs(event_folder)
        hdfs.set_permission(f"{hdfs_root}/events")
        hdfs.set_permission(event_folder)
        if images:
            hdfs.mkdirs(f"{hdfs_root}/images")
            hdfs.mkdirs(f"{hdfs_root}/images/{day:%Y/%m}")
            hdfs.mkdirs(image_folder)
            hdfs.set_permission(f"{hdfs_root}/images")
            hdfs.set_permission(f"{hdfs_root}/images/{day:%Y/%m}")
            hdfs.set_permission(image_folder)

        payload = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n"
                          for row in records).encode("utf-8")
        hdfs.upload(f"{event_folder}/{day:%d}.jsonl", payload)
        for image_path, raw in images:
            hdfs.upload(image_path, raw)
        hdfs.mkdirs(ready_root)
        hdfs.set_permission(ready_root)
        marker = json.dumps({"date": day.isoformat(), "events": len(records), "images": len(images)},
                            separators=(",", ":")).encode("utf-8")
        hdfs.upload(ready_path, marker)
        totals["days"] += 1
        totals["events"] += len(records)
        totals["images"] += len(images)
        print(f"Archived feedback date={day.isoformat()} events={len(records)} images={len(images)}")
    if totals["days"] == 0:
        print("No complete feedback days to archive")
    return totals


def main():
    root = Path(os.environ.get("KINGSEJONG_FEEDBACK_DIR", "/var/lib/jaro/search-feedback"))
    endpoint = os.environ.get("KINGSEJONG_FEEDBACK_HDFS_HTTP", "http://192.168.0.183:9870")
    hdfs_user = os.environ.get("KINGSEJONG_FEEDBACK_HDFS_USER", "test")
    hdfs_root = os.environ.get("KINGSEJONG_FEEDBACK_HDFS_ROOT", "/user/test/jaro-feedback")
    sync_feedback(root, WebHDFS(endpoint, hdfs_user), hdfs_root)


if __name__ == "__main__":
    main()
