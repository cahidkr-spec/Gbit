import os
import re
import hmac
import uuid
import zipfile
import hashlib
import secrets
import requests

from PIL import Image
from dotenv import load_dotenv
from supabase import create_client
from html import escape
from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests
from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    session,
    redirect,
    url_for,
    g,
    abort,
    Response,
    send_from_directory,
    make_response
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from translations import TRANSLATIONS, LANGUAGES, DEFAULT_LANG

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY")

app.config["MAX_CONTENT_LENGTH"] = 85 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = (
    os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
)

supabase_url = os.getenv("SUPABASE_URL")
supabase_key = os.getenv("SUPABASE_KEY")

if not app.secret_key:
    raise RuntimeError("FLASK_SECRET_KEY is missing from .env!")

if not supabase_url or not supabase_key:
    raise RuntimeError("Supabase configuration is missing from .env!")

supabase = create_client(supabase_url, supabase_key)

LOGO_BUCKET = "gbit-logos"
PRODUCT_BUCKET = "gbit-products"

ALLOWED_IMAGES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp"
}

ALLOWED_CATEGORIES = {
    "Software",
    "Games",
    "Utilities",
    "Education",
    "Multimedia",
    "Security",
    "Other"
}

MAX_ZIP_SIZE = 50 * 1024 * 1024
MAX_IMAGE_SIZE = 5 * 1024 * 1024
MAX_SCREENSHOTS = 5
MAX_COMMENT_LENGTH = 1000
BASE_URL = "https://gbit-1.onrender.com"

# =====================================================
# AUTH / EMAIL CODE CONFIG
# =====================================================
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
CODE_TTL_MINUTES = 10
CODE_MAX_ATTEMPTS = 5
CODE_RESEND_SECONDS = 60


def get_public_image_url(path):
    return supabase.storage.from_(LOGO_BUCKET).get_public_url(path)


def validate_image(image_file, max_size=MAX_IMAGE_SIZE):
    if not image_file or not image_file.filename:
        return None, tr("s_img_missing")

    safe_name = secure_filename(image_file.filename)
    extension = os.path.splitext(safe_name)[1].lower()

    if extension not in ALLOWED_IMAGES:
        return None, tr("s_img_type")

    image_file.stream.seek(0, 2)
    size = image_file.stream.tell()
    image_file.stream.seek(0)

    if size == 0:
        return None, tr("s_img_empty")

    if size > max_size:
        return None, tr("s_img_big")

    try:
        with Image.open(image_file.stream) as image:
            if image.format not in ("PNG", "JPEG", "WEBP"):
                return None, tr("s_img_format")

            image.verify()

        image_file.stream.seek(0)

    except Exception:
        image_file.stream.seek(0)
        return None, tr("s_img_invalid")

    return {
        "extension": extension,
        "content_type": ALLOWED_IMAGES[extension],
        "size": size
    }, None


def product_exists(product_id):
    result = supabase.table("products").select(
        "id"
    ).eq("id", product_id).limit(1).execute()

    return bool(result.data)


def log_product_event(product_id, username, event_type):
    try:
        supabase.table("product_events").insert({
            "product_id": product_id,
            "username": username,
            "event_type": event_type
        }).execute()

    except Exception as error:
        print("Analytics event error:", repr(error))


def login_required_json():
    if "username" not in session:
        return jsonify({
            "success": False,
            "message": tr("msg_login_first")
        }), 401

    return None


# =====================================================
# USER / BAN / ADMIN HELPERS
# =====================================================

def get_user_record(username):
    result = supabase.table("users").select(
        "username, is_admin, is_banned, language, bio"
    ).eq("username", username).limit(1).execute()

    return result.data[0] if result.data else None


@app.before_request
def check_session_user():
    """
    Checks on every request that the logged-in user still exists
    and is not banned. A banned user is logged out immediately.
    is_admin always comes from the database, never from the session.
    """
    if request.endpoint == "static" or "username" not in session:
        return None

    try:
        user = get_user_record(session["username"])
    except Exception as error:
        print("Session user check error:", repr(error))
        return None

    if not user or user.get("is_banned"):
        banned = bool(user)
        session.clear()

        if request.path.startswith("/api/"):
            return jsonify({
                "success": False,
                "message": (
                    tr("msg_banned")
                    if banned else tr("msg_login_first")
                )
            }), 403

        return redirect(url_for("login"))

    g.user = user
    return None


def admin_required_json():
    user = getattr(g, "user", None)

    if not user or not user.get("is_admin"):
        return jsonify({
            "success": False,
            "message": "Forbidden."
        }), 403

    return None


# =====================================================
# LANGUAGE / i18n
# =====================================================

def get_lang():
    user = getattr(g, "user", None)

    if user and user.get("language") in LANGUAGES:
        return user["language"]

    cookie_lang = request.cookies.get("lang")
    if cookie_lang in LANGUAGES:
        return cookie_lang

    return request.accept_languages.best_match(list(LANGUAGES)) or DEFAULT_LANG


def tr(key):
    lang = get_lang()
    return (
        TRANSLATIONS.get(lang, {}).get(key)
        or TRANSLATIONS[DEFAULT_LANG].get(key, key)
    )


@app.context_processor
def inject_i18n():
    return {
        "t": tr,
        "current_lang": get_lang(),
        "languages": LANGUAGES,
        "me": getattr(g, "user", None)
    }


@app.route("/set-language/<lang>")
def set_language(lang):
    if lang not in LANGUAGES:
        abort(404)

    user = getattr(g, "user", None)

    if user:
        try:
            supabase.table("users").update({
                "language": lang
            }).eq("username", user["username"]).execute()
        except Exception as error:
            print("Set language error:", repr(error))

    # Open redirect qarşısı: yalnız öz saytına qaytar
    next_url = request.referrer
    if not next_url or urlparse(next_url).netloc != request.host:
        next_url = url_for("home")

    response = redirect(next_url)
    response.set_cookie(
        "lang", lang,
        max_age=60 * 60 * 24 * 365,
        samesite="Lax"
    )
    return response


# =====================================================
# AUTH HELPERS (email code + Google)
# =====================================================

def hash_code(username, code):
    return hmac.new(
        app.secret_key.encode(),
        f"{username}:{code}".encode(),
        hashlib.sha256
    ).hexdigest()


