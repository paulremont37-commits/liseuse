"""
Voicemod piloté directement (Control API officielle de Voicemod), sans raccourci clavier.

Il faut une clé gratuite demandée à Voicemod (https://control-api.voicemod.net/getting-started), collée une
fois dans la fenêtre de Stream Deck PC. Elle reste sur le PC (fichier de config), elle n'est jamais envoyée
à la tablette.

Voicemod écoute en local sur ws://localhost:<port>/v1 (un port parmi une liste fixe). On s'y connecte,
on s'enregistre avec la clé, puis on récupère : les soundboards et leurs sons, les voix, la voix en cours,
et l'état du changeur de voix, de « m'entendre » et du micro. La tablette reçoit un résumé (message
« vm ») à chaque changement, et peut jouer un son, tout arrêter, changer de voix ou basculer un réglage.
"""
import asyncio
import json
import uuid

PORTS = [59129, 20000, 39273, 42152, 43782, 46667, 35679, 37170, 38501, 33952, 30546]
TOGGLES = {"vc": "toggleVoiceChanger", "hear": "toggleHearMyVoice", "mute": "toggleMuteMic"}


def low(d):
    """Clés en minuscules (la doc de Voicemod mélange « Id » et « id », « Name » et « name », et a même des
    clés comme « isCustom" » avec un guillemet en trop)."""
    return {str(k).lower().strip('" '): v for k, v in d.items()} if isinstance(d, dict) else {}


