import json
import logging
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError, field_validator, model_validator
from starlette.middleware.sessions import SessionMiddleware


BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
logger = logging.getLogger(__name__)

AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID", "").strip()
AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY", "").strip()
AWS_ENDPOINT_URL_S3 = os.getenv("AWS_ENDPOINT_URL_S3", "").strip()
AWS_REGION = os.getenv("AWS_REGION", "").strip()
NEON_STORAGE_BUCKET = os.getenv("NEON_STORAGE_BUCKET", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
SESSION_SECRET = os.getenv("SESSION_SECRET", "")
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

missing_storage_settings = [
    name
    for name, value in (
        ("AWS_ACCESS_KEY_ID", AWS_ACCESS_KEY_ID),
        ("AWS_SECRET_ACCESS_KEY", AWS_SECRET_ACCESS_KEY),
        ("AWS_ENDPOINT_URL_S3", AWS_ENDPOINT_URL_S3),
        ("AWS_REGION", AWS_REGION),
        ("NEON_STORAGE_BUCKET", NEON_STORAGE_BUCKET),
    )
    if not value
]
if missing_storage_settings:
    raise RuntimeError(
        "Missing Neon Object Storage settings: "
        + ", ".join(missing_storage_settings)
        + ". Set them in your .env file."
    )
if (
    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?", NEON_STORAGE_BUCKET)
    or len(NEON_STORAGE_BUCKET) < 3
):
    raise RuntimeError(
        "NEON_STORAGE_BUCKET must be 3-63 characters, lowercase letters, numbers, "
        "or hyphens, and start and end with a letter or number."
    )
if not ADMIN_PASSWORD:
    raise RuntimeError("ADMIN_PASSWORD is required. Set it in your .env file.")
if len(SESSION_SECRET) < 32:
    raise RuntimeError("SESSION_SECRET must be at least 32 characters. Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\"")

Name = Annotated[str, StringConstraints(min_length=1, max_length=80)]
MessageText = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Instagram = Annotated[str, StringConstraints(max_length=79)]
Telegram = Annotated[str, StringConstraints(max_length=79)]
WhatsApp = Annotated[str, StringConstraints(max_length=16)]
MESSAGE_STATUSES = {
    "new": "New",
    "messaged": "Messaged",
    "solved": "Solved",
    "failed_to_solve": "Failed to solve",
}


class ContactDetails(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: Name
    instagram: Instagram = ""
    telegram: Telegram = ""
    whatsapp: WhatsApp = ""

    @field_validator("whatsapp")
    @classmethod
    def validate_whatsapp(cls, value: str) -> str:
        if value:
            if not re.fullmatch(r"\+[0-9]{2,15}", value):
                raise ValueError("Enter a WhatsApp number with its country calling code.")
            digits = value[1:]
            if len(digits) > 15:
                raise ValueError("The WhatsApp number must contain no more than 15 digits.")
            if digits.startswith("91") and len(digits[2:]) != 10:
                raise ValueError("An Indian WhatsApp number must have exactly 10 digits.")
        return value

    @model_validator(mode="after")
    def require_contact_method(self) -> "ContactDetails":
        if not any((self.instagram, self.telegram, self.whatsapp)):
            raise ValueError("Provide at least one contact method.")
        return self


class MessageSubmission(ContactDetails):
    message: MessageText


class PortfolioAccessSubmission(ContactDetails):
    pass


templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
visitor_registration_lock = threading.Lock()

storage_client = boto3.client(
    "s3",
    region_name=AWS_REGION,
    endpoint_url=AWS_ENDPOINT_URL_S3,
    aws_access_key_id=AWS_ACCESS_KEY_ID,
    aws_secret_access_key=AWS_SECRET_ACCESS_KEY,
    config=Config(
        request_checksum_calculation="when_required",
        s3={"addressing_style": "path"},
        retries={"mode": "standard", "total_max_attempts": 4},
    ),
)


def csrf_token(request: Request) -> str:
    token = request.session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf_token"] = token
    return token


def require_csrf(request: Request, submitted_token: str) -> None:
    expected = request.session.get("csrf_token", "")
    if not expected or not secrets.compare_digest(expected, submitted_token):
        raise HTTPException(status_code=403, detail="Invalid form token. Reload the page and try again.")


def require_admin(request: Request) -> RedirectResponse | None:
    if not request.session.get("admin_authenticated"):
        return RedirectResponse("/admin/login", status_code=303)
    return None


def storage_error(error: BotoCoreError | ClientError, operation: str) -> HTTPException:
    if isinstance(error, ClientError):
        response_error = error.response.get("Error", {})
        error_code = response_error.get("Code", "unknown")
        status_code = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", "unknown")
        request_id = error.response.get("ResponseMetadata", {}).get("RequestId", "unknown")
        logger.error(
            "Neon Object Storage %s failed: code=%s http_status=%s request_id=%s message=%s",
            operation,
            error_code,
            status_code,
            request_id,
            response_error.get("Message", "unknown"),
        )
    else:
        logger.error(
            "Neon Object Storage %s failed: %s: %s",
            operation,
            type(error).__name__,
            error,
        )
    return HTTPException(status_code=503, detail="The message service is temporarily unavailable.")


def next_visitor_number() -> int:
    visitor_numbers = []
    paginator = storage_client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=NEON_STORAGE_BUCKET, Prefix="messages/"):
        for item in page.get("Contents", []):
            response = storage_client.get_object(
                Bucket=NEON_STORAGE_BUCKET,
                Key=item["Key"],
            )
            with response["Body"] as body:
                message = json.loads(body.read().decode("utf-8"))
            if message.get("kind") == "portfolio_access":
                visitor_numbers.append(int(message["visitor_number"]))
    return max(visitor_numbers, default=0) + 1


app = FastAPI(title="Golu Portfolio Messaging")
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="golu_admin_session",
    max_age=60 * 60 * 12,
    same_site="lax",
    https_only=APP_ENV == "production",
)