def parse_ts(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def mask_email(email):
    name, _, domain = email.partition("@")
    return name[:2] + "***@" + domain


def send_email(to_email, subject, text, html):
    """Brevo HTTP API. Render free planinda SMTP portlari bagli oldugu ucun SMTP islemir."""
    api_key = os.getenv("BREVO_API_KEY")
    sender = os.getenv("MAIL_SENDER")

    if not api_key or not sender:
        raise RuntimeError("BREVO_API_KEY or MAIL_SENDER is missing.")

    response = requests.post(
        "https://api.brevo.com/v3/smtp/email",
        headers={
            "api-key": api_key,
            "accept": "application/json",
            "content-type": "application/json"
        },
        json={
            "sender": {"name": "Gbit", "email": sender},
            "to": [{"email": to_email}],
            "subject": subject,
            "textContent": text,
            "htmlContent": html
        },
        timeout=10
    )
    response.raise_for_status()


def issue_login_code(username, email, strict=False):
    """
    Yeni kod yaradir, hash-ini saxlayir, emaile gonderir.
    Xeta olarsa tercume acari qaytarir, ugurlu olarsa None.
    Son 60 saniyede kod gonderilibse: strict=False -> kohne kodla davam,
    strict=True (resend) -> xeta.
    """
    now = datetime.now(timezone.utc)

    last = supabase.table("auth_codes").select(
        "created_at"
    ).eq("username", username).order("id", desc=True).limit(1).execute()

    if last.data:
        age = (now - parse_ts(last.data[0]["created_at"])).total_seconds()

        if age < CODE_RESEND_SECONDS:
            return "msg_code_wait" if strict else None

    code = f"{secrets.randbelow(10 ** 6):06d}"

    supabase.table("auth_codes").delete().eq("username", username).execute()
    supabase.table("auth_codes").insert({
        "username": username,
        "code_hash": hash_code(username, code),
        "expires_at": (now + timedelta(minutes=CODE_TTL_MINUTES)).isoformat()
    }).execute()

    intro = tr("mail_intro")
    note = tr("mail_note").replace("{minutes}", str(CODE_TTL_MINUTES))

    html = (
        '<div style="font-family:Arial,sans-serif;max-width:420px;margin:0 auto;padding:24px">'
        '<h2 style="margin:0 0 14px">Gbit</h2>'
        f'<p style="color:#333;margin:0 0 10px">{escape(intro)}</p>'
        f'<p style="font-size:34px;letter-spacing:8px;font-weight:700;margin:0 0 14px">{code}</p>'
        f'<p style="color:#777;font-size:13px;line-height:1.6;margin:0">{escape(note)}</p>'
        '</div>'
    )

    try:
        send_email(email, tr("mail_subject"), f"{intro} {code}\n\n{note}", html)
    except Exception as error:
        print("Send code error:", repr(error))
        supabase.table("auth_codes").delete().eq("username", username).execute()
        return "msg_code_send_fail"

    return None


def finish_login(username):
    session.clear()
    session["username"] = username

    # Qonaq kimi secilmis dil hesaba yazilsin
    cookie_lang = request.cookies.get("lang")

    if cookie_lang in LANGUAGES:
        try:
            supabase.table("users").update({
                "language": cookie_lang
            }).eq("username", username).execute()
        except Exception as error:
            print("Language sync error:", repr(error))


def make_unique_username(base):
    # "_" ve "%" ilike-da joker simvoldur, ona gore silinir
    base = re.sub(r"[^A-Za-z0-9.-]", "", base)[:20] or "user"
    candidate = base

    for _ in range(10):
        exists = supabase.table("users").select(
            "username"
        ).ilike("username", candidate).limit(1).execute()

        if not exists.data:
            return candidate

        candidate = f"{base}{secrets.randbelow(9000) + 1000}"

    return f"user{secrets.token_hex(4)}"


# GOOGLE SEARCH CONSOLE VERIFICATION
@app.route("/google9bf4f04cdfd17478.html")
def google_verification():
    return send_from_directory(
        app.root_path,
        "google9bf4f04cdfd17478.html"
    )


# HOME
@app.route("/")
def home():
    return render_template("index.html")


# TEST API
@app.route("/api/test", methods=["GET"])
def test_api():
    return jsonify({
        "message": "Python Flask is working!"
    })


# DASHBOARD
@app.route("/dashboard")
def dashboard():
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        username = session["username"]

        products_result = supabase.table("products").select(
            "*"
        ).eq(
            "uploaded_by", username
        ).order(
            "created_at", desc=True
        ).execute()

        products = products_result.data or []
        product_ids = [product["id"] for product in products]

        total_views = 0
        total_downloads = 0
        total_likes = 0
        total_dislikes = 0
        total_comments = 0

        recent_comments = []

        # Son 7 gun ucun statistika
        today = datetime.now(timezone.utc).date()
        analytics_days = []

        for i in range(6, -1, -1):
            day = today - timedelta(days=i)

            analytics_days.append({
                "date": day.isoformat(),
                "label": day.strftime("%d.%m"),
                "views": 0,
                "downloads": 0
            })

        daily_stats = {
            item["date"]: item
            for item in analytics_days
        }

        if product_ids:
            # EVENTS
            events_result = supabase.table(
                "product_events"
            ).select(
                "product_id, event_type, created_at"
            ).in_(
                "product_id", product_ids
            ).execute()

            events = events_result.data or []

            # REACTIONS
            reactions_result = supabase.table(
                "product_reactions"
            ).select(
                "product_id, reaction"
            ).in_(
                "product_id", product_ids
            ).execute()

            reactions = reactions_result.data or []

            # COMMENTS
            comments_result = supabase.table(
                "product_comments"
            ).select(
                "id, product_id, username, comment, created_at"
            ).in_(
                "product_id", product_ids
            ).order(
                "created_at", desc=True
            ).execute()

            comments = comments_result.data or []

            product_names = {
                product["id"]: product["name"]
                for product in products
            }

            # Event statistikalari
            for event in events:
                event_type = event["event_type"]
                product_id = event["product_id"]

                product = next(
                    item for item in products
                    if item["id"] == product_id
                )

                if event_type == "view":
                    total_views += 1
                    product["views"] = product.get("views", 0) + 1

                elif event_type == "download":
                    total_downloads += 1
                    product["downloads"] = product.get("downloads", 0) + 1

                # Son 7 gunun statistikasi
                created_at = event.get("created_at")

                if created_at and event_type in ("view", "download"):
                    event_date = datetime.fromisoformat(
                        created_at.replace("Z", "+00:00")
                    ).date().isoformat()

                    if event_date in daily_stats:
                        if event_type == "view":
                            daily_stats[event_date]["views"] += 1
                        else:
                            daily_stats[event_date]["downloads"] += 1

            # Reaction ve comment saylari
            for product in products:
                product["views"] = product.get("views", 0)
                product["downloads"] = product.get("downloads", 0)

                product_reactions = [
                    item for item in reactions
                    if item["product_id"] == product["id"]
                ]

                product_comments = [
                    item for item in comments
                    if item["product_id"] == product["id"]
                ]

                product["likes"] = sum(
                    1 for item in product_reactions
                    if item["reaction"] == "like"
                )

                product["dislikes"] = sum(
                    1 for item in product_reactions
                    if item["reaction"] == "dislike"
                )

                product["comments"] = len(product_comments)

                total_likes += product["likes"]
                total_dislikes += product["dislikes"]

            total_comments = len(comments)

            # Son 10 comment
            for comment in comments[:10]:
                recent_comments.append({
                    "id": comment["id"],
                    "username": comment["username"],
                    "product_id": comment["product_id"],
                    "product_name": product_names.get(
                        comment["product_id"], "Unknown"
                    ),
                    "content": comment["comment"],
                    "created_at": comment["created_at"]
                })

        return render_template(
            "dashboard.html",
            products=products,
            total_products=len(products),
            total_views=total_views,
            total_downloads=total_downloads,
            total_likes=total_likes,
            total_dislikes=total_dislikes,
            total_comments=total_comments,
            recent_comments=recent_comments,
            analytics_days=analytics_days
        )

    except Exception as error:
        print("Dashboard error:", repr(error))
        return "Could not load dashboard.", 500


# DOWNLOADS
@app.route("/downloads")
def downloads():
    try:
        result = supabase.table("products").select(
            "*"
        ).order("created_at", desc=True).execute()

        products = result.data or []

        for product in products:
            product["logo_url"] = get_public_image_url(
                product["logo_path"]
            )

        return render_template(
            "Dowlounds.html",
            products=products
        )

    except Exception as error:
        print("Downloads error:", repr(error))
        return "Could not load products. Check the server terminal.", 500


# PRODUCT DETAILS
@app.route("/product/<int:product_id>")
def product_details(product_id):
    try:
        result = supabase.table("products").select(
            "*"
        ).eq("id", product_id).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

        user_agent = request.headers.get("User-Agent", "").lower()
        is_bot = any(
            word in user_agent
            for word in ("bot", "crawl", "spider", "slurp")
        )

        if not is_bot:
            log_product_event(
                product_id,
                session.get("username", "guest"),
                "view"
            )

        product["logo_url"] = get_public_image_url(
            product["logo_path"]
        )

        product["screenshot_urls"] = [
            get_public_image_url(path)
            for path in (product.get("screenshots") or [])
        ]

        product["file_size_mb"] = round(
            (product.get("file_size") or 0) / (1024 * 1024),
            2
        )

        return render_template(
            "Product.html",
            product=product
        )

    except Exception as error:
        print("Product page error:", repr(error))
        return "Could not load product. Check the server terminal.", 500


# EDIT PRODUCT
@app.route("/product/<int:product_id>/edit", methods=["GET", "POST"])
def edit_product(product_id):
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "*"
        ).eq(
            "id", product_id
        ).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

        if product["uploaded_by"] != session["username"]:
            return "You are not allowed to edit this product.", 403

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            description = request.form.get("description", "").strip()
            category = request.form.get("category", "").strip()

            if not name or not description or not category:
                return render_template(
                    "EditProduct.html",
                    product=product,
                    error=tr("s_edit_fill")
                )

            if len(name) > 100:
                return render_template(
                    "EditProduct.html",
                    product=product,
                    error=tr("s_name_long")
                )

            if len(description) > 5000:
                return render_template(
                    "EditProduct.html",
                    product=product,
                    error=tr("s_desc_long")
                )

            if category not in ALLOWED_CATEGORIES:
                return render_template(
                    "EditProduct.html",
                    product=product,
                    error=tr("s_edit_cat")
                )

            supabase.table("products").update({
                "name": name,
                "description": description,
                "category": category
            }).eq(
                "id", product_id
            ).eq(
                "uploaded_by", session["username"]
            ).execute()

            return redirect(url_for("dashboard"))

        return render_template(
            "EditProduct.html",
            product=product
        )

    except Exception as error:
        print("Edit product error:", repr(error))
        return "Could not edit product.", 500


