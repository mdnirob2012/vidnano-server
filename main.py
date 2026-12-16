"""
VIDNANO server (FastAPI + yt-dlp)

Render-এ এই ফাইলে কিছু বদলাতে হবে না। সব সেটিং Environment Variables থেকে আসে:

  SECRET_KEY         (বাধ্যতামূলক) তোমার গোপন পাসওয়ার্ড
  ALLOWED_ORIGIN     ঐচ্ছিক, নেটলিফাই সাইটের লিংক, যেমন https://xxx.netlify.app  (না দিলে সবাইকে অনুমতি)
  COOKIES_TXT        ঐচ্ছিক, ইউটিউব "bot" এরর এলে cookies.txt ফাইলের পুরো লেখা এখানে বসাবে
  MAX_MB             ঐচ্ছিক, সর্বোচ্চ ফাইল সাইজ (ডিফল্ট 500)
  MAX_HEIGHT         ঐচ্ছিক, সর্বোচ্চ ভিডিও কোয়ালিটি (ডিফল্ট 1080)
  MAX_JOBS           ঐচ্ছিক, একসাথে কয়টা ডাউনলোড চলবে (ডিফল্ট 2)
  AUTO_UPDATE_HOURS  ঐচ্ছিক, কত ঘণ্টা পরপর yt-dlp নিজে আপডেট হবে (ডিফল্ট 24, 0 দিলে বন্ধ)
"""

import logging
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from importlib import metadata

import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("vidnano")


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


SECRET_KEY = os.environ.get("SECRET_KEY", "")
ALLOWED_ORIGIN = os.environ.get("ALLOWED_ORIGIN", "*").strip() or "*"
COOKIES_TXT = os.environ.get("COOKIES_TXT", "")
MAX_MB = max(1, env_int("MAX_MB", 500))
MAX_HEIGHT = max(144, env_int("MAX_HEIGHT", 1080))
MAX_JOBS = max(1, env_int("MAX_JOBS", 2))
AUTO_UPDATE_HOURS = env_float("AUTO_UPDATE_HOURS", 24)
TMP_PREFIX = "vidnano_"