class VM:
    def __init__(self, st, broadcast):
        self.st, self.broadcast = st, broadcast
        self.ws = None
        self.state = "nokey"          # nokey | off (Voicemod fermé) | refused (clé refusée) | on
        self.boards = []              # [{id, name, enabled, sounds:[{id, name, file, enabled}]}]
        self.voices = []              # [{id, name, enabled, fav}]
        self.voice = ""
        self.flags = {"vc": None, "hear": None, "mute": None}
        self.files = {}               # nom complet « Soundboard - Son » → FileName (getMemes)
        self.bitmaps = {}             # (kind, id) → data:image/png;base64,…
        self.waiting = {}             # id de requête → Future
        self.changed = asyncio.Event()
        self.reg = None               # réponse à registerClient (avec ou sans id renvoyé)

    # ---------------------------------------------------------------- résumé pour la tablette
    def summary(self):
        return {"type": "vm", "state": self.state, "boards": self.boards, "voices": self.voices,
                "voice": self.voice, "flags": self.flags}

    def text(self):
        return {"nokey": "Pas de clé : colle ta clé Voicemod pour l'activer.",
                "off": "Voicemod n'est pas ouvert (ou pas trouvé).",
                "refused": "Voicemod a refusé la clé : vérifie-la (copie-colle sans espace).",
                "on": f"Connecté · {sum(len(b['sounds']) for b in self.boards)} sons · {len(self.voices)} voix"}[self.state]

    # ---------------------------------------------------------------- envoi
    async def send(self, action, payload=None, wait=False, timeout=6):
        if not self.ws:
            raise ConnectionError("Voicemod non connecté")
        rid = str(uuid.uuid4())
        fut = None
        if wait:
            fut = asyncio.get_running_loop().create_future()
            self.waiting[rid] = fut
        await self.ws.send(json.dumps({"action": action, "id": rid, "payload": payload or {}}))
        if fut:
            try:
                return await asyncio.wait_for(fut, timeout)
            finally:
                self.waiting.pop(rid, None)

    # ---------------------------------------------------------------- réception
    def on_message(self, msg):
        kind = msg.get("actionType") or msg.get("action") or ""
        obj = msg.get("actionObject") if "actionObject" in msg else msg.get("payload")
        obj = obj if isinstance(obj, dict) else {}
        rid = msg.get("actionID") or msg.get("actionId") or msg.get("id")
        if rid in self.waiting and not self.waiting[rid].done():
            self.waiting[rid].set_result((kind, obj))
        if kind == "registerClient" and self.reg and not self.reg.done():
            self.reg.set_result(obj)
            return
        changed = True
        if kind == "getAllSoundboard":
            boards = []
            for b in obj.get("soundboards") or obj.get("soundboard") or []:
                b = low(b)
                sounds = []
                for s in b.get("sounds") or []:
                    s = low(s)
                    sounds.append({"id": str(s.get("id", "")), "name": s.get("name", "")[:40],
                                   "enabled": s.get("enabled", True) is not False})
                boards.append({"id": str(b.get("id", "")), "name": b.get("name", "")[:30],
                               "enabled": b.get("enabled", True) is not False, "sounds": sounds,
                               "custom": bool(b.get("iscustom")) if "iscustom" in b else None})
            self.boards = boards
            self.map_files()
        elif kind == "getMemes":
            for m in obj.get("listOfMemes") or []:
                m = low(m)
                if m.get("name") and m.get("filename"):
                    self.files[m["name"]] = str(m["filename"])
            self.map_files()
        elif kind == "getVoices":
            vs = []
            for v in obj.get("voices") or (obj.get("freeVoices") or []):
                v = low(v)
                vs.append({"id": str(v.get("id") or v.get("voiceid") or ""), "name": (v.get("friendlyname") or v.get("id") or "")[:30],
                           "enabled": v.get("enabled", True) is not False, "fav": bool(v.get("favorited"))})
            self.voices = [v for v in vs if v["id"]]
            cur = msg.get("currentVoice") or obj.get("currentVoice") or obj.get("selectedVoice")
            if cur:
                self.voice = str(cur)
        elif kind in ("getCurrentVoice", "voiceChangedEvent", "voiceLoadedEvent", "loadVoice"):
            v = obj.get("voiceID") or obj.get("voiceId")
            if v:
                self.voice = str(v)
        elif kind in ("toggleVoiceChanger", "voiceChangerEnabledEvent", "voiceChangerDisabledEvent", "getVoiceChangerStatus"):
            self.flags["vc"] = self.value(obj, kind, "voiceChangerEnabledEvent", "voiceChangerDisabledEvent")
        elif kind in ("toggleHearMyVoice", "hearMySelfEnabledEvent", "hearMySelfDisabledEvent", "getHearMyselfStatus"):
            self.flags["hear"] = self.value(obj, kind, "hearMySelfEnabledEvent", "hearMySelfDisabledEvent")
        elif kind in ("toggleMuteMic", "toggleMute", "muteMicrophoneEnabledEvent", "muteMicrophoneDisabledEvent", "getMuteMicStatus"):
            self.flags["mute"] = self.value(obj, kind, "muteMicrophoneEnabledEvent", "muteMicrophoneDisabledEvent")
        elif kind == "getBitmap":
            res = obj.get("result") if isinstance(obj.get("result"), dict) else obj
            img = res.get("transparent") or res.get("default") or res.get("selected") if isinstance(res, dict) else None
            key = ("meme", str(obj.get("memeId"))) if obj.get("memeId") else ("voice", str(obj.get("voiceID") or ""))
            if img and key[1]:
                self.bitmaps[key] = "data:image/png;base64," + img if not str(img).startswith("data:") else img
            changed = False
        else:
            changed = False
        if changed:
            self.changed.set()

    @staticmethod
    def value(obj, kind, on_ev, off_ev):
        if kind == on_ev:
            return True
        if kind == off_ev:
            return False
        v = obj.get("value")
        return bool(v) if v is not None else None

    def map_files(self):
        """playMeme attend le « FileName » de getMemes ; à défaut on essaie l'id du son."""
        for b in self.boards:
            for s in b["sounds"]:
                s["file"] = self.files.get(f"{b['name']} - {s['name']}") or self.files.get(s["name"]) or s["id"]

    async def refresh(self):
        """Relit soundboards et voix : Voicemod ne prévient pas quand tu ajoutes ou supprimes un son."""
        if self.state != "on" or not self.ws:
            return
        self.files = {}
        for a in ("getAllSoundboard", "getMemes", "getVoices"):
            try:
                await self.send(a)
            except Exception:
                return
        await asyncio.sleep(0.8)

    # ---------------------------------------------------------------- actions de la tablette
    async def play(self, sid):
        f = next((s.get("file", s["id"]) for b in self.boards for s in b["sounds"] if s["id"] == sid), sid)
        await self.send("playMeme", {"FileName": f, "IsKeyDown": True})

    async def stop(self):
        await self.send("stopAllMemeSounds")

    async def load_voice(self, vid):
        await self.send("loadVoice", {"voiceID": vid})
        self.voice = vid
        self.changed.set()

    async def toggle(self, what):
        await self.send(TOGGLES[what])
        if self.flags.get(what) is not None:   # retour immédiat sur la tablette ; Voicemod confirme ensuite
            self.flags[what] = not self.flags[what]
            self.changed.set()

    async def bitmaps_for(self, kind, ids):
        out = {}
        for i in ids[:60]:
            key = (kind, str(i))
            if key not in self.bitmaps:
                try:
                    await self.send("getBitmap", {"memeId": i} if kind == "meme" else {"voiceID": i}, wait=True, timeout=3)
                except Exception:
                    pass
            if key in self.bitmaps:
                out[str(i)] = self.bitmaps[key]
        return {"type": "vm_bitmaps", "kind": kind, "images": out}

    # ---------------------------------------------------------------- connexion
    async def connect_once(self, key):
        import websockets
        for port in PORTS:
            try:
                ws = await websockets.connect(f"ws://localhost:{port}/v1/", open_timeout=1.5, ping_interval=20,
                                              max_size=2 ** 26, compression=None)
            except Exception:
                continue
            return ws
        return None

    async def run(self):
        last_note = None
        while True:
            key = (self.st.cfg.get("voicemod_key") or "").strip()
            if not key:
                self.state = "nokey"
                await asyncio.sleep(3)
                continue
            ws = await self.connect_once(key)
            if not ws:
                if self.state != "off":
                    self.state = "off"
                    await self.broadcast(self.summary())
                await asyncio.sleep(5)
                continue
            self.ws = ws
            reader = asyncio.get_running_loop().create_task(self.read(ws))
            try:
                self.reg = asyncio.get_running_loop().create_future()
                await self.send("registerClient", {"clientKey": key})
                obj = await asyncio.wait_for(self.reg, 8)
                status = low(obj.get("status") if isinstance(obj.get("status"), dict) else {})
                if status and status.get("code") not in (200, "200"):
                    self.state = "refused"
                    if last_note != "refused":
                        self.st.event("warn", "Voicemod a refusé la clé : vérifie-la dans la fenêtre de Stream Deck PC.")
                        last_note = "refused"
                    await self.broadcast(self.summary())
                    await ws.close()
                    await asyncio.sleep(30)
                    continue
                self.state = "on"
                if last_note != "on":
                    self.st.event("info", "Voicemod connecté : sons, voix et réglages pilotables depuis la tablette.")
                    last_note = "on"
                for a in ("getAllSoundboard", "getMemes", "getVoices", "getCurrentVoice", "getVoiceChangerStatus",
                          "getHearMyselfStatus", "getMuteMicStatus"):
                    await self.send(a)
                await asyncio.sleep(0.8)
                await self.broadcast(self.summary())
                while not reader.done():
                    try:
                        await asyncio.wait_for(self.changed.wait(), 60)
                    except asyncio.TimeoutError:
                        await self.refresh()      # toutes les minutes : sons ajoutés / supprimés dans Voicemod
                        if not self.changed.is_set():
                            continue
                    self.changed.clear()
                    await asyncio.sleep(0.15)   # regroupe les changements qui arrivent ensemble
                    await self.broadcast(self.summary())
            except Exception:
                pass
            finally:
                reader.cancel()
                self.ws = None
                try:
                    await ws.close()
                except Exception:
                    pass
            if self.state == "on":
                self.state = "off"
                await self.broadcast(self.summary())
            await asyncio.sleep(3)

    async def read(self, ws):
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self.on_message(msg)