@app.get("/", include_in_schema=False)
def home(request: Request):
    if not request.session.get("portfolio_access_granted"):
        return templates.TemplateResponse(
            request=request,
            name="portfolio_access.html",
            context={
                "error": "",
                "form_data": {"name": "", "instagram": "", "telegram": "", "whatsapp": ""},
                "selected_contacts": set(),
            },
        )
    return HTMLResponse((BASE_DIR / "index.html").read_text(encoding="utf-8"))


@app.get("/style.css", include_in_schema=False)
def stylesheet():
    return FileResponse(BASE_DIR / "style.css", media_type="text/css")


@app.get("/script.js", include_in_schema=False)
def javascript():
    return FileResponse(BASE_DIR / "script.js", media_type="text/javascript")


@app.post("/api/messages", status_code=201)
def create_message(submission: MessageSubmission) -> dict[str, str]:
    message_id = str(uuid4())
    message = {
        "id": message_id,
        **submission.model_dump(),
        "status": "new",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        storage_client.put_object(
            Bucket=NEON_STORAGE_BUCKET,
            Key=f"messages/{message_id}.json",
            Body=json.dumps(message, ensure_ascii=False).encode("utf-8"),
            ContentType="application/json",
        )
    except (BotoCoreError, ClientError) as error:
        raise storage_error(error, "put message") from error
    return {"message": "Thanks! Your message has been sent."}


@app.post("/portfolio-access")
def request_portfolio_access(
    request: Request,
    name: Annotated[str, Form()],
    instagram: Annotated[str, Form()] = "",
    telegram: Annotated[str, Form()] = "",
    whatsapp_number: Annotated[str, Form()] = "",
    contact_methods: Annotated[list[str] | None, Form()] = None,
):
    form_data = {
        "name": name,
        "instagram": instagram,
        "telegram": telegram,
        "whatsapp": whatsapp_number,
    }
    selected_contacts = set(contact_methods or []) & {"instagram", "telegram", "whatsapp"}
    selected_contacts.update(
        contact
        for contact in ("instagram", "telegram", "whatsapp")
        if form_data[contact]
    )
    try:
        digits = re.sub(r"\D", "", whatsapp_number)
        submission = PortfolioAccessSubmission(
            name=name,
            instagram=instagram,
            telegram=telegram,
            whatsapp=f"+91{digits}" if digits else "",
        )
    except ValidationError:
        return templates.TemplateResponse(
            request=request,
            name="portfolio_access.html",
            context={
                "error": "Please check your details and enter at least one valid contact method.",
                "form_data": form_data,
                "selected_contacts": selected_contacts,
            },
            status_code=422,
        )

    with visitor_registration_lock:
        try:
            visitor_number = next_visitor_number()
            message_id = str(uuid4())
            message = {
                "id": message_id,
                **submission.model_dump(),
                "kind": "portfolio_access",
                "visitor_number": visitor_number,
                "message": f"User#{visitor_number}",
                "status": "new",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            storage_client.put_object(
                Bucket=NEON_STORAGE_BUCKET,
                Key=f"messages/{message_id}.json",
                Body=json.dumps(message, ensure_ascii=False).encode("utf-8"),
                ContentType="application/json",
            )
        except (BotoCoreError, ClientError) as error:
            raise storage_error(error, "save portfolio access request") from error
    request.session["portfolio_access_granted"] = True
    return RedirectResponse("/", status_code=303)


@app.get("/admin/login", response_class=HTMLResponse, include_in_schema=False)
def admin_login_page(request: Request):
    if request.session.get("admin_authenticated"):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"csrf_token": csrf_token(request), "error": ""},
    )


