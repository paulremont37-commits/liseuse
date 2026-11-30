"""
Liaison par câble USB : la tablette parle au PC par le câble, sans Wi-Fi.

On utilise adb (outil officiel Android, fourni avec l'exe) : « adb reverse » fait que, sur la tablette,
l'adresse 127.0.0.1:8765 mène au programme du PC. Il faut juste le « Débogage USB » activé une fois
sur la tablette et « Toujours autoriser » accepté au premier branchement.

Ce fichier vérifie toutes les 3 s si une tablette est branchée et refait la liaison si besoin
(câble rebranché, tablette redémarrée…).
"""
import asyncio
import os
import shutil
import subprocess
import sys

ADB_FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
ADB = ""


def res(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def adb_path():
    """adb fourni avec l'exe, copié une fois dans %LOCALAPPDATA%\\StreamDeckPC\\adb
    (le serveur adb reste lancé : il ne doit pas tourner depuis le dossier temporaire de l'exe)."""
    global ADB
    if ADB:
        return ADB
    src = res("adb")
    if sys.platform == "win32" and all(os.path.exists(os.path.join(src, f)) for f in ADB_FILES):
        dst = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "StreamDeckPC", "adb")
        try:
            os.makedirs(dst, exist_ok=True)
            for f in ADB_FILES:
                a, b = os.path.join(src, f), os.path.join(dst, f)
                if not os.path.exists(b) or os.path.getsize(a) != os.path.getsize(b):
                    try:
                        shutil.copyfile(a, b)
                    except PermissionError:   # adb.exe en cours d'utilisation : on garde la copie existante
                        pass
            ADB = os.path.join(dst, "adb.exe")
            return ADB
        except OSError:
            ADB = os.path.join(src, "adb.exe")
            return ADB
    ADB = shutil.which("adb") or ""
    return ADB


def adb(*args, timeout=8):
    try:
        r = subprocess.run([adb_path(), *args], capture_output=True, text=True, timeout=timeout,
                           creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout or "", r.stderr or ""
    except (OSError, subprocess.SubprocessError) as e:
        return -1, "", f"{type(e).__name__}: {e}"


def devices():
    """[(numéro de série, état)] ; état = device (OK), unauthorized (à autoriser sur la tablette), offline…"""
    code, out, _ = adb("devices")
    if code != 0:
        return None
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            found.append((parts[0], parts[1]))
    return found


def link(serial, port):
    """Relie 127.0.0.1:<port> de la tablette au PC. Ne refait rien si c'est déjà en place."""
    code, out, _ = adb("-s", serial, "reverse", "--list")
    if code == 0 and f"tcp:{port} tcp:{port}" in out:
        return True, False
    code, _, err = adb("-s", serial, "reverse", f"tcp:{port}", f"tcp:{port}")
    return code == 0, code == 0


def stop():
    """À la fermeture du programme : arrête le serveur adb (libère la tablette)."""
    if ADB and os.path.exists(ADB):
        adb("kill-server", timeout=4)


STATUS = {
    "noadb": "Outil USB absent : télécharge la dernière version de StreamDeckPC.exe.",
    "none": "Branche la tablette au PC avec un câble USB (débogage USB activé).",
    "unauthorized": "Sur la tablette, accepte « Autoriser le débogage USB » (coche « Toujours autoriser »).",
    "offline": "Tablette en cours de connexion… si ça dure, débranche et rebranche le câble.",
    "linked": "Tablette branchée en USB.",
    "error": "La liaison USB a échoué : débranche et rebranche le câble.",
}


async def loop(st, port):
    st.usb = {"state": "none", "text": STATUS["none"]}
    if not await asyncio.to_thread(adb_path):
        st.usb = {"state": "noadb", "text": STATUS["noadb"]}
        st.event("warn", STATUS["noadb"])
        return
    last = None
    while True:
        devs = await asyncio.to_thread(devices)
        state = "none"
        if devs:
            states = {s for _, s in devs}
            for serial, s in devs:
                if s != "device":
                    continue
                ok, fresh = await asyncio.to_thread(link, serial, port)
                if ok and fresh:
                    st.event("on", "Tablette branchée en USB : liaison prête.")
                state = "linked" if ok else "error"
                if ok:
                    break
            if state == "none":
                state = "unauthorized" if "unauthorized" in states else "offline"
        st.usb = {"state": state, "text": STATUS[state]}
        if state != last:
            if state == "unauthorized":
                st.event("warn", STATUS["unauthorized"])
            elif state == "none" and last == "linked":
                st.event("info", "Câble USB débranché.")
            last = state
        await asyncio.sleep(3)