# ============================================================================
# কুকিজ বসানোর জায়গা: নিচের তিন কোটের (""") ভেতরের লেখা বদলে নতুন cookies.txt বসাবে।
# সতর্কতা: এখানে কুকিজ থাকলে গিটহাব রিপোজিটরি অবশ্যই Private রাখবে।
# রেন্ডারের Environment-এ COOKIES_TXT থাকলে ওটাই আগে ব্যবহার হবে।
# ============================================================================
EMBEDDED_COOKIES = """
# Netscape HTTP Cookie File
.youtube.com TRUE / TRUE 1812955799 __Secure-YNID CtoBCAUSjAEBrdpOCcqmdw-6ypVsZ0dY7aTW_szKMc6GrO7rwWMofEOTvOJYTw4Zk8cMwR6eViHl25XpdpTQAlf7N2P90xLzTynk3svwpKMGtAVO-nz5vojolXsQtKzI2qs7roIKQqHRj4MyxlgA0q-MFn_tJz7QCcpBZ13rG0xog-gGmUQcnI4DhaiUXbFK8GIm6SgFMkUBzx8w6ua9qAG5Cvwv_ejYs07pWEiWJDoF2AGAL0Hrhfu8Su22sUcpP_v_KKxxODHSTN9mUCwMEOvNBtZiOxeBg_9ptQs
.youtube.com TRUE / TRUE 1797405600 GPS 1
.youtube.com TRUE / TRUE 1812955960 VISITOR_INFO1_LIVE kc0QOaARTUU
.youtube.com TRUE / TRUE 1812955960 VISITOR_PRIVACY_METADATA CgJVUxIEGgAgbQ%3D%3D
.youtube.com TRUE / TRUE 1831963961 PREF tz=Asia.Dhaka
.youtube.com TRUE / TRUE 1828939956 __Secure-1PSIDTS sidts-CjQBHe78gcu6GJO-MKbgnamhK8az39x334mNjGBrbgwVpBNtdeT1H1WBWNPBmLXcnQJt01dUEAA
.youtube.com TRUE / TRUE 1828939956 __Secure-3PSIDTS sidts-CjQBHe78gcu6GJO-MKbgnamhK8az39x334mNjGBrbgwVpBNtdeT1H1WBWNPBmLXcnQJt01dUEAA
.youtube.com TRUE / FALSE 1831963956 HSID AWt6QPDe78uKaEZQb
.youtube.com TRUE / TRUE 1831963956 SSID AmJU4_vUV2uZddiVE
.youtube.com TRUE / FALSE 1831963956 APISID xJxo00BWlCxfdZOX/AKretmh0b05mxvZSv
.youtube.com TRUE / TRUE 1831963956 SAPISID gjk-iFtr_auBSDet/AvzGkMvbhBDkyVgYs
.youtube.com TRUE / TRUE 1831963956 __Secure-1PAPISID gjk-iFtr_auBSDet/AvzGkMvbhBDkyVgYs
.youtube.com TRUE / TRUE 1831963956 __Secure-3PAPISID gjk-iFtr_auBSDet/AvzGkMvbhBDkyVgYs
.youtube.com TRUE / FALSE 1831963956 SID g.a000Fwm5Mj-t8CTQ2SwXX7W2czXp-J1-Xa5I9nMorZhz8Oe0iI1BwDsacwxgzarRDeP-odeZ2QACgYKAeUSARYSFQHGX2MiUr1rTSQQuyaCr_41sJLighoVAUF8yKoHwzvlPIQbxLtBWHeH18zK0076
.youtube.com TRUE / TRUE 1831963956 __Secure-1PSID g.a000Fwm5Mj-t8CTQ2SwXX7W2czXp-J1-Xa5I9nMorZhz8Oe0iI1BM05E7yXcEoEJknyAaH7RIAACgYKAb8SARYSFQHGX2MiV8-TijNk7r3mDkTK48xFDRoVAUF8yKqYS-Bs2Ytrarlzp8JrGxjI0076
.youtube.com TRUE / TRUE 1831963956 __Secure-3PSID g.a000Fwm5Mj-t8CTQ2SwXX7W2czXp-J1-Xa5I9nMorZhz8Oe0iI1BnIJet3f2twneT9-qLqpcgQACgYKATgSARYSFQHGX2MiakSXi0qHiV09XzDqUPWYsxoVAUF8yKpYNLcCllvhU-Kubomhpx9O0076
.youtube.com TRUE / FALSE 1828939965 SIDCC APD_SKEeZJEyqw0DdEVvr_I14pEo1D0FeGzOij-hAYP_OkGVHgnBAaZH2qiib-Lwp20KNniEmw
.youtube.com TRUE / TRUE 1828939965 __Secure-1PSIDCC APD_SKF70AGF7d1oz-OIMrrF6MC2juXQew1-I8yXbgJQnWgkBcR0DccVIg_XwaEjM-44V67-Uw
.youtube.com TRUE / TRUE 1828939965 __Secure-3PSIDCC APD_SKGFkV2-zhvfS888hQaC8fjV19wU-mRqLQx4zzVRkQKzgkRY8Y-b_o5gmEDFLdObk57EMw
.youtube.com TRUE / TRUE 1831963960 LOGIN_INFO AOBL9VMwRQIgF5L63VXB0Kbi-Gv381DwqZFOBMIwZrzrffTWso8MAKkCIQDvmgCUTjZl0t3DSvR6k5ZTREJ3m-9DmrzbL_IOnpaNig:QUM4OGxNWkZpRUE2RjQ3aEc1Nm85bUplR3BuNlQ2Q1BkWG1wUVBqUzZBdzcyeHdhN1Q3b1ZiLUkzaml6eEYwV3dWWnljZEtKUzBPZ21vSXpsMVJwUUJnWGFtdm14NWo0Z2tIZ01hUnlfUVdBR1lYWDhQZ1p4MHZSdnpDWkpaamZ5Nko3QlowZDRqVDJfT19BNTFZUDZpRUJlaVM5eEdFbDNR
.youtube.com TRUE / TRUE 0 YSC cb1RUox31Fk
"""
# ============================================================================