# CHANGE PRODUCT LOGO
@app.route("/product/<int:product_id>/change-logo", methods=["GET", "POST"])
def change_product_logo(product_id):
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "*"
        ).eq(
            "id", product_id
        ).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

        if product["uploaded_by"] != session["username"]:
            return "You are not allowed to change this logo.", 403

        if request.method == "POST":
            logo_file = request.files.get("logo")

            logo_info, logo_error = validate_image(logo_file)

            if logo_error:
                return render_template(
                    "ChangeLogo.html",
                    product=product,
                    error=logo_error
                )

            new_logo_path = (
                f"{uuid.uuid4().hex}{logo_info['extension']}"
            )

            try:
                # Upload new logo
                supabase.storage.from_(LOGO_BUCKET).upload(
                    path=new_logo_path,
                    file=logo_file.stream.read(),
                    file_options={
                        "content-type": logo_info["content_type"],
                        "upsert": "false"
                    }
                )

                old_logo_path = product.get("logo_path")

                # Update database
                supabase.table("products").update({
                    "logo_path": new_logo_path
                }).eq(
                    "id", product_id
                ).eq(
                    "uploaded_by", session["username"]
                ).execute()

                # Remove old logo
                if old_logo_path:
                    try:
                        supabase.storage.from_(LOGO_BUCKET).remove(
                            [old_logo_path]
                        )
                    except Exception as cleanup_error:
                        print(
                            "Old logo cleanup error:",
                            repr(cleanup_error)
                        )

                return redirect(url_for("dashboard"))

            except Exception:
                # Remove new logo if update fails
                try:
                    supabase.storage.from_(LOGO_BUCKET).remove(
                        [new_logo_path]
                    )
                except Exception as cleanup_error:
                    print(
                        "New logo cleanup error:",
                        repr(cleanup_error)
                    )

                raise

        return render_template(
            "ChangeLogo.html",
            product=product
        )

    except Exception as error:
        print("Change logo error:", repr(error))
        return "Could not change product logo.", 500


# CHANGE PRODUCT ZIP
@app.route("/product/<int:product_id>/change-zip", methods=["GET", "POST"])
def change_product_zip(product_id):
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "*"
        ).eq(
            "id", product_id
        ).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

        if product["uploaded_by"] != session["username"]:
            return "You are not allowed to change this ZIP file.", 403

        if request.method == "POST":
            zip_file = request.files.get("product_file")

            if not zip_file or not zip_file.filename:
                return render_template(
                    "ChangeZip.html",
                    product=product,
                    error=tr("s_zip_select")
                )

            safe_zip_name = secure_filename(zip_file.filename)

            if not safe_zip_name.lower().endswith(".zip"):
                return render_template(
                    "ChangeZip.html",
                    product=product,
                    error=tr("s_zip_only")
                )

            zip_file.stream.seek(0, 2)
            zip_size = zip_file.stream.tell()
            zip_file.stream.seek(0)

            if zip_size == 0:
                return render_template(
                    "ChangeZip.html",
                    product=product,
                    error=tr("s_zip_empty")
                )

            if zip_size > MAX_ZIP_SIZE:
                return render_template(
                    "ChangeZip.html",
                    product=product,
                    error=tr("s_zip_big")
                )

            try:
                if not zipfile.is_zipfile(zip_file.stream):
                    return render_template(
                        "ChangeZip.html",
                        product=product,
                        error=tr("s_zip_invalid")
                    )
            except Exception:
                return render_template(
                    "ChangeZip.html",
                    product=product,
                    error=tr("s_zip_read")
                )

            zip_file.stream.seek(0)

            new_zip_path = f"{uuid.uuid4().hex}.zip"
            old_zip_path = product.get("file_path")

            try:
                # Upload new ZIP
                supabase.storage.from_(PRODUCT_BUCKET).upload(
                    path=new_zip_path,
                    file=zip_file.stream.read(),
                    file_options={
                        "content-type": "application/zip",
                        "upsert": "false"
                    }
                )

                # Update database
                supabase.table("products").update({
                    "file_path": new_zip_path,
                    "file_size": zip_size
                }).eq(
                    "id", product_id
                ).eq(
                    "uploaded_by", session["username"]
                ).execute()

                # Remove old ZIP after successful update
                if old_zip_path:
                    try:
                        supabase.storage.from_(PRODUCT_BUCKET).remove(
                            [old_zip_path]
                        )
                    except Exception as cleanup_error:
                        print(
                            "Old ZIP cleanup error:",
                            repr(cleanup_error)
                        )

                return redirect(url_for("dashboard"))

            except Exception:
                # Remove new ZIP if database update fails
                try:
                    supabase.storage.from_(PRODUCT_BUCKET).remove(
                        [new_zip_path]
                    )
                except Exception as cleanup_error:
                    print(
                        "New ZIP cleanup error:",
                        repr(cleanup_error)
                    )

                raise

        return render_template(
            "ChangeZip.html",
            product=product
        )

    except Exception as error:
        print("Change ZIP error:", repr(error))
        return "Could not change product ZIP file.", 500


