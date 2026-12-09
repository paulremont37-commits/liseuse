"""
Pages automatiques : quelle appli est au premier plan sur le PC (celle où tu joues / cliques).

Toutes les 0,5 s on regarde la fenêtre active ; la tablette n'est prévenue que quand l'appli change
(elle passe alors sur la page liée à cette appli, s'il y en a une). Rien n'est envoyé tant que tu restes
dans la même appli, donc ça ne coûte rien à la tablette.
"""
import asyncio
import ctypes
import os
import sys

# fenêtres furtives de Windows (menu Démarrer, recherche, Alt-Tab…) : on ne les compte pas comme un changement
IGNORE = {"streamdeckpc", "searchhost", "searchapp", "startmenuexperiencehost", "shellexperiencehost",
          "lockapp", "textinputhost", "applicationframehost", "systemsettings_broker", "taskmgr_broker",
          "rundll32", "dwm", "ctfmon", "widgets", "screenclippinghost", "snippingtool_broker"}
EXTRA = {"streamlabs obs": "Streamlabs", "streamlabs desktop": "Streamlabs", "obs64": "OBS",
         "code": "VS Code", "notepad": "Bloc-notes", "explorer": "Explorateur", "msedge": "Edge"}

_names = {}
_U32 = None


def u32():
    """user32 à part (types déclarés ici sans toucher à ceux des autres modules)."""
    global _U32
    if _U32 is None:
        from ctypes import wintypes as w
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetForegroundWindow.restype = w.HWND
        u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        u.GetWindowThreadProcessId.restype = w.DWORD
        u.IsWindowVisible.argtypes = [w.HWND]
        u.GetWindow.argtypes = [w.HWND, ctypes.c_uint]
        u.GetWindow.restype = w.HWND
        u.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.GetWindowTextLengthW.argtypes = [w.HWND]
        _U32 = u
    return _U32


def _exe(pid):
    """Nom de l'exe d'un processus (mis en cache)."""
    if pid in _names:
        return _names[pid]
    name = ""
    if sys.platform == "win32":
        from ctypes import wintypes as w
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        k32.OpenProcess.restype = w.HANDLE
        k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
        k32.CloseHandle.argtypes = [w.HANDLE]
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if h:
            try:
                buf = ctypes.create_unicode_buffer(1024)
                size = w.DWORD(len(buf))
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                    name = os.path.basename(buf.value)
            finally:
                k32.CloseHandle(h)
    if len(_names) > 500:
        _names.clear()
    _names[pid] = name
    return name


def app_of_pid(pid):
    exe = _exe(pid)
    if not exe:
        return None
    key = os.path.splitext(exe)[0].lower()
    try:
        from mixer import NAMES
    except Exception:
        NAMES = {}
    name = NAMES.get(key) or EXTRA.get(key) or os.path.splitext(exe)[0]
    name = name[:1].upper() + name[1:]
    return {"app": key, "name": name[:28]}


def foreground():
    if sys.platform != "win32":
        return None
    u = u32()
    hwnd = u.GetForegroundWindow()
    if not hwnd:
        return None
    from ctypes import wintypes as w
    pid = w.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return app_of_pid(pid.value) if pid.value else None


def open_apps():
    """Applis qui ont une fenêtre visible (pour la liste « lier une appli » de la tablette)."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes as w
    u = u32()
    pids = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def cb(hwnd, _):
        if not u.IsWindowVisible(hwnd) or u.GetWindow(hwnd, 4):       # GW_OWNER : fenêtre secondaire
            return True
        if u.GetWindowLongW(hwnd, -20) & 0x80:                         # WS_EX_TOOLWINDOW
            return True
        if u.GetWindowTextLengthW(hwnd) == 0:
            return True
        pid = w.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pids.append(pid.value)
        return True

    proc = WNDENUMPROC(cb)
    u.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]
    u.EnumWindows(proc, 0)
    seen, out = set(), []
    for pid in pids:
        a = app_of_pid(pid)
        if a and a["app"] not in IGNORE and a["app"] not in seen:
            seen.add(a["app"])
            out.append(a)
    return out


async def loop(st, broadcast):
    st.focus = None
    st.recent_apps = []
    if sys.platform != "win32":
        return
    while True:
        await asyncio.sleep(0.5)
        try:
            a = foreground()
        except Exception:
            a = None
        if not a or a["app"] in IGNORE:
            continue
        if st.focus and st.focus["app"] == a["app"]:
            continue
        st.focus = a
        st.recent_apps = [a] + [x for x in st.recent_apps if x["app"] != a["app"]][:19]
        await broadcast({"type": "focus", **a})


def apps_message(st):
    """Liste pour la tablette : applis ouvertes + celles utilisées récemment."""
    try:
        apps = open_apps()
    except Exception:
        apps = []
    have = {a["app"] for a in apps}
    apps += [a for a in getattr(st, "recent_apps", []) if a["app"] not in have]
    return {"type": "apps", "apps": apps[:40], "focus": getattr(st, "focus", None)}