# venv-এর bin ফোল্ডার PATH-এ রাখা, যাতে পরে নামানো deno/ffmpeg জাতীয় টুল খুঁজে পাওয়া যায়
_bin_dir = os.path.dirname(sys.executable)
if _bin_dir not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = _bin_dir + os.pathsep + os.environ.get("PATH", "")



def setup_bundled_ffmpeg() -> None:
    """সিস্টেমে ffmpeg না থাকলে imageio-ffmpeg-এর সাথে আসা বাইনারি ব্যবহার করা হয়।"""
    if shutil.which("ffmpeg"):
        return
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        try:
            os.chmod(exe, 0o755)
        except OSError:
            pass
        # নাম "ffbin_vn", কারণ "vidnano_" দিয়ে শুরু হলে পুরোনো ফাইল মোছার কাজে মুছে যেত
        d = os.path.join(tempfile.gettempdir(), "ffbin_vn")
        os.makedirs(d, exist_ok=True)
        link = os.path.join(d, "ffmpeg")
        if not os.path.exists(link):
            os.symlink(exe, link)
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
        log.info("বান্ডল করা ffmpeg চালু: %s", exe)
    except Exception as e:  # noqa: BLE001
        log.warning("ffmpeg চালু করা যায়নি: %s", e)


setup_bundled_ffmpeg()

_active = 0
_active_lock = threading.Lock()


# ---------------------------------------------------------------- helpers
def ytdlp_version() -> str:
    try:
        return metadata.version("yt-dlp")
    except Exception:
        return getattr(getattr(yt_dlp, "version", None), "__version__", "unknown")


def check_key(key: str) -> None:
    if not SECRET_KEY:
        raise HTTPException(status_code=500, detail="সার্ভারে SECRET_KEY সেট করা নেই")
    if not secrets.compare_digest(key.encode("utf-8"), SECRET_KEY.encode("utf-8")):
        raise HTTPException(status_code=401, detail="অনুমতি নেই")


def clean_url(url: str) -> str:
    url = (url or "").strip()
    if not re.match(r"^https?://\S+$", url, re.I):
        raise HTTPException(status_code=400, detail="সঠিক ভিডিও লিংক দাও")
    return url


def clean_title(title) -> str:
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", str(title or ""))
    title = title.strip().strip(".")[:120].strip()
    return title or "video"


def friendly_error(e: Exception) -> str:
    msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).strip()
    low = msg.lower()
    if "confirm you" in low and "bot" in low:
        return "ইউটিউব এই সার্ভারকে বট ভেবে আটকেছে। COOKIES_TXT দিলে বা অন্য সাইটের লিংকে চেষ্টা করলে হতে পারে।"
    if "private video" in low or "sign in" in low:
        return "ভিডিওটা প্রাইভেট বা লগইন লাগে।"
    if "requested format is not available" in low:
        return "এই ভিডিওর জন্য ফরম্যাট পাওয়া যায়নি। সার্ভার নতুন করে চালু হওয়ার পর আবার চেষ্টা করো, না হলে অন্য ভিডিওতে দেখো।"
    if "unsupported url" in low:
        return "এই লিংক সাপোর্ট করে না।"
    return msg[:300] or "অজানা সমস্যা"


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


SECRET_COOKIE_FILE = "/etc/secrets/cookies.txt"  # রেন্ডারের Secret Files-এ cookies.txt নামে রাখলে এখান থেকে পড়বে