# DELETE PRODUCT
@app.route("/product/<int:product_id>/delete", methods=["POST"])
def delete_product(product_id):
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "*"
        ).eq(
            "id", product_id
        ).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

        if product["uploaded_by"] != session["username"]:
            return "You are not allowed to delete this product.", 403

        # Delete related database records first
        supabase.table("product_comments").delete().eq(
            "product_id", product_id
        ).execute()

        supabase.table("product_reactions").delete().eq(
            "product_id", product_id
        ).execute()

        supabase.table("product_events").delete().eq(
            "product_id", product_id
        ).execute()

        # Delete product from database
        delete_result = supabase.table("products").delete().eq(
            "id", product_id
        ).eq(
            "uploaded_by", session["username"]
        ).execute()

        if not delete_result.data:
            return "Could not delete product from database.", 500

        # Remove ZIP file
        zip_path = product.get("file_path")

        if zip_path:
            try:
                supabase.storage.from_(PRODUCT_BUCKET).remove(
                    [zip_path]
                )
            except Exception as cleanup_error:
                print("ZIP cleanup error:", repr(cleanup_error))

        # Remove logo and screenshots
        image_paths = []

        logo_path = product.get("logo_path")

        if logo_path:
            image_paths.append(logo_path)

        image_paths.extend(product.get("screenshots") or [])

        image_paths = list(dict.fromkeys(image_paths))

        if image_paths:
            try:
                supabase.storage.from_(LOGO_BUCKET).remove(
                    image_paths
                )
            except Exception as cleanup_error:
                print("Image cleanup error:", repr(cleanup_error))

        return redirect(url_for("dashboard"))

    except Exception as error:
        print("Delete product error:", repr(error))
        return "Could not delete product.", 500


# LOGIN PAGE
@app.route("/login")
def login():
    if "username" in session:
        return redirect(url_for("downloads"))

    return render_template("Login.html", google_client_id=GOOGLE_CLIENT_ID)


# UPLOAD PRODUCT
@app.route("/upload", methods=["GET", "POST"])
def upload():
    if "username" not in session:
        return redirect(url_for("login"))

    def show_message(message, success=False):
        return render_template(
            "Upload.html",
            upload_message=message,
            upload_success=success
        )

    if request.method == "GET":
        return render_template("Upload.html")

    product_name = request.form.get(
        "product_name", ""
    ).strip()

    description = request.form.get(
        "product_description", ""
    ).strip()

    category = request.form.get(
        "category", ""
    ).strip()

    zip_file = request.files.get("product_file")
    logo_file = request.files.get("product_image")

    screenshot_files = [
        file for file in request.files.getlist("product_screenshots")
        if file and file.filename
    ]

    if not product_name or not description or not category:
        return show_message(tr("s_fill"))

    if len(product_name) > 100:
        return show_message(tr("s_name_long"))

    if len(description) > 5000:
        return show_message(tr("s_desc_long"))

    if category not in ALLOWED_CATEGORIES:
        return show_message(tr("s_cat"))

    if len(screenshot_files) > MAX_SCREENSHOTS:
        return show_message(tr("s_shots_max"))

    # Validate ZIP
    if not zip_file or not zip_file.filename:
        return show_message(tr("s_zip_select"))

    safe_zip_name = secure_filename(zip_file.filename)

    if not safe_zip_name.lower().endswith(".zip"):
        return show_message(tr("s_zip_only"))

    zip_file.stream.seek(0, 2)
    zip_size = zip_file.stream.tell()
    zip_file.stream.seek(0)

    if zip_size == 0:
        return show_message(tr("s_zip_empty"))

    if zip_size > MAX_ZIP_SIZE:
        return show_message(tr("s_zip_big"))

    try:
        if not zipfile.is_zipfile(zip_file.stream):
            return show_message(tr("s_zip_invalid"))
    except Exception:
        return show_message(tr("s_zip_read"))

    zip_file.stream.seek(0)

    # Validate logo
    logo_info, logo_error = validate_image(logo_file)

    if logo_error:
        return show_message(tr("s_logo") + logo_error)

    # Validate screenshots
    validated_screenshots = []

    for screenshot in screenshot_files:
        image_info, image_error = validate_image(screenshot)

        if image_error:
            return show_message(tr("s_shot") + image_error)

        validated_screenshots.append({
            "file": screenshot,
            "info": image_info
        })

    zip_path = f"{uuid.uuid4().hex}.zip"
    logo_path = f"{uuid.uuid4().hex}{logo_info['extension']}"

    screenshot_paths = []
    uploaded_files = []

    try:
        # Upload ZIP to private bucket
        supabase.storage.from_(PRODUCT_BUCKET).upload(
            path=zip_path,
            file=zip_file.stream.read(),
            file_options={
                "content-type": "application/zip",
                "upsert": "false"
            }
        )

        uploaded_files.append((PRODUCT_BUCKET, zip_path))

        # Upload logo
        supabase.storage.from_(LOGO_BUCKET).upload(
            path=logo_path,
            file=logo_file.stream.read(),
            file_options={
                "content-type": logo_info["content_type"],
                "upsert": "false"
            }
        )

        uploaded_files.append((LOGO_BUCKET, logo_path))

        # Upload screenshots
        for item in validated_screenshots:
            screenshot = item["file"]
            info = item["info"]

            screenshot_path = (
                f"screenshots/{uuid.uuid4().hex}"
                f"{info['extension']}"
            )

            supabase.storage.from_(LOGO_BUCKET).upload(
                path=screenshot_path,
                file=screenshot.stream.read(),
                file_options={
                    "content-type": info["content_type"],
                    "upsert": "false"
                }
            )

            screenshot_paths.append(screenshot_path)
            uploaded_files.append((LOGO_BUCKET, screenshot_path))

        # Save product
        supabase.table("products").insert({
            "name": product_name,
            "description": description,
            "category": category,
            "file_path": zip_path,
            "logo_path": logo_path,
            "screenshots": screenshot_paths,
            "file_size": zip_size,
            "uploaded_by": session["username"]
        }).execute()

        return show_message(
            tr("s_up_ok"),
            success=True
        )

    except Exception as error:
        print("Product upload error:", repr(error))

        for bucket_name, file_path in reversed(uploaded_files):
            try:
                supabase.storage.from_(bucket_name).remove(
                    [file_path]
                )
            except Exception as cleanup_error:
                print(
                    "Storage cleanup error:",
                    repr(cleanup_error)
                )

        return show_message(tr("s_up_fail"))


