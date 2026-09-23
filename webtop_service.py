import asyncio
import logging
import secrets
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urljoin, urlsplit

import httpx
from webtop import WebtopClient, WebtopLoginError
from webtop.models import WebtopSession
from config import WEBTOP_USERNAME, WEBTOP_PASSWORD, WEBTOP_DATA, WEBTOP_BASE_URL

DEVICE_JSON = (
    '{"isMobile":false,"isTablet":false,"isDesktop":true,'
    '"getDeviceType":"Desktop","os":"Windows","osVersion":"10",'
    '"browser":"Chrome","browserVersion":"147.0.0.0","browserMajorVersion":147,'
    '"screen_resolution":"1920 x 1080","cookies":true,'
    '"userAgent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"}'
)
_DEVICE_ID_FILE = Path(__file__).with_name(".device_id")


def _device_id() -> str:
    """Return a stable random identifier created locally for this install."""
    try:
        value = _DEVICE_ID_FILE.read_text(encoding="ascii").strip()
        if len(value) == 40 and all(char in "0123456789abcdef" for char in value):
            return value
    except OSError:
        pass

    value = secrets.token_hex(20)
    try:
        _DEVICE_ID_FILE.write_text(value, encoding="ascii")
    except OSError:
        logging.getLogger(__name__).warning(
            "Could not persist the local device id; using a temporary value"
        )
    return value


UNIQUE_ID = _device_id()


class PatchedWebtopClient(WebtopClient):
    """Adds UniqueId / captcha / deviceDataJson fields missing from base library."""

    async def login(self) -> WebtopSession:
        logger.info("Starting Webtop login")
        resp = await self._http.post(
            "/server/api/user/LoginByUserNameAndPassword",
            json={
                "UserName": self._username,
                "Password": self._password,
                "Data": self._data,
                "RememberMe": self._remember_me,
                "BiometricLogin": self._biometric_login,
                "UniqueId": UNIQUE_ID,
                "captcha": "",
                "deviceDataJson": DEVICE_JSON,
            },
        )
        if resp.status_code != 200:
            logger.error("Webtop login failed with status %s", resp.status_code)
            raise WebtopLoginError(f"Login failed ({resp.status_code})")

        body = resp.json()
        data = body.get("data", {})
        token = data.get("token", "")

        # Set auth cookie for subsequent requests
        self._http.cookies.set("webToken", token, domain=self._http.base_url.host)

        session = WebtopSession(
            token=token,
            user_id=data.get("userId"),
            student_id=data.get("studentId"),
            school_id=data.get("schoolId"),
            school_name=data.get("schoolName"),
            first_name=data.get("firstName"),
            last_name=data.get("lastName"),
            raw_login_data=data,
        )
        self._session = session
        logger.info("Webtop login succeeded")
        return session

logger = logging.getLogger(__name__)


def _current_study_year() -> int:
    """Israeli academic year ends in the returned year (e.g. 2025-2026 → 2026)."""
    today = date.today()
    return today.year + 1 if today.month >= 9 else today.year


SESSION_TTL = 3 * 3600  # re-login every 3 hours
MAX_MESSAGE_FILE_BYTES = 20 * 1024 * 1024


