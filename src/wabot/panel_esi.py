"""EVE login (SSO) and ESI for the panel: characters people connect, and what is read of them.

An account connects up to five characters and picks what they are used for (FEATURES); EVE
is asked for the scopes of the picked features only. The refresh tokens and the Client
Secret are kept encrypted (AES-GCM) with a key file that install.sh makes and the nightly
backup leaves out; no route, log line or audit entry shows them.

Whether a character is in game is read every minute, its system and ship every 10 seconds
while it is in game. An answer that did not come (5xx, time-out, a rate limit) changes
nothing, and after a few of them in a row EVE is left alone for a while: only EVE saying "offline" makes a character offline, and only a refused login
makes it need a new one. The characters live in memory and are written after each round.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import re
import secrets
import time
from calendar import timegm
from dataclasses import dataclass, field, fields
from urllib.parse import urlencode

import aiohttp
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

LOG = logging.getLogger("wabot.panel")

SSO_URL = "https://login.eveonline.com"
ESI_URL = "https://esi.evetech.net/latest"
SSO_ISSUERS = ("https://login.eveonline.com", "login.eveonline.com")
USER_AGENT = "Wabot-panel (map)"
# What a connected character can be used for. A new use is one more entry here: the page
# lists them, and EVE is asked for the scopes of the chosen ones.
FEATURES = {
    "map": {
        "name": "Map",
        "text": "Reads your location, ship and whether you are in game. All three are needed.",
        "scopes": (
            "esi-location.read_location.v1",
            "esi-location.read_ship_type.v1",
            "esi-location.read_online.v1",
        ),
    },
}
MAX_CHARACTERS = 5
ONLINE_SECONDS = 60  # ESI keeps the online answer that long
PLACE_SECONDS = 10
PUBLIC_SECONDS = 12 * 3600  # corporation and alliance
ROUND_SECONDS = 5
OUTAGE_SECONDS = 120  # no answer at all for this long: the page says so
STALE_SECONDS = 300  # others got answers, this character none for so long: "no data"
FAILURES = 5  # failed answers in a row before everyone pauses...
PAUSE_SECONDS = 30  # ...this long (ESI allows 100 errors a minute)
ERRORS_LEFT = 20  # ESI's own count of what is left of them
RETRY_SECONDS = 60  # the longest wait of one character after failed answers
KEYS_SECONDS = 60  # the SSO's keys are not read more often
MAX_GAP_SECONDS = 3 * ONLINE_SECONDS  # a longer hole between two answers is not time in game
STATE_SECONDS = 15 * 60  # to log in on EVE's page
DAYS_KEPT = 30
PARALLEL = 10


class EsiProblem(Exception):
    """A text for the person who is connecting a character."""


class EsiDown(Exception):
    """No usable answer this time; nothing is known, nothing changes."""

    def __init__(self, why: str, own: bool = False):
        super().__init__(why)
        self.own = own  # only this character has the trouble, EVE answers for others


class NeedsLogin(Exception):
    """EVE refused the stored login, or it no longer covers the chosen features."""


@dataclass
class Character:
    character_id: int
    account: str
    name: str
    owner: str
    token: bytes = field(repr=False)
    features: str
    connected_at: float
    needs_login: bool = False
    fetched_at: float | None = None
    online: bool | None = None  # None: not known
    last_login: float | None = None
    system_id: int | None = None
    ship_type_id: int | None = None
    place_at: float | None = None
    system_since: float | None = None  # connected_at until the first change of system
    system_online: float = 0.0  # seconds in game since then
    corporation_id: int | None = None
    alliance_id: int | None = None
    birthday: float | None = None
    public_at: float | None = None

    def uses(self, feature: str) -> bool:
        return feature in self.features.split() and not self.needs_login


COLUMNS = tuple(f.name for f in fields(Character))


@dataclass
class Live:
    """What is only kept while the panel runs."""

    access: str = field(default="", repr=False)
    expires: float = 0.0
    online_due: float = 0.0
    place_due: float = 0.0
    public_due: float = 0.0
    failed: int = 0  # answers in a row that did not come
    alone: float | None = None  # since when it fails although EVE answers for others
    failed_at: float = 0.0
    measured: tuple | None = None  # (time, in game) of the last answer
    busy: bool = False


def scopes_of(features) -> list[str]:
    return sorted({scope for name in features for scope in FEATURES[name]["scopes"]})


def eve_time(text) -> float | None:
    """ "2026-12-22T14:10:00Z" as a timestamp."""
    try:
        return float(timegm(time.strptime(str(text)[:19], "%Y-%m-%dT%H:%M:%S")))
    except ValueError:
        return None


def eve_day(at: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(max(0, at)))


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def signature_ok(key: dict, signed: bytes, signature: bytes) -> bool:
    """One of the two kinds of keys EVE's SSO publishes."""
    number = {name: int.from_bytes(_unb64(key[name])) for name in "nexy" if name in key}
    try:
        if key.get("kty") == "RSA":
            public = rsa.RSAPublicNumbers(number["e"], number["n"]).public_key()
            public.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
        else:
            curve = ec.EllipticCurvePublicNumbers(number["x"], number["y"], ec.SECP256R1())
            half = len(signature) // 2
            pair = (int.from_bytes(signature[:half]), int.from_bytes(signature[half:]))
            curve.public_key().verify(
                encode_dss_signature(*pair), signed, ec.ECDSA(hashes.SHA256())
            )
    except (InvalidSignature, KeyError, ValueError):
        return False
    return True