def load_cookies_text() -> str:
    """COOKIES_TXT (env) বা Secret File থেকে কুকিজ নিয়ে ঠিক ফরম্যাটে সাজায়।
    ফোন থেকে পেস্ট করলে ট্যাব স্পেস হয়ে যায়, তাই ৭ ঘরের লাইনে আবার ট্যাব বসানো হয়।"""
    raw = COOKIES_TXT
    if not raw.strip():
        raw = EMBEDDED_COOKIES
    if not raw.strip():
        try:
            with open(SECRET_COOKIE_FILE, encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            return ""
    if not raw.strip():
        return ""
    if "\n" not in raw.strip():
        raw = raw.replace("\\n", "\n")
    lines = []
    for line in raw.replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            lines.append(line)
            continue
        parts = line.split()
        lines.append("\t".join(parts) if len(parts) == 7 else line)
    if not lines or not lines[0].startswith("# Netscape"):
        lines.insert(0, "# Netscape HTTP Cookie File")
    return "\n".join(lines) + "\n"


def build_opts(audio: bool, workdir: str, for_download: bool) -> dict:
    ffmpeg = has_ffmpeg()
    h = MAX_HEIGHT
    if audio:
        fmt = "bestaudio[ext=m4a]/bestaudio/best"
    elif ffmpeg:
        fmt = (
            f"bv*[height<={h}][vcodec^=avc1]+ba[ext=m4a]/bv*[height<={h}]+ba/"
            f"b[height<={h}]/bv*+ba/b"
        )
    else:
        # ffmpeg ছাড়া: ভিডিও আর অডিও একসাথে থাকা ফরম্যাট
        fmt = f"b[ext=mp4][height<={h}]/b[height<={h}]/b[ext=mp4]/b"

    opts = {
        "format": fmt,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "outtmpl": os.path.join(workdir, "%(id)s.%(ext)s"),
    }
    if for_download:
        opts["max_filesize"] = MAX_MB * 1048576
    if ffmpeg and not audio:
        opts["merge_output_format"] = "mp4"
    if ffmpeg and audio and for_download:
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ]
    cookies = load_cookies_text()
    if cookies:
        cookie_path = os.path.join(workdir, "cookies.txt")
        with open(cookie_path, "w", encoding="utf-8") as f:
            f.write(cookies)
        opts["cookiefile"] = cookie_path
    return opts


def first_entry(info: dict) -> dict:
    entries = info.get("entries")
    if entries:
        for item in entries:
            if item:
                return item
    return info


def estimate_size(info: dict) -> int:
    size = info.get("filesize") or info.get("filesize_approx")
    if size:
        return int(size)
    total = 0
    for f in info.get("requested_formats") or []:
        total += f.get("filesize") or f.get("filesize_approx") or 0
    return int(total)


def pick_file(workdir: str):
    best, best_size = None, -1
    for name in os.listdir(workdir):
        if name == "cookies.txt" or name.endswith((".part", ".ytdl", ".temp", ".tmp")):
            continue
        path = os.path.join(workdir, name)
        if os.path.isfile(path):
            size = os.path.getsize(path)
            if size > best_size:
                best, best_size = path, size
    return best


def cleanup_stale(max_age_seconds: int = 3600) -> None:
    base = tempfile.gettempdir()
    now = time.time()
    try:
        for name in os.listdir(base):
            if name.startswith(TMP_PREFIX):
                path = os.path.join(base, name)
                try:
                    if now - os.path.getmtime(path) > max_age_seconds:
                        shutil.rmtree(path, ignore_errors=True)
                except OSError:
                    pass
    except OSError:
        pass


def pip_install(*packages: str) -> bool:
    try:
        r = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-U", "--quiet", *packages],
            capture_output=True, text=True, timeout=300,
        )
        return r.returncode == 0
    except Exception as e:  # noqa: BLE001
        log.warning("pip install failed: %s", e)
        return False


def ensure_js_runtime() -> None:
    """ইউটিউবের জন্য deno লাগে। না থাকলে চেষ্টা করে নামানো হয়, ব্যর্থ হলেও সার্ভার চলবে।"""
    if shutil.which("deno"):
        return
    log.info("deno পাওয়া যায়নি, নামানোর চেষ্টা চলছে")
    if pip_install("deno"):
        log.info("deno ইনস্টল হয়েছে: %s", shutil.which("deno"))
    else:
        log.warning("deno নামানো যায়নি, কিছু ইউটিউব ভিডিও কাজ নাও করতে পারে")


def update_ytdlp_and_restart_if_new() -> None:
    before = ytdlp_version()
    pip_install("yt-dlp[default]")
    after = ytdlp_version()
    if after != before:
        log.info("yt-dlp %s -> %s, রিস্টার্ট হচ্ছে", before, after)
        os._exit(0)  # রেন্ডার নিজে থেকে আবার চালু করে দেবে


