"""
Mises à jour automatiques de Stream Deck PC.

Au démarrage puis toutes les 15 min, on regarde la dernière version publiée sur GitHub (page Releases du repo).
Si elle est plus récente, on télécharge le nouvel exe à côté de l'actuel, on attend un moment calme
(aucun appui depuis 1 min), on échange les fichiers, on relance la nouvelle version (rangée près de
l'horloge) et on ferme l'ancienne. Windows permet de renommer un exe en cours d'utilisation : l'ancien
devient StreamDeckPC.exe.old et est supprimé au démarrage suivant.
"""
import asyncio
import json
import os
import subprocess
import sys
import time
import urllib.request

REPO = "paulremont37-commits/liseuse"
ASSET = "StreamDeckPC.exe"
EVERY = 15 * 60   # GitHub autorise 60 vérifications par heure : 4 par heure, c'est large


def res(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def current():
    try:
        with open(res("version.txt"), encoding="utf-8") as h:
            return h.read().strip() or "dev"
    except OSError:
        return "dev"


def vtuple(v):
    try:
        return tuple(int(x) for x in str(v).lstrip("vV").split("."))
    except ValueError:
        return ()


def latest():
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"User-Agent": "StreamDeckPC", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.load(r)
    asset = next((a for a in data.get("assets", []) if a.get("name") == ASSET), None)
    return data.get("tag_name", "").lstrip("v"), asset


def download(asset, dest):
    tmp = dest + ".part"
    req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "StreamDeckPC"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
    if asset.get("size") and os.path.getsize(tmp) != asset["size"]:
        os.remove(tmp)
        raise OSError("téléchargement incomplet")
    os.replace(tmp, dest)


def swap_and_restart(new):
    """Met le nouvel exe à la place de l'actuel et le lance. Renvoie True si la relance est partie."""
    exe = sys.executable
    old = exe + ".old"
    try:
        if os.path.exists(old):
            os.remove(old)
    except OSError:
        pass
    os.rename(exe, old)
    try:
        os.replace(new, exe)
    except OSError:
        os.rename(old, exe)   # on remet l'ancien en place
        raise
    flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([exe, "--tray", "--updated"], creationflags=flags, close_fds=True)
    return True


def cleanup():
    old = sys.executable + ".old"
    for p in (old, os.path.join(os.path.dirname(sys.executable), "StreamDeckPC.new.exe")):
        try:
            if os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


def enabled(st):
    return st.cfg.get("autoUpdate", True)


async def loop(st):
    st.version = current()
    st.update = {"state": "ok", "text": ""}
    if not (getattr(sys, "frozen", False) and sys.platform == "win32") or st.version == "dev":
        st.update = {"state": "dev", "text": "Version de développement : pas de mise à jour automatique."}
        return
    await asyncio.to_thread(cleanup)
    if "--updated" in sys.argv:
        st.event("info", f"Stream Deck PC mis à jour en v{st.version}.")
    await asyncio.sleep(15)
    while True:
        await check(st)
        await asyncio.sleep(EVERY)


async def check(st, force=False):
    try:
        ver, asset = await asyncio.to_thread(latest)
    except Exception as e:
        st.update = {"state": "error", "text": f"Impossible de vérifier les mises à jour ({type(e).__name__})."}
        return
    if not asset or vtuple(ver) <= vtuple(st.version):
        st.update = {"state": "ok", "text": "", "latest": ver}
        return
    st.update = {"state": "available", "text": f"Nouvelle version disponible : v{ver}.", "latest": ver}
    if not (enabled(st) or force):
        return
    new = os.path.join(os.path.dirname(sys.executable), "StreamDeckPC.new.exe")
    st.update = {"state": "downloading", "text": f"Téléchargement de la v{ver}…", "latest": ver}
    try:
        await asyncio.to_thread(download, asset, new)
    except Exception as e:
        st.update = {"state": "error", "text": f"Téléchargement de la v{ver} raté ({type(e).__name__}). Nouvel essai plus tard.", "latest": ver}
        return
    # on attend un moment calme : aucun appui depuis 1 min (pas de coupure en plein stream)
    st.update = {"state": "ready", "text": f"v{ver} prête : elle s'installera dès que le Stream Deck sera au repos.", "latest": ver}
    while not force and time.time() - getattr(st, "last_press", 0) < 60:
        await asyncio.sleep(10)
    st.event("info", f"Installation de la v{ver} : Stream Deck PC redémarre (2 secondes).")
    try:
        await asyncio.to_thread(swap_and_restart, new)
    except Exception as e:
        st.update = {"state": "error", "text": f"Installation de la v{ver} ratée ({type(e).__name__}: {e}).", "latest": ver}
        return
    await asyncio.sleep(0.5)
    quit_fn = getattr(st, "request_quit", None)
    if quit_fn:
        quit_fn()
    else:
        os._exit(0)