class WebtopService:
    def __init__(self):
        self._client: Optional[WebtopClient] = None
        self._student_data: Dict[str, Any] = {}
        self._lock = asyncio.Lock()
        self._login_time: float = 0.0

    async def _build_client(self) -> PatchedWebtopClient:
        kwargs: Dict[str, Any] = dict(
            username=WEBTOP_USERNAME,
            password=WEBTOP_PASSWORD,
            auto_login=True,
        )
        if WEBTOP_DATA:
            kwargs["data"] = WEBTOP_DATA
        if WEBTOP_BASE_URL:
            kwargs["base_url"] = WEBTOP_BASE_URL
        return PatchedWebtopClient(**kwargs)

    async def _do_login(self):
        """Create client, login, and load student/period data."""
        if self._client:
            try:
                await self._client.close()
            except Exception:
                pass
        self._client = await self._build_client()
        await self._client.login()
        self._login_time = time.monotonic()
        await self._load_student_data()

    async def _ensure_client(self) -> WebtopClient:
        age = time.monotonic() - self._login_time
        if self._client is None or age > SESSION_TTL:
            if age > SESSION_TTL and self._client is not None:
                logger.info("Session TTL reached (%.0f min), re-logging in...", age / 60)
            await self._do_login()
        return self._client

    async def _call(self, coro):
        """Run an API coroutine, retrying once on auth/session failure."""
        try:
            return await coro
        except Exception as exc:
            err = str(exc).lower()
            if any(x in err for x in ("401", "403", "unauthorized", "login", "token", "expired", "session")):
                logger.warning("Authentication expired; resetting the session and retrying")
                self._client = None
                self._login_time = 0.0
                await self._ensure_client()
                return await coro
            raise

    async def _load_student_data(self):
        try:
            dashboard = await self._client.get_students()
            if isinstance(dashboard, dict) and "data" in dashboard:
                data = dashboard["data"]
                if isinstance(data, dict) and "childrens" in data:
                    children = data["childrens"]
                    if children and isinstance(children, list):
                        self._student_data = children[0]
                        logger.info("Student profile loaded")
        except Exception:
            logger.exception("Failed to load the student profile")

    # periodID is inert on the observed API paths, and the endpoints answer
    # identically for periodID 0 and for the previous year's id —
    # the server resolves the year from studyYear alone. The old code chased
    # the id through a grades fallback that could only ever set a value that
    # changed nothing, so the whole probe is gone. Verified 2026-09-01 against
    # grades, discipline and homework.

    # ── helpers ──────────────────────────────────────────────────────────────

    def _get_field(self, *candidates: str) -> str:
        for key in candidates:
            val = self._student_data.get(key)
            if val is not None:
                return str(val)
        return ""

    @property
    def encrypted_student_id(self) -> str:
        return self._get_field(
            "id", "encryptedStudentId", "encrypted_student_id", "encryptId", "encryptedId"
        )

    @property
    def class_code(self) -> str:
        return self._get_field("classCode", "class_code", "classId", "classSymbol")

    @property
    def class_number(self) -> int:
        val = self._get_field("classNum", "classNumber", "class_number", "gradeNumber", "grade")
        try:
            return int(val)
        except (ValueError, TypeError):
            return 0

    @property
    def student_name(self) -> str:
        first = self._student_data.get("firstName", "")
        last = self._student_data.get("lastName", "")
        return f"{first} {last}".strip() or "התלמיד"

    # ── public API ────────────────────────────────────────────────────────────

    async def get_schedule(self, week_index: int = 0) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            study_year = _current_study_year()
            resp = await self._call(client.request(
                "POST",
                "/server/api/PupilCard/GetPupilScheduale",
                json={
                    "weekIndex": week_index,
                    "viewType": 0,
                    "studyYear": study_year,
                    "studyYearName": "",
                    "studentID": self.encrypted_student_id,
                    "studentName": self.student_name,
                    "classCode": self.class_code,
                    "moduleID": 10,
                    "periodID": 0,
                    "periodName": "",
                },
            ))
            if resp.status_code != 200:
                raise Exception(f"Schedule request failed ({resp.status_code}): {resp.text[:300]}")
            return resp.json()

    async def get_homework(self, week_index: int = 0) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            resp = await self._call(client.request(
                "POST",
                "/server/api/PupilCard/GetPupilLessonsAndHomework",
                json={
                    "weekIndex": week_index,
                    "viewType": 0,
                    "studyYear": _current_study_year(),
                    "studyYearName": "",
                    "studentID": self.encrypted_student_id,
                    "studentName": self.student_name,
                    "classCode": self.class_code,
                    "moduleID": 11,
                    "periodID": 0,
                    "periodName": "",
                },
            ))
            if resp.status_code != 200:
                raise Exception(f"GetPupilLessonsAndHomework failed ({resp.status_code})")
            return resp.json()

    async def get_notifications(self) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            return await self._call(client.get_preview_unread_notifications())

    async def get_messages(self, page_id: int = 1) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            return await self._call(client.get_messages_inbox(page_id=page_id))

    async def get_message_details(self, message_id: str) -> Any:
        """Fetch the full inbox message; the inbox list contains metadata only."""
        try:
            return await self._get_message_details_once(message_id)
        except Exception:
            logger.warning("Message detail request failed; refreshing the session")
            await self.reset()
            return await self._get_message_details_once(message_id)

    async def _get_message_details_once(self, message_id: str) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            resp = await client.request(
                "POST",
                "/server/api/messageBox/GetMessagesInboxData",
                # Match the inbox view in Webtop. Omitting IsInbox returns
                # attachment tokens for the wrong storage context.
                json={
                    "MessageId": message_id,
                    "FilterId": 0,
                    "IsInbox": True,
                    "hasRead": None,
                },
            )
            if resp.status_code != 200:
                raise Exception(f"GetMessagesInboxData failed ({resp.status_code})")
            payload = resp.json()
            if payload.get("status") is False or not isinstance(
                (payload.get("data") or {}).get("messageData"), dict
            ):
                raise RuntimeError("Webtop did not return the inbox message details")
            return payload

    async def download_message_file(self, file_info: dict) -> tuple[bytes, str]:
        """Download and validate an attachment, refreshing auth once if needed."""
        try:
            return await self._download_message_file_once(file_info)
        except (FileNotFoundError, ValueError):
            raise
        except Exception as exc:
            logger.warning(
                "Attachment request failed; refreshing the session: %s", exc
            )
            await self.reset()
            return await self._download_message_file_once(file_info)

    async def _download_message_file_once(
        self, file_info: dict
    ) -> tuple[bytes, str]:
        file_url = str(file_info.get("fileUrl") or "")
        if not file_url:
            raise ValueError("Attachment URL is missing")

        raw_name = str(file_info.get("fileName") or "attachment.bin")
        filename = raw_name.replace("\\", "/").rsplit("/", 1)[-1].strip()
        filename = "".join(char for char in filename if ord(char) >= 32)[:180]
        if not filename:
            filename = "attachment.bin"

        async with self._lock:
            client = await self._ensure_client()
            base_url = str(client._http.base_url)
            absolute_url = urljoin(base_url, file_url)
            base_host = (urlsplit(base_url).hostname or "").lower()
            parsed = urlsplit(absolute_url)
            if parsed.scheme != "https" or (parsed.hostname or "").lower() != base_host:
                raise ValueError("Attachment URL is outside the Webtop server")

            async with client._http.stream("GET", absolute_url) as response:
                if response.status_code != 200:
                    raise Exception(
                        f"Attachment download failed ({response.status_code})"
                    )
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_MESSAGE_FILE_BYTES:
                    raise ValueError("Attachment is larger than 20 MB")
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_MESSAGE_FILE_BYTES:
                        raise ValueError("Attachment is larger than 20 MB")
                content_type = response.headers.get("content-type", "").lower()
                leading = bytes(content[:256]).lstrip().lower()
                if not content:
                    raise RuntimeError("Webtop returned an empty attachment")
                if "text/html" in content_type or leading.startswith(
                    (b"<!doctype html", b"<html")
                ):
                    raise RuntimeError(
                        "Webtop returned an HTML page instead of the attachment"
                    )
                # These are error responses, not documents. Do not substitute
                # unrelated local files based on their name or byte size.
                if bytes(content).strip() in (b"1", b"FileNotFound"):
                    raise FileNotFoundError("Webtop attachment download returned no file")
        return bytes(content), filename

    async def save_message_signature(
        self,
        message_id: str,
        student_id: str,
        signature: str,
        option_id: Any = None,
        notes: str = "",
    ) -> Any:
        """Submit a parent signature for an eligible inbox message."""
        async with self._lock:
            client = await self._ensure_client()
            session = getattr(client, "_session", None)
            signer_id = getattr(session, "user_id", None)
            if signer_id is None:
                raise Exception("Webtop signer ID is unavailable")

            payload = {
                "messageId": message_id,
                "notes": notes,
                "signerId": signer_id,
                "studentID": student_id,
                "signature": signature,
            }
            if option_id is not None:
                payload["optionID"] = str(option_id)

            resp = await client.request(
                "POST",
                "/server/api/messageBox/SaveMessageSignature",
                json=payload,
            )
            if resp.status_code != 200:
                raise Exception(f"SaveMessageSignature failed ({resp.status_code})")
            return resp.json()

    async def get_discipline_events(self) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            resp = await client.request(
                "POST",
                "/server/api/PupilCard/GetPupilDiciplineEvents",
                json={
                    "weekIndex": 0,
                    "viewType": 0,
                    "studyYear": _current_study_year(),
                    "studyYearName": "",
                    "studentID": self.encrypted_student_id,
                    "studentName": self.student_name,
                    "classCode": self.class_code,
                    "moduleID": 4,
                    "periodID": 0,
                    "periodName": "",
                },
            )
            if resp.status_code != 200:
                raise Exception(f"GetPupilDiciplineEvents failed ({resp.status_code})")
            return resp.json()

    async def get_grades(self) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            resp = await client.request(
                "POST",
                "/server/api/PupilCard/GetPupilGrades",
                json={
                    "weekIndex": 0,
                    "viewType": 0,
                    "studyYear": _current_study_year(),
                    "studyYearName": "",
                    "studentID": self.encrypted_student_id,
                    "studentName": self.student_name,
                    "classCode": self.class_code,
                    "moduleID": 6,
                    "periodID": 0,
                    "periodName": "",
                },
            )
            if resp.status_code != 200:
                raise Exception(f"GetPupilGrades failed ({resp.status_code})")
            return resp.json()

    async def get_raw_dashboard(self) -> Any:
        async with self._lock:
            client = await self._ensure_client()
            return await client.get_students()

    async def reset(self):
        async with self._lock:
            if self._client:
                await self._client.close()
            self._client = None
            self._student_data = {}

    async def close(self):
        if self._client:
            await self._client.close()


# module-level singleton
webtop = WebtopService()