class Esi:
    def __init__(self, panel):
        self.panel = panel
        self.started = panel.clock()
        self.failures = 0  # failed ESI answers in a row, all characters
        self.pause_until = 0.0  # ESI asked everyone to wait
        self.states: dict = {}  # SSO state -> [account, features, until]
        self.connecting: list = []  # the same for logins being finished right now
        self.live: dict[int, Live] = {}
        self.shown: dict[str, int] = {}  # account -> the character other players see
        self.polled: dict[str, float] = {}  # account -> last look at the map
        self._keys: list = []  # the SSO's public keys
        self._keys_at = -1e12
        self._slots = asyncio.Semaphore(PARALLEL)
        self._asking: dict[int, asyncio.Task] = {}  # character -> its running questions
        self._revoking: set[asyncio.Task] = set()
        self._changed: list[Character] = []  # not written yet
        self._chars: dict[int, Character] | None = None
        self._session: aiohttp.ClientSession | None = None
        self._played: dict = {}  # (account, day) -> seconds not written yet
        self._counted: dict[str, float] = {}  # account -> time in game counted up to here
        self._tidy = ""  # the day old rows were last removed

    # Storage -----------------------------------------------------------------------

    @property
    def characters(self) -> dict[int, Character]:
        if self._chars is None:
            store = self.panel.store
            with store.lock:
                rows = store.db.execute(
                    f"SELECT {', '.join(COLUMNS)} FROM esi_characters"
                ).fetchall()
            found = (Character(*row) for row in rows)
            self._chars = {c.character_id: c for c in found}
            for c in self._chars.values():
                c.needs_login = bool(c.needs_login)
                c.online = None if c.online is None else bool(c.online)
        return self._chars

    def of(self, account: str) -> list[Character]:
        return sorted(
            (c for c in self.characters.values() if c.account == account),
            key=lambda c: c.connected_at,
        )

    def save(self, characters) -> None:
        """The characters and the time in game counted since the last write."""
        today = eve_day(self.panel.clock())
        played = self._played
        rows = [
            tuple(getattr(c, name) for name in COLUMNS)
            for c in characters
            if self.characters.get(c.character_id) is c  # not disconnected meanwhile
        ]
        if not rows and not played and self._tidy == today:
            return
        with self.panel.store.write() as db:
            db.executemany(
                f"INSERT OR REPLACE INTO esi_characters ({', '.join(COLUMNS)})"
                f" VALUES ({', '.join('?' * len(COLUMNS))})",
                rows,
            )
            db.executemany(
                "INSERT INTO esi_days (account, day, online) VALUES (?, ?, ?)"
                " ON CONFLICT (account, day) DO UPDATE SET online = online + excluded.online",
                [(account, day, seconds) for (account, day), seconds in played.items()],
            )
            if self._tidy != today:
                oldest = eve_day(self.panel.clock() - (DAYS_KEPT - 1) * 86400)
                db.execute("DELETE FROM esi_days WHERE day < ?", (oldest,))
        self._played, self._tidy = {}, today  # only once it is written

    def days(self) -> dict[str, list]:
        """{account: [(day, seconds in game, map opens, last open)]}, the last 30 days."""
        store, out = self.panel.store, {}
        oldest = eve_day(self.panel.clock() - (DAYS_KEPT - 1) * 86400)
        with store.lock:
            rows = store.db.execute(
                "SELECT account, day, online, opens, opened_at FROM esi_days WHERE day >= ?",
                (oldest,),
            ).fetchall()
        for account, *rest in rows:
            out.setdefault(account, []).append(tuple(rest))
        return out

    def looked(self, account: str) -> None:
        """The account's page asked for the players: a new look at the map after 10 minutes
        without one, or on a new day. Right after a restart it is the page that was open
        before, when it was already counted today."""
        now, last = self.panel.clock(), self.polled.get(account, -1e12)
        self.polled[account] = now
        if now - last < 600 and eve_day(now) == eve_day(last):
            return
        restarted = " WHERE opens = 0" if now - self.started < 120 else ""
        with self.panel.store.write() as db:
            db.execute(
                "INSERT INTO esi_days (account, day, opens, opened_at) VALUES (?, ?, 1, ?)"
                " ON CONFLICT (account, day) DO UPDATE SET opens = opens + 1,"
                " opened_at = excluded.opened_at" + restarted,
                (account, eve_day(now), now),
            )

    def rename(self, old: str, new: str) -> None:
        for c in self.of(old):
            c.account = new
        self._played = {
            (new if account == old else account, day): seconds
            for (account, day), seconds in self._played.items()
        }
        for kept in (self.shown, self.polled, self._counted):
            if old in kept:
                kept[new] = kept.pop(old)
        for login in [*self.states.values(), *self.connecting]:
            if login[0] == old:
                login[0] = new
        with self.panel.store.write() as db:
            db.execute("DELETE FROM esi_days WHERE account = ?", (new,))
            for table in ("esi_characters", "esi_days", "map_rights_log"):
                db.execute(f"UPDATE {table} SET account = ? WHERE account = ?", (new, old))
            db.execute("UPDATE map_rights_log SET admin = ? WHERE admin = ?", (new, old))

    def forget(self, account: str) -> None:
        """A removed account: its characters, logins and numbers go."""
        mine = self.of(account)
        self.states = {k: v for k, v in self.states.items() if v[0] != account}
        for login in self.connecting:
            if login[0] == account:
                login[0] = None
        self._played = {k: v for k, v in self._played.items() if k[0] != account}
        for kept in (self.shown, self.polled, self._counted):
            kept.pop(account, None)
        with self.panel.store.write() as db:
            db.execute("DELETE FROM esi_days WHERE account = ?", (account,))
        self.disconnect(*mine)

    # The key, the app's own login and our groups -----------------------------------

    def _cipher(self) -> AESGCM | None:
        path = self.panel.esi_key_path
        try:
            key = base64.b64decode(path.read_text(encoding="ascii").strip(), validate=True)
            return AESGCM(key) if len(key) == 32 else None
        except (AttributeError, OSError, ValueError):
            return None

    def encrypt(self, text: str, what: str) -> bytes:
        cipher = self._cipher()
        if cipher is None:
            raise EsiProblem("EVE login is not set up on this server.")
        nonce = secrets.token_bytes(12)
        return nonce + cipher.encrypt(nonce, text.encode(), what.encode())

    def decrypt(self, data: bytes, what: str) -> str | None:
        cipher = self._cipher()
        if cipher is None:
            return None
        try:
            return cipher.decrypt(data[:12], data[12:], what.encode()).decode()
        except (InvalidTag, ValueError):
            return None

    def settings(self) -> dict:
        found = self.panel.options().get("esi")
        return found if isinstance(found, dict) else {}

    def client(self) -> tuple[str, str] | None:
        """(Client ID, Client Secret) once an admin has saved them."""
        found = self.settings()
        client_id, sealed = found.get("client_id"), found.get("secret")
        if not client_id or not sealed:
            return None
        secret = self.decrypt(base64.b64decode(sealed), "secret")
        return (client_id, secret) if secret else None

    def groups(self) -> dict[int, str]:
        """Our corporations and alliances, {ID: name}."""
        return {int(key): name for key, name in (self.settings().get("groups") or {}).items()}

    # Requests ----------------------------------------------------------------------

    async def http(self, method: str, url: str, **options) -> tuple[int, dict, object]:
        """(status, headers, JSON). Tests put their own in place."""
        if self._session is None:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=15), headers={"User-Agent": USER_AGENT}
            )
        async with self._session.request(method, url, **options) as response:
            try:
                body = await response.json(content_type=None)
            except ValueError:
                body = None
            return response.status, dict(response.headers), body

    async def _ask(self, method: str, url: str, **options) -> tuple[int, dict, object]:
        try:
            return await self.http(method, url, **options)
        except (aiohttp.ClientError, OSError, TimeoutError) as exc:
            raise EsiDown(type(exc).__name__) from None

    async def _sso(self, path: str, form: dict) -> tuple[int, object]:
        client = self.client()
        if client is None:
            raise EsiDown("no client")
        login = base64.b64encode(":".join(client).encode()).decode()
        status, _, body = await self._ask(
            "POST", SSO_URL + path, data=form, headers={"Authorization": "Basic " + login}
        )
        return status, body

    async def claims(self, token) -> dict:
        """What a signed access token says. EsiDown when it is not one of EVE's for us."""
        try:
            head, body, signature = token.split(".")
            header, said = json.loads(_unb64(head)), json.loads(_unb64(body))
            signed, signature = f"{head}.{body}".encode(), _unb64(signature)
            kid = header["kid"]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise EsiDown("unreadable token") from None

        def good() -> bool:
            return any(
                k.get("kid") == kid and signature_ok(k, signed, signature) for k in self._keys
            )

        if not good():
            # EVE may put a new key under the same name.
            if self.panel.clock() - self._keys_at < KEYS_SECONDS:
                raise EsiDown("bad signature")
            status, _, found = await self._ask("GET", SSO_URL + "/oauth/jwks")
            if status != 200 or not isinstance(found, dict):
                raise EsiDown("no keys")
            self._keys = [key for key in found.get("keys") or [] if isinstance(key, dict)]
            self._keys_at = self.panel.clock()
            if not good():
                raise EsiDown("bad signature")
        client = self.client()
        audience = said.get("aud")
        audience = audience if isinstance(audience, list) else [audience]
        if (
            client is None
            or said.get("iss") not in SSO_ISSUERS
            or client[0] not in audience
            or "EVE Online" not in audience
            or not isinstance(said.get("exp"), (int, float))
            or said["exp"] <= self.panel.clock()
        ):
            raise EsiDown("token not for this panel")
        who = re.fullmatch(r"CHARACTER:EVE:(\d+)", str(said.get("sub")))
        if who is None:
            raise EsiDown("no character")
        scopes = said.get("scp") or []
        return {
            "id": int(who[1]),
            "name": str(said.get("name") or who[1]),
            "owner": str(said.get("owner") or ""),
            "scopes": set(scopes if isinstance(scopes, list) else [scopes]),
            "expires": float(said["exp"]),
        }

    def _still(self, c: Character, live: Live) -> None:
        """The character was disconnected or connected again while EVE was asked: this
        answer is about the old login."""
        if self.live.get(c.character_id) is not live:
            raise EsiDown("an old login")

    async def _access(self, c: Character, live: Live) -> str:
        if live.access and live.expires - 60 > self.panel.clock():
            return live.access
        refresh = self.decrypt(c.token, f"token:{c.character_id}")
        if refresh is None:
            if self._cipher() is None:
                raise EsiDown("no key file")
            raise NeedsLogin
        status, body = await self._sso(
            "/v2/oauth/token", {"grant_type": "refresh_token", "refresh_token": refresh}
        )
        self._still(c, live)
        body = body if isinstance(body, dict) else {}
        if status == 400 and body.get("error") == "invalid_grant":
            raise NeedsLogin
        if status != 200:
            raise EsiDown(f"SSO {status}")  # about this panel or EVE, not about one character
        renewed = body.get("refresh_token")
        if isinstance(renewed, str) and renewed and renewed != refresh:
            c.token = self.encrypt(renewed, f"token:{c.character_id}")
            self.save([c])  # the old one may be of no use any more
        said = await self.claims(body.get("access_token"))
        self._still(c, live)
        sold = c.owner and said["owner"] and said["owner"] != c.owner
        if (
            said["id"] != c.character_id
            or sold
            or not said["scopes"].issuperset(scopes_of(c.features.split()))
        ):
            raise NeedsLogin
        live.access, live.expires = body["access_token"], said["expires"]
        return live.access

    async def _esi(self, path: str, **options) -> tuple[int, object]:
        """One question to ESI. Nobody is asked for a while when ESI says to slow down, when
        few of its allowed errors are left, or after some failed answers in a row."""
        try:
            status, headers, body = await self._ask("GET", ESI_URL + path, **options)
        except EsiDown:
            self._failed()
            raise
        found = {key.lower(): value for key, value in headers.items()}
        left = str(found.get("x-esi-error-limit-remain", ""))
        if status in (420, 429) or (left.isdigit() and int(left) < ERRORS_LEFT):
            self._wait(found)
        elif status >= 500:
            self._failed()
        elif status == 200:
            self.failures = 0
        return status, body

    def _failed(self) -> None:
        self.failures += 1
        if self.failures >= FAILURES:
            self.pause_until = max(self.pause_until, self.panel.clock() + PAUSE_SECONDS)

    def _wait(self, found: dict) -> None:
        seconds = found.get("retry-after") or found.get("x-esi-error-limit-reset") or "60"
        seconds = int(seconds) if str(seconds).isdigit() else 60
        until = self.panel.clock() + min(max(seconds, 1), 900)
        self.pause_until = max(self.pause_until, until)

    async def _get(self, c: Character, live: Live, what: str) -> dict:
        for _ in range(2):  # a refused access token is renewed once
            access = await self._access(c, live)
            status, body = await self._esi(
                f"/characters/{c.character_id}/{what}/",
                headers={"Authorization": "Bearer " + access},
            )
            self._still(c, live)
            if status == 200 and isinstance(body, dict):
                return body
            if status not in (401, 403):
                break
            live.access = ""
        # 5xx, 420 and 429 are ESI's own trouble, however few characters they reach.
        raise EsiDown(f"ESI {status}", own=status < 500 and status not in (420, 429))

    # One character -------------------------------------------------------------------

    async def update(self, c: Character) -> bool:
        """Ask what is due; True when something was asked."""
        if self.characters.get(c.character_id) is not c:  # disconnected while it waited
            return False
        now = self.panel.clock()
        live = self.live.setdefault(c.character_id, Live())
        if live.busy or c.needs_login or now < self.pause_until:
            return False
        online_due = now >= live.online_due
        place_due = now >= live.place_due and (c.online or c.system_id is None)
        if not online_due and not place_due:
            return False
        live.busy = True
        try:
            if online_due:
                live.online_due = now + ONLINE_SECONDS
                self._online(c, live, await self._get(c, live, "online"))
            if c.online or c.system_id is None:
                live.place_due = now + PLACE_SECONDS
                location = await self._get(c, live, "location")
                self._place(c, location, await self._get(c, live, "ship"))
            live.failed, live.alone = 0, None
            if now >= live.public_due and now - (c.public_at or 0) >= PUBLIC_SECONDS:
                live.public_due = now + STALE_SECONDS  # not at every question when it fails
                await self._public(c)
        except NeedsLogin:
            c.needs_login, c.online, live.access = True, None, ""
        except EsiDown as exc:
            LOG.info("ESI: nothing new for character %s: %s", c.character_id, exc)
            live.failed += 1
            live.failed_at = now
            others = [
                self.live[n].failed > 0
                for n, one in self.characters.items()
                if one is not c and not one.needs_login and n in self.live
            ]
            # Its own trouble only while most of the others get their answers.
            if exc.own and sum(others) * 2 < len(others):
                live.alone = live.alone or now
            elif now - (live.alone or now) <= STALE_SECONDS:
                live.alone = None  # an outage; who was refused long before it stays refused
            wait = now + min(PLACE_SECONDS * 2 ** min(live.failed, 9), RETRY_SECONDS)
            live.place_due, live.online_due = wait, max(wait, live.online_due)
        finally:
            live.busy = False
        return True

    def _online(self, c: Character, live: Live, body: dict) -> None:
        if type(body.get("online")) is not bool:
            raise EsiDown("no online answer")
        now = self.panel.clock()
        before, live.measured = live.measured, (now, body["online"])
        c.online, c.fetched_at = body["online"], now
        c.last_login = eve_time(body.get("last_login")) or c.last_login
        if c.online and before and before[1] and now - before[0] <= MAX_GAP_SECONDS:
            c.system_online += now - before[0]
            # Two characters in game at once are one player's time once.
            start = max(before[0], self._counted.get(c.account, 0.0))
            if now > start:
                key = (c.account, eve_day(now))
                self._played[key] = self._played.get(key, 0.0) + now - start
                self._counted[c.account] = now

    def _place(self, c: Character, location: dict, ship: dict) -> None:
        system, hull = location.get("solar_system_id"), ship.get("ship_type_id")
        if type(system) is not int or type(hull) is not int:
            raise EsiDown("no place answer")
        now = self.panel.clock()
        if system != c.system_id:
            c.system_since = c.connected_at if c.system_id is None else now
            c.system_online = 0.0
        c.system_id, c.ship_type_id, c.place_at = system, hull, now
        c.fetched_at = now

    async def _public(self, c: Character) -> None:
        """Corporation, alliance and birthday: open to everyone, no login used."""
        status, body = await self._esi(f"/characters/{c.character_id}/")
        if status != 200 or not isinstance(body, dict):
            return
        corporation, alliance = body.get("corporation_id"), body.get("alliance_id")
        c.corporation_id = corporation if type(corporation) is int else None
        c.alliance_id = alliance if type(alliance) is int else None
        c.birthday = eve_time(body.get("birthday"))
        c.name = str(body.get("name") or c.name)
        c.public_at = self.panel.clock()

    async def _names(self) -> None:
        if self.panel.names is None:
            return
        ids = {
            i
            for c in self.characters.values()
            for i in (c.system_id, c.ship_type_id, c.corporation_id, c.alliance_id)
            if i
        }
        if ids - self.panel.names.known(ids).keys():
            await self.panel.names.resolve(ids)

    async def round(self) -> None:
        """Everything that is due now. A character EVE is slow about does not hold up the
        others: its answer is written after a later round."""

        async def one(c):
            try:
                async with self._slots:
                    if await self.update(c):
                        self._changed.append(c)
            except Exception as exc:  # only this character; asked again when it is due
                LOG.warning("ESI: character %s: %s", c.character_id, type(exc).__name__)
            finally:
                del self._asking[c.character_id]

        for number, c in self.characters.items():
            if number not in self._asking:
                self._asking[number] = asyncio.create_task(one(c))
        if self._asking:
            await asyncio.wait(self._asking.values(), timeout=ROUND_SECONDS)
        await self._names()
        self._write()

    def _write(self) -> None:
        self.save(self._changed)
        self._changed = []

    async def run(self, app):
        """Background work of the app (create_app in wabot.panel adds it)."""
        stop = asyncio.Event()

        async def loop():
            while not stop.is_set():
                try:
                    await self.round()
                except Exception as exc:  # the next round tries again
                    LOG.warning("ESI round failed: %s", type(exc).__name__)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), ROUND_SECONDS)

        task = asyncio.create_task(loop())
        yield
        stop.set()
        running = [task, *self._asking.values(), *self._revoking]
        for one in running:
            one.cancel()
        await asyncio.gather(*running, return_exceptions=True)
        try:
            self._write()
        except Exception as exc:  # the panel still closes in order
            LOG.warning("ESI: the last answers were not saved: %s", type(exc).__name__)
        if self._session is not None:
            await self._session.close()

    def silent(self) -> set[int]:
        """Characters EVE keeps refusing for some minutes while it answers for others: what
        is known of them is too old. An outage of ESI or of EVE's login makes nobody silent,
        also not in the minute after it, when the answers come back one by one."""
        newest = max((c.fetched_at or 0 for c in self.characters.values()), default=0)
        return {
            number
            for number, live in self.live.items()
            if live.alone is not None
            and live.failed >= FAILURES
            and live.failed_at - live.alone > STALE_SECONDS
            and newest > live.alone
            and newest - (self.characters[number].fetched_at or 0) > STALE_SECONDS
        }

    def outage(self, characters) -> float | None:
        """The time of the last answer about these characters when EVE has sent nothing for
        two minutes. The normal view asks only about the characters it shows."""
        known = [c.fetched_at or 0 for c in characters if not c.needs_login]
        if not known:
            return None
        last = max(known)
        # Nothing could come before the panel ran and the first of them was connected.
        since = max(self.started, min(c.connected_at for c in characters if not c.needs_login))
        if self.panel.clock() - max(last, since) < OUTAGE_SECONDS:
            return None
        return last or since

    # Connecting ----------------------------------------------------------------------

    def login_url(self, account: str, features: list[str], origin: str) -> str:
        """EVE's login page for these features. The state works once, for this account."""
        client = self.client()
        if client is None:
            raise EsiProblem("EVE login is not set up on this server.")
        now = self.panel.clock()
        self.states = {k: v for k, v in self.states.items() if v[2] > now}
        state = secrets.token_urlsafe(24)
        self.states[state] = [account, features, now + STATE_SECONDS]
        query = {
            "response_type": "code",
            "redirect_uri": origin + "/esi/callback",
            "client_id": client[0],
            "scope": " ".join(scopes_of(features)),
            "state": state,
        }
        return f"{SSO_URL}/v2/oauth/authorize?{urlencode(query)}"

    async def connect(self, account: str, code: str, state: str) -> tuple[Character, bool]:
        """(the character, whether it is new here) after EVE sent the person back."""
        wanted = self.states.pop(state, None)
        if wanted is None or wanted[0] != account or wanted[2] <= self.panel.clock():
            raise EsiProblem("This EVE login is too old. Start again.")
        self.connecting.append(wanted)
        try:
            return await self._connect(wanted, code)
        finally:
            self.connecting.remove(wanted)

    async def _connect(self, wanted: list, code: str) -> tuple[Character, bool]:
        features = wanted[1]
        try:
            status, body = await self._sso(
                "/v2/oauth/token", {"grant_type": "authorization_code", "code": code}
            )
            if status != 200 or not isinstance(body, dict):
                raise EsiDown(f"SSO {status}")
            said = await self.claims(body.get("access_token"))
        except EsiDown as exc:
            LOG.warning("EVE login failed: %s", exc)
            raise EsiProblem("EVE did not confirm this login. Try again.") from None
        refresh, problem = body.get("refresh_token"), None
        old = self.characters.get(said["id"])
        if old is not None and old.owner and said["owner"] and old.owner != said["owner"]:
            sold, old = old, None  # it has a new owner; the login of the one before is over
        else:
            sold = None
        account = wanted[0]  # renamed or removed while EVE was asked?
        if account is None:
            problem = "This account no longer exists."
        elif not isinstance(refresh, str) or not said["scopes"].issuperset(scopes_of(features)):
            problem = "EVE did not give all the permissions. Nothing was connected."
        elif old is not None and old.account != account:
            problem = "This character is connected to another account."
        elif old is None and sum(c is not sold for c in self.of(account)) >= MAX_CHARACTERS:
            problem = f"At most {MAX_CHARACTERS} characters. Disconnect one first."
        if problem:
            if isinstance(refresh, str):
                await self._revoke(refresh)
            raise EsiProblem(problem)
        token = self.encrypt(refresh, f"token:{said['id']}")
        if sold is not None:
            sold.token = b""  # EVE ended that login itself; nothing to give back
            self.disconnect(sold)
        new = old is None
        c = old or Character(
            said["id"], account, said["name"], said["owner"], b"", "", self.panel.clock()
        )
        c.token = token
        c.owner = c.owner or said["owner"]
        c.features, c.needs_login = " ".join(features), False
        self.live[c.character_id] = Live(access=body["access_token"], expires=said["expires"])
        self.characters[c.character_id] = c
        self.save([c])
        await self.update(c)
        await self._names()
        self.save([c])
        return c, new

    async def _revoke(self, refresh: str) -> None:
        with contextlib.suppress(EsiDown):
            await self._sso(
                "/v2/oauth/revoke", {"token_type_hint": "refresh_token", "token": refresh}
            )

    def disconnect(self, *characters: Character) -> None:
        """The login, position and ship are deleted here at once; EVE is told after that."""
        with self.panel.store.write() as db:
            db.executemany(
                "DELETE FROM esi_characters WHERE character_id = ?",
                [(c.character_id,) for c in characters],
            )
        for c in characters:
            self.characters.pop(c.character_id, None)
            self.live.pop(c.character_id, None)
            if self.shown.get(c.account) == c.character_id:
                del self.shown[c.account]
        for c in characters:
            refresh = self.decrypt(c.token, f"token:{c.character_id}")
            if refresh:  # nobody waits for EVE here
                task = asyncio.create_task(self._revoke(refresh))
                self._revoking.add(task)
                task.add_done_callback(self._revoking.discard)
