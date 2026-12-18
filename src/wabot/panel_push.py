"""Web push for the panel chat (2026-12-01).

Someone writes @your name, or a Fight / Need help ping lands on the map: the phone or PC
gets a notification with a sound even when the page is minimized or closed.

Fix plan 2026-12-01: each push carries what happened, encrypted for that browser only
(RFC 8291, aes128gcm), so the push service never reads it and every push shows something.
A browser that did not send its keys (signed up before) gets an empty push and asks
/api/push/pending with the login cookie, as before. Subscriptions go only to the known
browser push services, so the panel never posts to an address someone typed.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from wabot.desktop_support import atomic_write
from wabot.panel_store import STORE_NAME, PanelStore

log = logging.getLogger(__name__)

PUSH_FILE = "push.json"  # the subscriptions before 2.0.0, now in the panel database
VAPID_FILE = "push-vapid.pem"
# Chrome/Edge/Brave, Firefox, Edge's old service and Safari.
PUSH_HOSTS = (
    "fcm.googleapis.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
    ".push.apple.com",
)
MAX_ENDPOINT = 1024
MAX_SUBSCRIPTIONS = 6  # browsers per account
PENDING_KEEP = 6
PENDING_SECONDS = 15 * 60
SEND_TIMEOUT = 10
REFUSALS_BEFORE_GONE = 3  # 403 answers in a row before a subscription is dropped (audit 3)
# Pings that wake people up; other pings only sound while the page is open.
PUSH_PINGS = frozenset({"fight", "help", "tackled", "reinforce"})
RECORD_SIZE = 4096


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def keys_ok(p256dh, auth) -> bool:
    """A browser's keys: a point on P-256 and a 16 byte secret (audit 4: a key off the
    curve made encrypt() fail for the whole batch)."""
    try:
        raw = unb64url(p256dh)
        if len(raw) != 65 or len(unb64url(auth)) != 16:
            return False
    except (TypeError, ValueError, AttributeError):
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric import ec
    except ImportError:
        return False
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except ValueError:
        return False
    return True


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None) -> bytes:
    """Web Push message encryption (RFC 8291 with RFC 8188 aes128gcm), one record."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    browser_raw, secret = unb64url(p256dh), unb64url(auth)
    browser = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), browser_raw)
    mine = ec.generate_private_key(ec.SECP256R1())
    mine_raw = mine.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    shared = mine.exchange(ec.ECDH(), browser)
    ikm = _hmac(_hmac(secret, shared), b"WebPush: info\x00" + browser_raw + mine_raw + b"\x01")
    salt = salt or secrets.token_bytes(16)
    prk = _hmac(salt, ikm)
    key = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    sealed = AESGCM(key).encrypt(nonce, payload + b"\x02", None)
    return salt + RECORD_SIZE.to_bytes(4, "big") + bytes([len(mine_raw)]) + mine_raw + sealed


def endpoint_ok(value) -> bool:
    """A https address of a browser push service, nothing else."""
    if not isinstance(value, str) or not 20 < len(value) <= MAX_ENDPOINT:
        return False
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or port not in (None, 443):
        return False
    if any(c.isspace() for c in value):
        return False
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS)


def crypto_available() -> bool:
    try:
        import cryptography.hazmat.primitives.asymmetric.ec  # noqa: F401
    except ImportError:
        return False
    return True