def background_worker() -> None:
    ensure_js_runtime()
    last_update = time.time()
    while True:
        time.sleep(1800)
        cleanup_stale()
        if AUTO_UPDATE_HOURS > 0 and time.time() - last_update >= AUTO_UPDATE_HOURS * 3600:
            with _active_lock:
                idle = _active == 0
            if idle:  # চলমান ডাউনলোড থাকলে পরের বার চেষ্টা হবে
                last_update = time.time()
                try:
                    update_ytdlp_and_restart_if_new()
                except Exception as e:  # noqa: BLE001
                    log.warning("auto update failed: %s", e)


def acquire_slot() -> bool:
    global _active
    with _active_lock:
        if _active >= MAX_JOBS:
            return False
        _active += 1
        return True


def release_slot() -> None:
    global _active
    with _active_lock:
        _active = max(0, _active - 1)


# ---------------------------------------------------------------- app
@asynccontextmanager
async def lifespan(app: FastAPI):
    cleanup_stale()
    threading.Thread(target=background_worker, daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if ALLOWED_ORIGIN == "*" else [ALLOWED_ORIGIN],
    allow_methods=["*"],
    allow_headers=["*"],
)


# GET আর HEAD দুটোই, কারণ ইউপটাইম রোবট অনেক সময় HEAD পাঠায়
@app.api_route("/", methods=["GET", "HEAD"])
def home():
    return {
        "status": "ok",
        "yt_dlp": ytdlp_version(),
        "ffmpeg": has_ffmpeg(),
        "deno": shutil.which("deno") is not None,
        "secret_key_set": bool(SECRET_KEY),
    }


@app.get("/info")
def info(url: str, key: str, audio: bool = False):
    check_key(key)
    url = clean_url(url)
    workdir = tempfile.mkdtemp(prefix=TMP_PREFIX)
    try:
        with yt_dlp.YoutubeDL(build_opts(audio, workdir, False)) as ydl:
            data = first_entry(ydl.extract_info(url, download=False))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=friendly_error(e))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    title = clean_title(data.get("title"))
    size = estimate_size(data)
    if has_ffmpeg():
        ext = "mp3" if audio else "mp4"
    else:
        ext = data.get("ext") or ("m4a" if audio else "mp4")
    return {
        "title": title,
        "filename": f"{title}.{ext}",
        "size": size,
        "size_mb": round(size / 1048576, 1) if size else None,
        "thumbnail": data.get("thumbnail"),
        "duration": data.get("duration"),
        "uploader": data.get("uploader"),
    }


@app.get("/download")
def download(url: str, key: str, audio: bool = False):
    check_key(key)
    url = clean_url(url)
    if not acquire_slot():
        raise HTTPException(status_code=429, detail="সার্ভার এখন ব্যস্ত, একটু পরে আবার চেষ্টা করো")

    workdir = tempfile.mkdtemp(prefix=TMP_PREFIX)
    try:
        try:
            with yt_dlp.YoutubeDL(build_opts(audio, workdir, True)) as ydl:
                data = first_entry(ydl.extract_info(url, download=True))
        except Exception as e:  # noqa: BLE001
            shutil.rmtree(workdir, ignore_errors=True)
            raise HTTPException(status_code=400, detail=friendly_error(e))
    finally:
        release_slot()

    path = pick_file(workdir)
    if not path:
        shutil.rmtree(workdir, ignore_errors=True)
        raise HTTPException(
            status_code=413,
            detail=f"ফাইল পাওয়া যায়নি, ভিডিওটা {MAX_MB} MB-এর চেয়ে বড় হতে পারে",
        )

    ext = os.path.splitext(path)[1].lstrip(".") or ("m4a" if audio else "mp4")
    title = clean_title(data.get("title"))
    media = mimetypes.guess_type(path)[0] or "application/octet-stream"

    # ফাইল পাঠানো শেষ হলে অস্থায়ী ফোল্ডার মুছে যায়
    return FileResponse(
        path,
        media_type=media,
        filename=f"{title}.{ext}",
        background=BackgroundTask(shutil.rmtree, workdir, True),
      )
