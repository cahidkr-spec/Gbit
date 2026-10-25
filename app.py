
import os
import uuid
import zipfile

from PIL import Image
from dotenv import load_dotenv
from supabase import create_client
from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    session,
    redirect,
    url_for
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename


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


def get_public_image_url(path):
    return supabase.storage.from_(LOGO_BUCKET).get_public_url(path)


def validate_image(image_file, max_size=MAX_IMAGE_SIZE):
    if not image_file or not image_file.filename:
        return None, "Image file is missing."

    safe_name = secure_filename(image_file.filename)
    extension = os.path.splitext(safe_name)[1].lower()

    if extension not in ALLOWED_IMAGES:
        return None, "Images must be PNG, JPG or WEBP."

    image_file.stream.seek(0, 2)
    size = image_file.stream.tell()
    image_file.stream.seek(0)

    if size == 0:
        return None, "An image file is empty."

    if size > max_size:
        return None, "Each image cannot exceed 5 MB."

    try:
        with Image.open(image_file.stream) as image:
            if image.format not in ("PNG", "JPEG", "WEBP"):
                return None, "Unsupported image format."

            image.verify()

        image_file.stream.seek(0)

    except Exception:
        image_file.stream.seek(0)
        return None, "The selected file is not a valid image."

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


def login_required_json():
    if "username" not in session:
        return jsonify({
            "success": False,
            "message": "Please log in first."
        }), 401

    return None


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


# DOWNLOADS
@app.route("/downloads")
def downloads():
    if "username" not in session:
        return redirect(url_for("login"))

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
    if "username" not in session:
        return redirect(url_for("login"))

    try:
        result = supabase.table("products").select(
            "*"
        ).eq("id", product_id).limit(1).execute()

        if not result.data:
            return "Product not found.", 404

        product = result.data[0]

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


# LOGIN PAGE
@app.route("/login")
def login():
    if "username" in session:
        return redirect(url_for("downloads"))

    return render_template("Login.html")


# UPLOAD PRODUCT
@app.route("/upload", methods=["GET", "POST"])
def upload():
    if "username" not in session:
        return redirect(url_for("login"))

    def show_message(message, success=False):
        return render_template(
            "upload.html",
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
        return show_message("Please fill in all required fields.")

    if len(product_name) > 100:
        return show_message(
            "Product name cannot exceed 100 characters."
        )

    if len(description) > 5000:
        return show_message(
            "Description cannot exceed 5000 characters."
        )

    if category not in ALLOWED_CATEGORIES:
        return show_message("Please select a valid category.")

    if len(screenshot_files) > MAX_SCREENSHOTS:
        return show_message("You can upload up to 5 screenshots.")

    # Validate ZIP
    if not zip_file or not zip_file.filename:
        return show_message("Please select a ZIP file.")

    safe_zip_name = secure_filename(zip_file.filename)

    if not safe_zip_name.lower().endswith(".zip"):
        return show_message("Only ZIP files are allowed.")

    zip_file.stream.seek(0, 2)
    zip_size = zip_file.stream.tell()
    zip_file.stream.seek(0)

    if zip_size == 0:
        return show_message("The ZIP file is empty.")

    if zip_size > MAX_ZIP_SIZE:
        return show_message("The ZIP file cannot exceed 50 MB.")

    try:
        if not zipfile.is_zipfile(zip_file.stream):
            return show_message(
                "The selected file is not a valid ZIP archive."
            )
    except Exception:
        return show_message("Could not read the ZIP file.")

    zip_file.stream.seek(0)

    # Validate logo
    logo_info, logo_error = validate_image(logo_file)

    if logo_error:
        return show_message("Logo: " + logo_error)

    # Validate screenshots
    validated_screenshots = []

    for screenshot in screenshot_files:
        image_info, image_error = validate_image(screenshot)

        if image_error:
            return show_message("Screenshot: " + image_error)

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
            "Product uploaded successfully!",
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

        return show_message(
            "Upload failed. Please check the server terminal."
        )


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
                "message": "Product not found."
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
                "message": "Product not found."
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

        if existing:
            current = existing[0]

            if current["reaction"] == reaction:
                supabase.table("product_reactions").delete().eq(
                    "id", current["id"]
                ).execute()

                new_reaction = None

            else:
                supabase.table("product_reactions").update({
                    "reaction": reaction
                }).eq(
                    "id", current["id"]
                ).execute()

                new_reaction = reaction

        else:
            supabase.table("product_reactions").insert({
                "product_id": product_id,
                "username": username,
                "reaction": reaction
            }).execute()

            new_reaction = reaction

        # Yenilənmiş Like və Dislike saylarını hesabla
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
            "message": "Could not save your reaction."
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
            "message": "Comment cannot be empty."
        }), 400

    if len(comment) > MAX_COMMENT_LENGTH:
        return jsonify({
            "success": False,
            "message": "Comment cannot exceed 1000 characters."
        }), 400

    try:
        if not product_exists(product_id):
            return jsonify({
                "success": False,
                "message": "Product not found."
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
            "message": "Could not save your comment."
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
            "message": "All fields are required!"
        }), 400

    try:
        existing_username = supabase.table("users").select(
            "username"
        ).ilike("username", username).limit(1).execute()

        if existing_username.data:
            return jsonify({
                "success": False,
                "message": "This username is already taken!"
            }), 409

        existing_email = supabase.table("users").select(
            "email"
        ).ilike("email", email).limit(1).execute()

        if existing_email.data:
            return jsonify({
                "success": False,
                "message": "This email is already registered!"
            }), 409

        password_hash = generate_password_hash(password)

        supabase.table("users").insert({
            "username": username,
            "email": email,
            "password_hash": password_hash
        }).execute()

        return jsonify({
            "success": True,
            "message": "Registration successful!"
        }), 201

    except Exception as error:
        print("Registration error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Registration failed. Please try again."
        }), 500


# LOGIN API
@app.route("/api/login", methods=["POST"])
def api_login():
    data = request.get_json(silent=True) or {}

    username = data.get("username", "").strip()
    password = data.get("password", "")

    if not username or not password:
        return jsonify({
            "success": False,
            "message": "Username and password are required!"
        }), 400

    try:
        result = supabase.table("users").select(
            "username, password_hash"
        ).ilike("username", username).limit(1).execute()

        if not result.data:
            return jsonify({
                "success": False,
                "message": "Wrong username or password!"
            }), 401

        user = result.data[0]

        if not check_password_hash(
            user["password_hash"], password
        ):
            return jsonify({
                "success": False,
                "message": "Wrong username or password!"
            }), 401

        session.clear()
        session["username"] = user["username"]

        return jsonify({
            "success": True,
            "message": "Login successful!",
            "username": user["username"]
        }), 200

    except Exception as error:
        print("Login error:", repr(error))
        return jsonify({
            "success": False,
            "message": "Login failed. Please try again."
        }), 500


# CHECK LOGIN STATUS
@app.route("/api/me", methods=["GET"])
def current_user():
    username = session.get("username")

    if not username:
        return jsonify({
            "logged_in": False
        }), 401

    return jsonify({
        "logged_in": True,
        "username": username
    }), 200


# LOGOUT
@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()

    return jsonify({
        "success": True,
        "message": "Logged out successfully!"
    })


# FILE TOO LARGE
@app.errorhandler(413)
def file_too_large(error):
    return (
        "The uploaded files are too large. Please reduce their size.",
        413
    )


if __name__ == "__main__":
    app.run(debug=True)