@app.post("/admin/login", response_class=HTMLResponse, include_in_schema=False)
def admin_login(
    request: Request,
    password: Annotated[str, Form()],
    submitted_csrf: Annotated[str, Form(alias="csrf_token")],
):
    require_csrf(request, submitted_csrf)
    if not secrets.compare_digest(password.encode(), ADMIN_PASSWORD.encode()):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "csrf_token": csrf_token(request),
                "error": "Incorrect password. Please try again.",
            },
            status_code=401,
        )
    request.session.clear()
    request.session["admin_authenticated"] = True
    csrf_token(request)
    return RedirectResponse("/admin", status_code=303)


@app.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin_messages(request: Request, status: str | None = None):
    redirect = require_admin(request)
    if redirect:
        return redirect
    status = status or None
    if status is not None and status not in MESSAGE_STATUSES:
        raise HTTPException(status_code=400, detail="Unknown message status.")
    try:
        messages = []
        paginator = storage_client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=NEON_STORAGE_BUCKET, Prefix="messages/"):
            for item in page.get("Contents", []):
                response = storage_client.get_object(
                    Bucket=NEON_STORAGE_BUCKET,
                    Key=item["Key"],
                )
                with response["Body"] as body:
                    message = json.loads(body.read().decode("utf-8"))
                message["created_at"] = datetime.fromisoformat(message["created_at"])
                if message.get("status") not in MESSAGE_STATUSES:
                    message["status"] = "new"
                messages.append(message)
        messages.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        if status is not None:
            messages = [message for message in messages if message["status"] == status]
        messages = messages[:200]
    except (BotoCoreError, ClientError) as error:
        raise storage_error(error, "read messages") from error
    return templates.TemplateResponse(
        request=request,
        name="messages.html",
        context={
            "csrf_token": csrf_token(request),
            "messages": messages,
            "message_statuses": MESSAGE_STATUSES,
            "selected_status": status or "",
        },
    )


@app.post("/admin/messages/{message_id}/status", include_in_schema=False)
def update_message_status(
    message_id: UUID,
    request: Request,
    status: Annotated[str, Form()],
    submitted_csrf: Annotated[str, Form(alias="csrf_token")],
    filter_status: Annotated[str, Form()] = "",
):
    redirect = require_admin(request)
    if redirect:
        return redirect
    require_csrf(request, submitted_csrf)
    if status not in MESSAGE_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown message status.")
    if filter_status and filter_status not in MESSAGE_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown message filter.")

    key = f"messages/{message_id}.json"
    try:
        response = storage_client.get_object(Bucket=NEON_STORAGE_BUCKET, Key=key)
        with response["Body"] as body:
            message = json.loads(body.read().decode("utf-8"))
        message["status"] = status
        storage_client.put_object(
            Bucket=NEON_STORAGE_BUCKET,
            Key=key,
            Body=json.dumps(message, ensure_ascii=False).encode("utf-8"),
            ContentType="application/json",
        )
    except (BotoCoreError, ClientError) as error:
        raise storage_error(error, "update message status") from error

    location = f"/admin?status={filter_status}" if filter_status else "/admin"
    return RedirectResponse(location, status_code=303)


@app.post("/admin/messages/{message_id}/delete", include_in_schema=False)
def delete_message(
    message_id: UUID,
    request: Request,
    submitted_csrf: Annotated[str, Form(alias="csrf_token")],
):
    redirect = require_admin(request)
    if redirect:
        return redirect
    require_csrf(request, submitted_csrf)
    try:
        storage_client.delete_object(
            Bucket=NEON_STORAGE_BUCKET,
            Key=f"messages/{message_id}.json",
        )
    except (BotoCoreError, ClientError) as error:
        raise storage_error(error, "delete message") from error
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/logout", include_in_schema=False)
def admin_logout(
    request: Request,
    submitted_csrf: Annotated[str, Form(alias="csrf_token")],
):
    redirect = require_admin(request)
    if redirect:
        return redirect
    require_csrf(request, submitted_csrf)
    request.session.clear()
    return RedirectResponse("/admin/login", status_code=303)