async def loop(st, broadcast):
    st.vm = VM(st, broadcast)
    await st.vm.run()


async def handle(st, ws, msg):
    """Messages de la tablette : vm_get, vm_play, vm_stop, vm_voice, vm_toggle, vm_bitmaps."""
    vm = getattr(st, "vm", None)
    t = msg.get("type")
    rid = msg.get("id")
    if not vm:
        return
    if t == "vm_get":
        await vm.refresh()     # la tablette ouvre le Soundboard ou l'éditeur : on relit tout de suite
        await ws.send(json.dumps(vm.summary()))
        return
    if t == "vm_bitmaps":
        ids = [str(i) for i in (msg.get("ids") or [])][:60]
        await ws.send(json.dumps(await vm.bitmaps_for("voice" if msg.get("kind") == "voice" else "meme", ids)))
        return
    if vm.state != "on":
        await ws.send(json.dumps({"type": "result", "id": rid, "ok": False, "reason": vm.text()}))
        return
    try:
        if t == "vm_play":
            await vm.play(str(msg.get("sound", "")))
        elif t == "vm_stop":
            await vm.stop()
        elif t == "vm_voice":
            await vm.load_voice(str(msg.get("voice", "")))
        elif t == "vm_toggle" and msg.get("what") in TOGGLES:
            await vm.toggle(msg["what"])
        else:
            raise ValueError("action inconnue")
        await ws.send(json.dumps({"type": "result", "id": rid, "ok": True}))
        st.presses += 1
        st.event("press", f"Voicemod · {msg.get('label') or t[3:]}", label=msg.get("label") or "Voicemod", keys="Voicemod")
    except Exception as e:
        await ws.send(json.dumps({"type": "result", "id": rid, "ok": False, "reason": f"Voicemod : {type(e).__name__}"}))


def current(st):
    vm = getattr(st, "vm", None)
    return vm.summary() if vm else None