# DOWNLOAD PRODUCT
@app.route("/download/<int:product_id>")
def download_product(product_id):
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "id, file_path"
        ).eq("id", product_id).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        signed_result = supabase.storage.from_(
            PRODUCT_BUCKET
        ).create_signed_url(
            result.data[0]["file_path"],
            60
        )

        signed_url = (
            signed_result.get("signedURL")
            or signed_result.get("signedUrl")
            or signed_result.get("signed_url")
        )

        if not signed_url:
            print("Signed URL response:", repr(signed_result))
            return "Could not create download link.", 500

        log_product_event(
            product_id,
            session["username"],
            "download"
        )

        return redirect(signed_url)

    except Exception as error:
        print("Download error:", repr(error))
        return "Download failed. Check the server terminal.", 500


# GET LIKES, DISLIKES AND COMMENTS
@app.route(
    "/api/products/<int:product_id>/interactions",
    methods=["GET"]
)
def get_product_interactions(product_id):
    auth_error = login_required_json()

    if auth_error:
        return auth_error

    try:
        if not product_exists(product_id):
            return jsonify({
                "success": False,
                "message": tr("msg_not_found")
            }), 404

        reactions_result = supabase.table(
            "product_reactions"
        ).select(
            "reaction, username"
        ).eq(
            "product_id", product_id
        ).execute()

        reactions = reactions_result.data or []

        likes = sum(
            1 for item in reactions
            if item["reaction"] == "like"
        )

        dislikes = sum(
            1 for item in reactions
            if item["reaction"] == "dislike"
        )

        my_reaction = next(
            (
                item["reaction"]
                for item in reactions
                if item["username"] == session["username"]
            ),
            None
        )

        comments_result = supabase.table(
            "product_comments"
        ).select(
            "id, username, comment, created_at"
        ).eq(
            "product_id", product_id
        ).order(
            "created_at", desc=True
        ).limit(100).execute()

        return jsonify({
            "success": True,
            "likes": likes,
            "dislikes": dislikes,
            "my_reaction": my_reaction,
            "comments": comments_result.data or []
        })

    except Exception as error:
        print("Get interactions error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not load product interactions."
        }), 500


# ADD, CHANGE OR REMOVE A REACTION
@app.route(
    "/api/products/<int:product_id>/reaction",
    methods=["POST"]
)
def react_to_product(product_id):
    auth_error = login_required_json()

    if auth_error:
        return auth_error

    data = request.get_json(silent=True) or {}
    reaction = data.get("reaction")
    username = session["username"]

    if reaction not in ("like", "dislike"):
        return jsonify({
            "success": False,
            "message": "Invalid reaction."
        }), 400

    try:
        if not product_exists(product_id):
            return jsonify({
                "success": False,
                "message": tr("msg_not_found")
            }), 404

        existing_result = supabase.table(
            "product_reactions"
        ).select(
            "id, reaction"
        ).eq(
            "product_id", product_id
        ).eq(
            "username", username
        ).limit(1).execute()

        existing = existing_result.data or []
        event_to_log = None

        if existing:
            current = existing[0]

            if current["reaction"] == reaction:
                supabase.table("product_reactions").delete().eq(
                    "id", current["id"]
                ).execute()

                new_reaction = None
                event_to_log = "remove_reaction"

            else:
                supabase.table("product_reactions").update({
                    "reaction": reaction
                }).eq(
                    "id", current["id"]
                ).execute()

                new_reaction = reaction
                event_to_log = reaction

        else:
            supabase.table("product_reactions").insert({
                "product_id": product_id,
                "username": username,
                "reaction": reaction
            }).execute()

            new_reaction = reaction
            event_to_log = reaction

        # Yenilenmis Like ve Dislike saylarini hesabla
        result = supabase.table(
            "product_reactions"
        ).select(
            "reaction"
        ).eq(
            "product_id", product_id
        ).execute()

        reactions = result.data or []

        likes = sum(
            1 for item in reactions
            if item["reaction"] == "like"
        )

        dislikes = sum(
            1 for item in reactions
            if item["reaction"] == "dislike"
        )

        if event_to_log:
            log_product_event(
                product_id,
                username,
                event_to_log
            )

        return jsonify({
            "success": True,
            "likes": likes,
            "dislikes": dislikes,
            "my_reaction": new_reaction
        })

    except Exception as error:
        print("Reaction error:", repr(error))

        return jsonify({
            "success": False,
            "message": tr("msg_reaction_err")
        }), 500


# ADD COMMENT
@app.route(
    "/api/products/<int:product_id>/comments",
    methods=["POST"]
)
def add_product_comment(product_id):
    auth_error = login_required_json()

    if auth_error:
        return auth_error

    data = request.get_json(silent=True) or {}
    comment = data.get("comment", "")

    if not isinstance(comment, str):
        return jsonify({
            "success": False,
            "message": "Invalid comment."
        }), 400

    comment = comment.strip()

    if not comment:
        return jsonify({
            "success": False,
            "message": tr("msg_comment_empty")
        }), 400

    if len(comment) > MAX_COMMENT_LENGTH:
        return jsonify({
            "success": False,
            "message": tr("msg_comment_long")
        }), 400

    try:
        if not product_exists(product_id):
            return jsonify({
                "success": False,
                "message": tr("msg_not_found")
            }), 404

        result = supabase.table("product_comments").insert({
            "product_id": product_id,
            "username": session["username"],
            "comment": comment
        }).execute()

        saved_comment = result.data[0] if result.data else None

        return jsonify({
            "success": True,
            "comment": saved_comment
        }), 201

    except Exception as error:
        print("Add comment error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_comment_err")
        }), 500


# =====================================================
# ADMIN
# =====================================================

# ADMIN PAGE
@app.route("/admin")
def admin_page():
    user = getattr(g, "user", None)

    # If not an admin, do not even reveal that the page exists
    if not user or not user.get("is_admin"):
        abort(404)

    return render_template("admin.html")