async def http_post(endpoint: str, headers: dict, body: bytes = b"", session=None) -> int:
    import aiohttp

    if session is None:
        timeout = aiohttp.ClientTimeout(total=SEND_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as own:
            return await http_post(endpoint, headers, body, own)
    # Never follow a redirect: the push service list holds for every hop (audit 4).
    async with session.post(
        endpoint, data=body, headers=headers, allow_redirects=False
    ) as response:
        return response.status


class PushCenter:
    def __init__(
        self, folder: Path | None, clock=time.time, post=http_post, store: PanelStore | None = None
    ):
        self.folder = folder
        self.store = store  # the panel's; made in `folder` on first use when not given
        self.clock = clock
        self.post = post
        # Set by the panel: is the login a browser subscribed with still alive?
        self.alive = lambda session: True
        # Set by the panel: does the login have any live session? (older subscriptions
        # carry no session tag, so they stop when the account has logged out everywhere)
        self.user_alive = lambda user: True
        self.lang_of = lambda user: "en"
        self.pending: dict[str, list[dict]] = {}
        self.delivered: dict[str, int] = {}  # endpoint -> last item it showed
        self.refusals: dict[str, int] = {}  # endpoint -> 403 answers in a row (audit 3)
        self._seq = 0
        self._key = None
        self._tasks: set = set()

    @property
    def enabled(self) -> bool:
        return self.folder is not None and crypto_available()

    # Keys --------------------------------------------------------------------

    def _private_key(self):
        if self._key is not None:
            return self._key
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        path = self.folder / VAPID_FILE
        try:
            self._key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        except FileNotFoundError:
            # Only a missing key is made again: a new key ends every browser's subscription.
            self._key = ec.generate_private_key(ec.SECP256R1())
            pem = self._key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            self.folder.mkdir(parents=True, exist_ok=True)
            atomic_write(path, pem)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        return self._key

    def public_key(self) -> str | None:
        if not self.enabled:
            return None
        from cryptography.hazmat.primitives import serialization

        try:
            key = self._private_key()
        except (OSError, ValueError):
            return None  # the key file cannot be read now: try again later, never replace it
        raw = key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
        )
        return b64url(raw)

    def _jwt(self, endpoint: str, subject: str) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        parts = urlsplit(endpoint)
        claims = {
            "aud": f"{parts.scheme}://{parts.hostname}",
            "exp": int(self.clock()) + 12 * 3600,
            "sub": subject,
        }
        head = b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        body = b64url(json.dumps(claims, separators=(",", ":")).encode())
        signed = f"{head}.{body}".encode()
        r, s = decode_dss_signature(self._private_key().sign(signed, ec.ECDSA(hashes.SHA256())))
        return f"{head}.{body}.{b64url(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"

    # Subscriptions -----------------------------------------------------------

    def _store(self) -> PanelStore:
        if self.store is None:
            self.store = PanelStore(self.folder / STORE_NAME)
        return self.store

    def _read(self, quiet: bool = True) -> dict:
        """The subscriptions: the store keeps them parsed (audit 3: one chat message read
        them once per subscribed account), each caller gets its own copy. Only to look at
        is a database error "none"; before a change (quiet False) it is raised, so nobody's
        subscriptions are saved over."""
        if self.folder is None:
            return {"users": {}}
        try:
            data = self._store().document("push", self.folder / PUSH_FILE)
        except sqlite3.Error:
            if not quiet:
                raise
            return {"users": {}}
        if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
            return {"users": {}}
        return data

    def _write(self, data: dict) -> None:
        self._store().save_document("push", data)

    def subscribed(self) -> set[str]:
        if self.folder is None:
            return set()
        return {user for user, subs in self._read()["users"].items() if subs}

    def subscribe(
        self,
        user: str,
        endpoint: str,
        origin: str | None,
        keys: dict | None = None,
        session: str | None = None,
    ) -> None:
        data = self._read(quiet=False)
        # One browser belongs to one account: a new login there takes it over.
        for subs in data["users"].values():
            subs[:] = [s for s in subs if s.get("endpoint") != endpoint]
        for shown in [e for e in self.delivered if e == endpoint]:
            del self.delivered[shown]
        subs = data["users"].setdefault(user, [])
        entry = {"endpoint": endpoint, "at": int(self.clock())}
        if keys and keys_ok(keys.get("p256dh"), keys.get("auth")):
            entry["p256dh"], entry["auth"] = keys["p256dh"], keys["auth"]
        if session:
            entry["session"] = session
        subs.append(entry)
        del subs[:-MAX_SUBSCRIPTIONS]
        if origin:
            data["origin"] = origin
        data["users"] = {u: s for u, s in data["users"].items() if s}
        self._write(data)

    def unsubscribe(self, user: str, endpoint: str | None = None) -> None:
        if self.folder is None:
            return
        data = self._read(quiet=False)
        subs = data["users"].get(user) or []
        kept = [s for s in subs if endpoint is not None and s.get("endpoint") != endpoint]
        if len(kept) != len(subs):
            if kept:
                data["users"][user] = kept
            else:
                data["users"].pop(user, None)
            self._write(data)
        if endpoint is None:
            self.pending.pop(user, None)
        for s in subs:
            if endpoint is None or s.get("endpoint") == endpoint:
                self.delivered.pop(s.get("endpoint"), None)

    def rename(self, old: str, new: str) -> None:
        if self.folder is None:
            return
        data = self._read(quiet=False)
        if old in data["users"]:
            data["users"][new] = data["users"].pop(old)
            self._write(data)
        if old in self.pending:
            self.pending[new] = self.pending.pop(old)

    # Sending -----------------------------------------------------------------

    def take(self, user: str, endpoint) -> list[dict]:
        """What happened for this account in the last minutes that this browser has not
        shown yet. Each browser of the account (PC and phone) gets it once."""
        mine = {s.get("endpoint") for s in self._read()["users"].get(user) or []}
        if endpoint not in mine:
            return []
        # Read once (audit 6, 6C-7): the comprehension parsed push.json again for every
        # browser in `delivered`, quadratic in the number of subscriptions.
        endpoints = self._all_endpoints()
        for gone in [e for e in self.delivered if e not in endpoints]:
            del self.delivered[gone]
        now = self.clock()
        items = [i for i in self.pending.get(user, []) if now - i["queued"] < PENDING_SECONDS]
        shown = self.delivered.get(endpoint, 0)
        fresh = [i for i in items if i["seq"] > shown]
        if fresh:
            self.delivered[endpoint] = fresh[-1]["seq"]
        return [{k: v for k, v in i.items() if k not in ("queued", "seq")} for i in fresh]

    def _all_endpoints(self) -> set:
        return {s.get("endpoint") for subs in self._read()["users"].values() for s in subs}

    def notify(self, users, item: dict) -> None:
        """Queue `item` for each account and wake its browsers."""
        if not self.enabled:
            return
        subscribed = self.subscribed()  # once, not once per account (audit 3)
        users = [u for u in users if u in subscribed]
        if not users:
            return
        for user in users:
            queue = self.pending.setdefault(user, [])
            self._seq += 1
            queue.append({**item, "queued": self.clock(), "seq": self._seq})
            del queue[:-PENDING_KEEP]
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        # A red ping is urgent; an answer to one is not (audit 2).
        urgent = bool(item.get("ping")) and not item.get("answer")
        task = loop.create_task(self.send(users, urgent=urgent, item=item))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def send(self, users, urgent: bool = False, item: dict | None = None) -> None:
        data = self._read()
        origin = data.get("origin") or ""
        subject = origin if origin.startswith("https://") else "mailto:wabot@example.invalid"
        key = self.public_key()
        if key is None:
            return
        gone, jobs = [], []
        for user in users:
            for sub in list(data["users"].get(user) or []):
                endpoint = sub.get("endpoint")
                if not endpoint_ok(endpoint):
                    gone.append((user, endpoint))
                    continue
                if sub.get("session") and not self.alive(sub["session"]):
                    continue  # that browser logged out or its login ended
                if not sub.get("session") and not self.user_alive(user):
                    continue  # an older subscription and the account is logged out
                headers = {
                    "TTL": str(PENDING_SECONDS),
                    "Urgency": "high" if urgent else "normal",
                    "Authorization": f"vapid t={self._jwt(endpoint, subject)}, k={key}",
                }
                body = b""
                if item is not None and sub.get("p256dh") and sub.get("auth"):
                    clean = {k: v for k, v in item.items() if k not in ("queued", "seq")}
                    payload = {"lang": self.lang_of(user), "items": [clean]}
                    try:
                        body = encrypt(
                            json.dumps(payload, ensure_ascii=False).encode(),
                            sub["p256dh"],
                            sub["auth"],
                        )
                    except ValueError:
                        # One browser's broken keys must not stop the others (audit 4).
                        log.info("Push keys of one browser cannot be used; skipped")
                        continue
                    headers["Content-Encoding"] = "aes128gcm"
                    headers["Content-Type"] = "application/octet-stream"
                jobs.append((user, endpoint, headers, body))
        if not jobs:
            return
        statuses = await self._post_all(jobs)
        # 403 from every push service at once means our own key or token is refused (a
        # wrong clock, say), not that every browser changed its key: keep them (audit 2).
        refused_all = len(statuses) >= 2 and all(s == 403 for s in statuses)
        for (user, endpoint, _, _), status in zip(jobs, statuses, strict=True):
            # 404/410: the browser dropped it. 403: made for another key, but one 403 can
            # also be a push service having a bad minute: gone only after a few in a row
            # (audit 3).
            if status in (404, 410):
                gone.append((user, endpoint))
            elif status == 403 and not refused_all:
                self.refusals[endpoint] = self.refusals.get(endpoint, 0) + 1
                if self.refusals[endpoint] >= REFUSALS_BEFORE_GONE:
                    gone.append((user, endpoint))
            elif isinstance(status, int) and 200 <= status < 300:
                self.refusals.pop(endpoint, None)
        for _, endpoint in gone:
            self.refusals.pop(endpoint, None)
        for user, endpoint in gone:
            self.unsubscribe(user, endpoint)

    async def _post_all(self, jobs) -> list:
        """All at once, so one slow push service does not hold up the others."""

        async def one(endpoint, headers, body, session):
            try:
                if session is None:
                    return await self.post(endpoint, headers, body)
                return await self.post(endpoint, headers, body, session)
            except Exception:  # noqa: BLE001 - a push service being down is not our error
                return None

        if self.post is not http_post:
            return await asyncio.gather(*(one(e, h, b, None) for _, e, h, b in jobs))
        import aiohttp

        timeout = aiohttp.ClientTimeout(total=SEND_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            return await asyncio.gather(*(one(e, h, b, session) for _, e, h, b in jobs))