# ADMIN: LIST COMMENTS
@app.route("/api/admin/comments", methods=["GET"])
def admin_list_comments():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        comments_result = supabase.table(
            "product_comments"
        ).select(
            "id, product_id, username, comment, created_at"
        ).order(
            "created_at", desc=True
        ).limit(200).execute()

        comments = comments_result.data or []

        product_ids = list({item["product_id"] for item in comments})
        product_names = {}

        if product_ids:
            products_result = supabase.table("products").select(
                "id, name"
            ).in_("id", product_ids).execute()

            product_names = {
                item["id"]: item["name"]
                for item in (products_result.data or [])
            }

        banned_result = supabase.table("users").select(
            "username"
        ).eq("is_banned", True).execute()

        banned_users = [
            item["username"] for item in (banned_result.data or [])
        ]

        for item in comments:
            item["product_name"] = product_names.get(
                item["product_id"], "Unknown"
            )
            item["user_banned"] = item["username"] in banned_users

        return jsonify({
            "success": True,
            "comments": comments,
            "banned_users": banned_users
        })

    except Exception as error:
        print("Admin list comments error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not load comments."
        }), 500


# ADMIN: DELETE COMMENT
@app.route("/api/admin/comments/<int:comment_id>", methods=["DELETE"])
def admin_delete_comment(comment_id):
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        supabase.table("product_comments").delete().eq(
            "id", comment_id
        ).execute()

        return jsonify({"success": True})

    except Exception as error:
        print("Admin delete comment error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not delete comment."
        }), 500


# ADMIN: BAN / UNBAN USER
@app.route("/api/admin/ban", methods=["POST"])
def admin_ban_user():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    data = request.get_json(silent=True) or {}
    username = data.get("username", "")
    banned = data.get("banned")

    if not isinstance(username, str) or not username.strip():
        return jsonify({
            "success": False,
            "message": "Username is required."
        }), 400

    if not isinstance(banned, bool):
        return jsonify({
            "success": False,
            "message": "Invalid request."
        }), 400

    username = username.strip()

    if username == g.user["username"]:
        return jsonify({
            "success": False,
            "message": "You cannot ban yourself."
        }), 400

    try:
        target = get_user_record(username)

        if not target:
            return jsonify({
                "success": False,
                "message": "User not found."
            }), 404

        if target.get("is_admin"):
            return jsonify({
                "success": False,
                "message": "You cannot ban another admin."
            }), 400

        supabase.table("users").update({
            "is_banned": banned
        }).eq("username", target["username"]).execute()

        return jsonify({
            "success": True,
            "username": target["username"],
            "banned": banned
        })

    except Exception as error:
        print("Admin ban error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not update the user."
        }), 500


# ACCOUNT SETTINGS
@app.route("/account", methods=["GET", "POST"])
def account():
    if "username" not in session:
        return redirect(url_for("login"))

    username = session["username"]
    error_key = None
    success_key = None

    if request.method == "POST":
        action = request.form.get("action")

        try:
            if action == "profile":
                bio = request.form.get("bio", "").strip()
                language = request.form.get("language", "")

                if len(bio) > 300:
                    error_key = "acc_err_bio"
                elif language not in LANGUAGES:
                    error_key = "acc_err_lang"
                else:
                    supabase.table("users").update({
                        "bio": bio or None,
                        "language": language
                    }).eq("username", username).execute()

                    success_key = "acc_saved"

            elif action == "password":
                current_pw = request.form.get("current_password", "")
                new_pw = request.form.get("new_password", "")

                row = supabase.table("users").select(
                    "password_hash"
                ).eq("username", username).limit(1).execute()

                if not row.data or not check_password_hash(
                    row.data[0]["password_hash"], current_pw
                ):
                    error_key = "acc_err_pw_wrong"
                elif len(new_pw) < 8:
                    error_key = "acc_err_pw_short"
                else:
                    supabase.table("users").update({
                        "password_hash": generate_password_hash(new_pw)
                    }).eq("username", username).execute()

                    success_key = "acc_pw_changed"

        except Exception as error:
            print("Account update error:", repr(error))
            error_key = "acc_err_generic"

        # Yeni dil derhal tetbiq olunsun
        fresh_user = get_user_record(username)
        if fresh_user:
            g.user = fresh_user

    response = make_response(render_template(
        "Account.html",
        error_key=error_key,
        success_key=success_key
    ))

    if g.user.get("language") in LANGUAGES:
        response.set_cookie(
            "lang", g.user["language"],
            max_age=60 * 60 * 24 * 365,
            samesite="Lax"
        )

    return response


# =====================================================
# ADMIN: ROLE CHANGE + PERMANENT USER DELETE
# =====================================================

def purge_product(product):
    """Mehsulu butun elaqeli data ve fayllarla birlikde silir."""
    product_id = product["id"]

    for table in ("product_comments", "product_reactions", "product_events"):
        supabase.table(table).delete().eq("product_id", product_id).execute()

    supabase.table("products").delete().eq("id", product_id).execute()

    if product.get("file_path"):
        try:
            supabase.storage.from_(PRODUCT_BUCKET).remove([product["file_path"]])
        except Exception as cleanup_error:
            print("Purge ZIP cleanup error:", repr(cleanup_error))

    image_paths = list(dict.fromkeys(
        ([product["logo_path"]] if product.get("logo_path") else [])
        + (product.get("screenshots") or [])
    ))

    if image_paths:
        try:
            supabase.storage.from_(LOGO_BUCKET).remove(image_paths)
        except Exception as cleanup_error:
            print("Purge image cleanup error:", repr(cleanup_error))


# ADMIN: GIVE / REMOVE ADMIN
@app.route("/api/admin/role", methods=["POST"])
def admin_set_role():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    data = request.get_json(silent=True) or {}
    username = data.get("username", "")
    make_admin = data.get("is_admin")

    if not isinstance(username, str) or not username.strip():
        return jsonify({
            "success": False,
            "message": "Username is required."
        }), 400

    if not isinstance(make_admin, bool):
        return jsonify({
            "success": False,
            "message": "Invalid request."
        }), 400

    username = username.strip()

    if username == g.user["username"]:
        return jsonify({
            "success": False,
            "message": "You cannot change your own role."
        }), 400

    try:
        target = get_user_record(username)

        if not target:
            return jsonify({
                "success": False,
                "message": "User not found."
            }), 404

        if make_admin and target.get("is_banned"):
            return jsonify({
                "success": False,
                "message": "Unban this user before making them an admin."
            }), 400

        supabase.table("users").update({
            "is_admin": make_admin
        }).eq("username", target["username"]).execute()

        return jsonify({
            "success": True,
            "username": target["username"],
            "is_admin": make_admin
        })

    except Exception as error:
        print("Admin role error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not update the role."
        }), 500


# ADMIN: DELETE USER PERMANENTLY
@app.route("/api/admin/users/delete", methods=["POST"])
def admin_delete_user():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    data = request.get_json(silent=True) or {}
    username = data.get("username", "")

    if not isinstance(username, str) or not username.strip():
        return jsonify({
            "success": False,
            "message": "Username is required."
        }), 400

    username = username.strip()

    if username == g.user["username"]:
        return jsonify({
            "success": False,
            "message": "You cannot delete yourself."
        }), 400

    try:
        result = supabase.table("users").select(
            "username, is_admin"
        ).eq("username", username).limit(1).execute()

        if not result.data:
            return jsonify({
                "success": False,
                "message": "User not found."
            }), 404

        target = result.data[0]

        if target.get("is_admin"):
            return jsonify({
                "success": False,
                "message": "Remove admin rights before deleting this user."
            }), 400

        # 1. Istifadecinin mehsullari (fayllar daxil)
        products_result = supabase.table("products").select(
            "*"
        ).eq("uploaded_by", target["username"]).execute()

        for product in (products_result.data or []):
            purge_product(product)

        # 2. Istifadecinin sherh, reaksiya ve statistika qeydleri
        for table in ("product_comments", "product_reactions", "product_events"):
            supabase.table(table).delete().eq(
                "username", target["username"]
            ).execute()

        # 3. Hesabin ozu
        supabase.table("users").delete().eq(
            "username", target["username"]
        ).execute()

        return jsonify({"success": True})

    except Exception as error:
        print("Admin delete user error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not delete the user."
        }), 500


# =====================================================
# ADMIN: STATS / USERS / PRODUCTS
# =====================================================

def count_rows(table, column="id", **filters):
    query = supabase.table(table).select(column, count="exact")

    for key, value in filters.items():
        query = query.eq(key, value)

    return query.limit(1).execute().count or 0


# ADMIN: STATS
@app.route("/api/admin/stats", methods=["GET"])
def admin_stats():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        return jsonify({
            "success": True,
            "users": count_rows("users", "username"),
            "banned": count_rows("users", "username", is_banned=True),
            "products": count_rows("products"),
            "comments": count_rows("product_comments"),
            "views": count_rows("product_events", "product_id", event_type="view"),
            "downloads": count_rows("product_events", "product_id", event_type="download")
        })

    except Exception as error:
        print("Admin stats error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not load statistics."
        }), 500


# ADMIN: LIST USERS
@app.route("/api/admin/users", methods=["GET"])
def admin_list_users():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        result = supabase.table("users").select(
            "username, email, is_admin, is_banned"
        ).order("username").limit(500).execute()

        return jsonify({
            "success": True,
            "users": result.data or []
        })

    except Exception as error:
        print("Admin list users error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not load users."
        }), 500


# ADMIN: LIST PRODUCTS
@app.route("/api/admin/products", methods=["GET"])
def admin_list_products():
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        result = supabase.table("products").select(
            "id, name, category, uploaded_by, file_size, created_at"
        ).order("created_at", desc=True).limit(500).execute()

        return jsonify({
            "success": True,
            "products": result.data or []
        })

    except Exception as error:
        print("Admin list products error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not load products."
        }), 500


# ADMIN: DELETE ANY PRODUCT
@app.route("/api/admin/products/<int:product_id>", methods=["DELETE"])
def admin_delete_product(product_id):
    admin_error = admin_required_json()

    if admin_error:
        return admin_error

    try:
        result = supabase.table("products").select(
            "*"
        ).eq("id", product_id).limit(1).execute()

        if not result.data:
            return jsonify({
                "success": False,
                "message": "Product not found."
            }), 404

        product = result.data[0]

        for table in ("product_comments", "product_reactions", "product_events"):
            supabase.table(table).delete().eq(
                "product_id", product_id
            ).execute()

        supabase.table("products").delete().eq("id", product_id).execute()

        if product.get("file_path"):
            try:
                supabase.storage.from_(PRODUCT_BUCKET).remove(
                    [product["file_path"]]
                )
            except Exception as cleanup_error:
                print("Admin ZIP cleanup error:", repr(cleanup_error))

        image_paths = list(dict.fromkeys(
            ([product["logo_path"]] if product.get("logo_path") else [])
            + (product.get("screenshots") or [])
        ))

        if image_paths:
            try:
                supabase.storage.from_(LOGO_BUCKET).remove(image_paths)
            except Exception as cleanup_error:
                print("Admin image cleanup error:", repr(cleanup_error))

        return jsonify({"success": True})

    except Exception as error:
        print("Admin delete product error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Could not delete product."
        }), 500


# SUPPORT
@app.route("/support")
def support():
    return render_template("Support.html")


# REGISTER
@app.route("/api/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}

    username = data.get("username", "").strip()
    email = data.get("email", "").strip().lower()
    password = data.get("password", "")

    if not username or not email or not password:
        return jsonify({
            "success": False,
            "message": tr("msg_fill_all")
        }), 400

    try:
        existing_username = supabase.table("users").select(
            "username"
        ).ilike("username", username).limit(1).execute()

        if existing_username.data:
            return jsonify({
                "success": False,
                "message": tr("msg_username_taken")
            }), 409

        existing_email = supabase.table("users").select(
            "email"
        ).ilike("email", email).limit(1).execute()

        if existing_email.data:
            return jsonify({
                "success": False,
                "message": tr("msg_email_taken")
            }), 409

        password_hash = generate_password_hash(password)

        supabase.table("users").insert({
            "username": username,
            "email": email,
            "password_hash": password_hash
        }).execute()

        return jsonify({
            "success": True,
            "message": tr("msg_reg_ok")
        }), 201

    except Exception as error:
        print("Registration error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_reg_fail")
        }), 500


# =====================================================
# LOGIN API (email code flow)
# =====================================================
@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}

    username = data.get("username", "").strip()
    password = data.get("password", "")

    if not username or not password:
        return jsonify({
            "success": False,
            "message": tr("msg_login_fields")
        }), 400

    try:
        result = supabase.table("users").select(
            "username, email, password_hash, is_banned"
        ).ilike("username", username).limit(1).execute()

        if not result.data:
            return jsonify({
                "success": False,
                "message": tr("msg_wrong_login")
            }), 401

        user = result.data[0]

        if not check_password_hash(user["password_hash"], password):
            return jsonify({
                "success": False,
                "message": tr("msg_wrong_login")
            }), 401

        # Checked after the password so ban status is not leaked
        if user.get("is_banned"):
            return jsonify({
                "success": False,
                "message": tr("msg_banned")
            }), 403

        if not user.get("email"):
            return jsonify({
                "success": False,
                "message": tr("msg_code_send_fail")
            }), 500

        error_key = issue_login_code(user["username"], user["email"])

        if error_key:
            return jsonify({
                "success": False,
                "message": tr(error_key)
            }), 503

        session.clear()
        session["pending_user"] = user["username"]

        return jsonify({
            "success": True,
            "need_code": True,
            "email": mask_email(user["email"]),
            "message": tr("msg_code_sent")
        }), 200

    except Exception as error:
        print("Login error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_login_fail")
        }), 500


# =====================================================
# VERIFY CODE
# =====================================================
@app.route("/api/verify-code", methods=["POST"])
def api_verify_code():
    username = session.get("pending_user")

    if not username:
        return jsonify({
            "success": False,
            "restart": True,
            "message": tr("msg_code_expired")
        }), 401

    data = request.get_json(silent=True) or {}
    code = str(data.get("code", "")).strip()

    if not (code.isdigit() and len(code) == 6):
        return jsonify({
            "success": False,
            "message": tr("msg_code_invalid")
        }), 400

    try:
        result = supabase.table("auth_codes").select(
            "id, code_hash, attempts, expires_at"
        ).eq("username", username).order("id", desc=True).limit(1).execute()

        row = result.data[0] if result.data else None

        if not row or datetime.now(timezone.utc) > parse_ts(row["expires_at"]):
            supabase.table("auth_codes").delete().eq("username", username).execute()
            session.pop("pending_user", None)

            return jsonify({
                "success": False,
                "restart": True,
                "message": tr("msg_code_expired")
            }), 400

        if not hmac.compare_digest(row["code_hash"], hash_code(username, code)):
            attempts = row["attempts"] + 1

            if attempts >= CODE_MAX_ATTEMPTS:
                supabase.table("auth_codes").delete().eq("username", username).execute()
                session.pop("pending_user", None)

                return jsonify({
                    "success": False,
                    "restart": True,
                    "message": tr("msg_code_locked")
                }), 429

            supabase.table("auth_codes").update({
                "attempts": attempts
            }).eq("id", row["id"]).execute()

            return jsonify({
                "success": False,
                "message": tr("msg_code_wrong")
            }), 400

        # Dogru kod: bir defelik istifade
        supabase.table("auth_codes").delete().eq("username", username).execute()

        user = get_user_record(username)

        if not user or user.get("is_banned"):
            session.clear()

            return jsonify({
                "success": False,
                "restart": True,
                "message": tr("msg_banned")
            }), 403

        # Email sahibliyi subut olundu
        supabase.table("users").update({
            "email_verified": True
        }).eq("username", username).execute()

        finish_login(username)

        return jsonify({
            "success": True,
            "message": tr("msg_login_ok")
        }), 200

    except Exception as error:
        print("Verify code error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_login_fail")
        }), 500


# =====================================================
# RESEND CODE
# =====================================================
@app.route("/api/resend-code", methods=["POST"])
def api_resend_code():
    username = session.get("pending_user")

    if not username:
        return jsonify({
            "success": False,
            "restart": True,
            "message": tr("msg_code_expired")
        }), 401

    try:
        user = get_user_record(username)
        email_result = supabase.table("users").select(
            "email"
        ).eq("username", username).limit(1).execute()

        if not user or user.get("is_banned") or not email_result.data:
            session.pop("pending_user", None)

            return jsonify({
                "success": False,
                "restart": True,
                "message": tr("msg_code_expired")
            }), 403

        error_key = issue_login_code(
            username, email_result.data[0]["email"], strict=True
        )

        if error_key:
            return jsonify({
                "success": False,
                "message": tr(error_key)
            }), 429 if error_key == "msg_code_wait" else 503

        return jsonify({
            "success": True,
            "message": tr("msg_code_sent")
        }), 200

    except Exception as error:
        print("Resend code error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_code_send_fail")
        }), 500


# =====================================================
# GOOGLE LOGIN (kod lazim deyil, Google emaili tesdiqleyir)
# =====================================================
@app.route("/api/google-login", methods=["POST"])
def api_google_login():
    if not GOOGLE_CLIENT_ID:
        return jsonify({
            "success": False,
            "message": tr("msg_google_unavailable")
        }), 503

    data = request.get_json(silent=True) or {}
    credential = data.get("credential", "")

    if not isinstance(credential, str) or not credential:
        return jsonify({
            "success": False,
            "message": tr("msg_google_failed")
        }), 400

    try:
        info = google_id_token.verify_oauth2_token(
            credential,
            google_requests.Request(),
            GOOGLE_CLIENT_ID
        )
    except Exception as error:
        print("Google token error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_google_failed")
        }), 401

    email = (info.get("email") or "").strip().lower()

    if not email or not info.get("email_verified"):
        return jsonify({
            "success": False,
            "message": tr("msg_google_failed")
        }), 401

    try:
        existing = supabase.table("users").select(
            "username, is_banned, email_verified"
        ).eq("email", email).limit(1).execute()

        if existing.data:
            user = existing.data[0]

            if user.get("is_banned"):
                return jsonify({
                    "success": False,
                    "message": tr("msg_banned")
                }), 403

            # Email evvelce tesdiqlenmeyibse, kohne sifre etibarsiz sayilir
            # (basqasinin emaili ile onceden acilmis hesab ele kecirilmesin)
            if not user.get("email_verified"):
                supabase.table("users").update({
                    "email_verified": True,
                    "password_hash": generate_password_hash(secrets.token_urlsafe(32))
                }).eq("username", user["username"]).execute()

            finish_login(user["username"])

        else:
            base = info.get("name") or email.split("@")[0]
            username = make_unique_username(base)

            supabase.table("users").insert({
                "username": username,
                "email": email,
                "password_hash": generate_password_hash(secrets.token_urlsafe(32)),
                "email_verified": True
            }).execute()

            finish_login(username)

        return jsonify({
            "success": True,
            "message": tr("msg_login_ok")
        }), 200

    except Exception as error:
        print("Google login error:", repr(error))
        return jsonify({
            "success": False,
            "message": tr("msg_login_fail")
        }), 500


# CHECK LOGIN STATUS
@app.route("/api/me", methods=["GET"])
def current_user():
    user = getattr(g, "user", None)

    if not user:
        return jsonify({
            "logged_in": False
        }), 401

    return jsonify({
        "logged_in": True,
        "username": user["username"],
        "is_admin": bool(user.get("is_admin"))
    }), 200


# LOGOUT
@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()

    return jsonify({
        "success": True,
        "message": "Logged out successfully!"
    })


@app.route("/google6484f5edb787bc0f.html")
def google_verify():
    return Response(
        "google-site-verification: google6484f5edb787bc0f.html",
        mimetype="text/html"
    )


@app.route("/robots.txt")
def robots():
    txt = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /dashboard\n"
        "Disallow: /upload\n"
        "Disallow: /login\n"
        "Disallow: /admin\n"
        "Disallow: /download/\n"
        "Disallow: /api/\n\n"
        f"Sitemap: {BASE_URL}/sitemap.xml\n"
    )
    return Response(txt, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    urls = [
        f"{BASE_URL}/",
        f"{BASE_URL}/downloads",
        f"{BASE_URL}/support"
    ]

    try:
        result = supabase.table("products").select("id").execute()
        urls += [
            f"{BASE_URL}/product/{item['id']}"
            for item in (result.data or [])
        ]
    except Exception as error:
        print("Sitemap error:", repr(error))

    body = "".join(f"<url><loc>{url}</loc></url>" for url in urls)

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{body}</urlset>"
    )

    return Response(xml, mimetype="application/xml")


# FILE TOO LARGE
@app.errorhandler(413)
def file_too_large(error):
    return (
        "The uploaded files are too large. Please reduce their size.",
        413
    )


if __name__ == "__main__":
    app.run(debug=True)