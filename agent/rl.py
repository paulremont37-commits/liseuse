"""
Session Rocket League : victoires, défaites, série, stats cumulées, à partir de l'API officielle du jeu
(« Stats API », https://www.rocketleague.com/developer/stats-api).

Le jeu envoie les stats en local (WebSocket 127.0.0.1:49124) une fois l'API activée dans
<dossier du jeu>/TAGame/Config/TAStatsAPI.ini. Seuls les matchs en ligne comptent (pas l'entraînement
ni les matchs hors ligne). L'API ne donne pas le MMR.
"""
import asyncio
import contextlib
import glob
import json
import os
import sys
import time

WEB_PORT = 49124
SECTION = "[TAGame.MatchStatsExporter_TA]"
INI = f"{SECTION}\r\nPacketSendRate=2\r\nPort=49123\r\nWebPort={WEB_PORT}\r\n"

PLAYLISTS = {1: "Duel", 2: "Doubles", 3: "Standard", 4: "Chaos", 6: "Partie privée", 7: "Saison", 8: "Hors ligne",
             10: "Classé Duel", 11: "Classé Doubles", 13: "Classé Standard", 15: "Snow Day", 16: "Rocket Labs",
             17: "Hoops", 18: "Rumble", 22: "Tournoi", 23: "Dropshot", 27: "Classé Hoops", 28: "Classé Rumble",
             29: "Classé Dropshot", 30: "Classé Snow Day", 34: "Tournoi", 38: "Heatseeker", 41: "Gridiron",
             43: "Heatseeker", 47: "Knockout", 52: "Spike Rush"}

SESSION_GAP = 6 * 3600   # une pause de plus de 6 h démarre une nouvelle session


# --------------------------------------------------------------------------- activation de l'API dans le jeu

_seen_install = ""


def running_install():
    """Si Rocket League tourne, son dossier d'installation (…/rocketleague), quel que soit le disque ou le launcher."""
    global _seen_install
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            if (p.info.get("name") or "").lower() == "rocketleague.exe" and p.info.get("exe"):
                d = os.path.dirname(p.info["exe"])            # …/Binaries/Win64
                root = os.path.dirname(os.path.dirname(d))
                if os.path.isdir(os.path.join(root, "TAGame", "Config")):
                    _seen_install = root
                    return root
    except Exception:
        pass
    return ""


def find_install():
    """Dossier de Rocket League : jeu en cours, manifestes Epic Games, puis emplacements courants."""
    cands = [running_install() or _seen_install]
    for f in glob.glob(r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests\*.item"):
        try:
            with open(f, encoding="utf-8") as h:
                m = json.load(h)
            if m.get("AppName") == "Sugar" or "rocket league" in str(m.get("DisplayName", "")).lower():
                cands.append(m.get("InstallLocation", ""))
        except (OSError, ValueError):
            continue
    cands += [r"C:\Program Files\Epic Games\rocketleague",
              r"C:\Program Files (x86)\Steam\steamapps\common\rocketleague"]
    cands += [f"{d}:\\{sub}" for d in "DEFG" for sub in ("Epic Games\\rocketleague", "Program Files\\Epic Games\\rocketleague",
                                                         "SteamLibrary\\steamapps\\common\\rocketleague")]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "TAGame", "Config")):
            return c
    return ""


def ini_path(install):
    return os.path.join(install, "TAGame", "Config", "TAStatsAPI.ini")


def ini_values(path):
    """Réglages lus dans un .ini du jeu (clés en minuscules), ou None s'il n'existe pas."""
    if not os.path.exists(path):
        return None
    vals = {}
    try:
        with open(path, encoding="utf-8", errors="ignore") as h:
            for line in h.read().splitlines():
                line = line.strip()
                if line and not line.startswith(";") and "=" in line:
                    k, v = line.split("=", 1)
                    vals[k.strip().lower()] = v.strip()
    except OSError:
        return None
    return vals


def _on(vals):
    try:
        rate = float(vals.get("packetsendrate", "0") or 0)
    except ValueError:
        rate = 0.0
    return rate > 0 and vals.get("webport", "1") != "0"


def api_status():
    """'on' si l'API est activée, 'off' sinon, 'nogame' si le jeu est introuvable.
    Le jeu reconstruit TAStatsAPI.ini à partir de DefaultStatsAPI.ini quand celui-ci est plus récent (mise à jour
    du jeu) : il faut donc que les DEUX fichiers aient l'API activée."""
    inst = find_install()
    if not inst:
        return "nogame", ""
    cfg = os.path.join(inst, "TAGame", "Config")
    ta, de = ini_values(os.path.join(cfg, "TAStatsAPI.ini")), ini_values(os.path.join(cfg, "DefaultStatsAPI.ini"))
    files = [v for v in (ta, de) if v is not None]
    if not files:
        return "off", inst
    return ("on" if all(_on(v) for v in files) else "off"), inst


def _patch_default(path):
    """Met PacketSendRate=2 dans DefaultStatsAPI.ini en gardant le reste du fichier (commentaires compris)."""
    with open(path, encoding="utf-8", errors="ignore") as h:
        lines = h.read().splitlines()
    out, done, in_sec = [], False, False
    for line in lines:
        st_ = line.strip()
        if st_.startswith("["):
            if in_sec and not done:
                out.append("PacketSendRate=2")
                done = True
            in_sec = st_.lower() == SECTION.lower()
        if in_sec and st_.lower().replace(" ", "").startswith("packetsendrate="):
            out.append("PacketSendRate=2")
            done = True
            continue
        if in_sec and st_.lower().replace(" ", "") == "webport=0":
            out.append(f"WebPort={WEB_PORT}")
            continue
        out.append(line)
    if not done:
        if not any(l.strip().lower() == SECTION.lower() for l in lines):
            out += ["", SECTION]
        out.append("PacketSendRate=2")
    with open(path, "w", encoding="utf-8") as h:
        h.write("\r\n".join(out) + "\r\n")


def write_ini(install):
    with open(ini_path(install), "w", encoding="utf-8") as h:
        h.write(INI)
    default = os.path.join(install, "TAGame", "Config", "DefaultStatsAPI.ini")
    if os.path.exists(default) and not _on(ini_values(default) or {}):
        _patch_default(default)


def enable_api():
    """Active l'API. Si Windows refuse (dossier protégé), relance ce programme en administrateur juste pour ça."""
    inst = find_install()
    if not inst:
        return "Rocket League introuvable (installé avec Epic Games ?)"
    try:
        write_ini(inst)
        return ""
    except PermissionError:
        if sys.platform != "win32" or not getattr(sys, "frozen", False):
            return "accès refusé au dossier du jeu"
        import ctypes
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'--enable-rl-api "{inst}"', None, 0)
        return "" if r > 32 else "autorisation administrateur refusée"
    except OSError as e:
        return f"{type(e).__name__}: {e}"


# --------------------------------------------------------------------------- session

class Session:
    def __init__(self, st):
        self.st = st
        cfg = st.cfg.get("rl") or {}
        self.name = cfg.get("name", "")           # pseudo réglé à la main (sinon détection automatique)
        self.matches = cfg.get("matches", [])      # matchs terminés de la session
        self.started = cfg.get("started", time.time())
        if self.matches and time.time() - self.matches[-1]["t"] > SESSION_GAP:
            self.reset(save=False)
        self.cur = None                            # match en cours
        self.connected = False
        self.status, self.install = api_status()

    # -- persistance
    def save(self):
        self.st.cfg["rl"] = {"name": self.name, "matches": self.matches[-200:], "started": self.started}
        self.st.save_cfg()

    def reset(self, save=True):
        self.matches, self.started = [], time.time()
        if save:
            self.save()

    # -- qui suis-je ?
    def me(self):
        if self.name:
            return self.name, "réglé"
        # caméra du joueur (Target) la plus suivie pendant les matchs
        votes = {}
        for m in self.matches + ([self.cur] if self.cur else []):
            for n, c in (m.get("targets") or {}).items():
                votes[n] = votes.get(n, 0) + c
        if votes:
            return max(votes, key=votes.get), "détecté"
        # sinon : le seul joueur présent dans tous les matchs
        sets = [set(p["name"] for p in m["players"]) for m in self.matches if m.get("players")]
        if len(sets) >= 2:
            common = set.intersection(*sets)
            if len(common) == 1:
                return common.pop(), "détecté"
        return "", ""

    # -- événements de l'API
    def on_message(self, ev, data):
        if ev == "UpdateState":
            guid = data.get("MatchGuid") or ""
            game = data.get("Game") or {}
            if not guid:          # entraînement / hors ligne : ignoré
                return False
            if self.cur and self.cur["guid"] != guid and self.cur.get("winner") is not None:
                self.finish(self.cur["winner"])          # nouveau match alors que le précédent avait un gagnant
            if not self.cur or self.cur["guid"] != guid:
                self.cur = {"guid": guid, "t0": time.time(), "targets": {}, "players": [], "teams": [], "playlist": 0}
            c = self.cur
            c["playlist"] = game.get("PlaylistId", c["playlist"])
            c["time"] = game.get("TimeSeconds", 0)
            c["ot"] = bool(game.get("bOvertime"))
            c["teams"] = [{"name": t.get("Name", ""), "score": t.get("Score", 0), "num": t.get("TeamNum", i),
                           "color": t.get("ColorPrimary", "")} for i, t in enumerate(game.get("Teams") or [])]
            c["players"] = [{"name": p.get("Name", ""), "team": p.get("TeamNum", 0), "score": p.get("Score", 0),
                             "goals": p.get("Goals", 0), "assists": p.get("Assists", 0), "saves": p.get("Saves", 0),
                             "shots": p.get("Shots", 0), "demos": p.get("Demos", 0)} for p in data.get("Players") or []]
            # Depuis la saison 25, la fin de match n'envoie plus toujours « MatchEnded » : le gagnant est aussi dans
            # UpdateState (bHasWinner + Winner = nom de l'équipe). On le garde pour compter le match à sa fermeture.
            if game.get("bHasWinner") and game.get("Winner"):
                w = next((t["num"] for t in c["teams"] if t["name"] == game["Winner"]), None)
                if w is not None:
                    c["winner"] = w
            if game.get("bHasTarget") and isinstance(game.get("Target"), dict):
                n = game["Target"].get("Name")
                if n:
                    c["targets"][n] = c["targets"].get(n, 0) + 1
            return "live"
        if ev == "MatchEnded" and self.cur and (data.get("MatchGuid") or "") in ("", self.cur["guid"]):
            return self.finish(data.get("WinnerTeamNum", self.cur.get("winner", -1)))
        if ev in ("MatchDestroyed", "MatchEnded"):
            # match fermé (fin normale ou retour au menu) : compté seulement si un gagnant était connu
            if self.cur and self.cur.get("winner") is not None:
                return self.finish(self.cur["winner"])
            self.cur = None
            return "live"
        return False

    def finish(self, winner):
        c = self.cur
        self.cur = None
        if not c:
            return False
        m = {"guid": c["guid"], "t": time.time(), "playlist": c["playlist"], "winner": winner if winner is not None else -1,
             "teams": c["teams"], "players": c["players"], "targets": c["targets"], "ot": c.get("ot", False)}
        if any(x["guid"] == m["guid"] for x in self.matches):
            return "live"
        if self.matches and m["t"] - self.matches[-1]["t"] > SESSION_GAP:
            self.reset(save=False)
        self.matches.append(m)
        self.save()
        return "match"

    # -- résumé envoyé à la tablette et à la fenêtre
    def summary(self):
        me, how = self.me()
        res, tot = [], {"goals": 0, "assists": 0, "saves": 0, "shots": 0, "demos": 0, "score": 0}
        modes = {}
        for m in self.matches:
            p = next((x for x in m["players"] if x["name"] == me), None) if me else None
            win = None if p is None else (m["winner"] == p["team"])
            us = them = None
            if p is not None and len(m["teams"]) == 2:
                us = m["teams"][p["team"]]["score"] if p["team"] < 2 else None
                them = m["teams"][1 - p["team"]]["score"] if p["team"] < 2 else None
            if p:
                for k in tot:
                    tot[k] += p.get(k, 0)
            mode = PLAYLISTS.get(m["playlist"], f"Mode {m['playlist']}")
            md = modes.setdefault(mode, {"mode": mode, "w": 0, "l": 0})
            if win is True:
                md["w"] += 1
            elif win is False:
                md["l"] += 1
            res.append({"t": m["t"], "mode": mode, "win": win, "us": us, "them": them, "ot": m.get("ot", False),
                        "me": p})
        w = sum(1 for r in res if r["win"] is True)
        l = sum(1 for r in res if r["win"] is False)
        streak = 0
        for r in reversed(res):
            if r["win"] is None:
                continue
            if streak == 0:
                streak = 1 if r["win"] else -1
            elif (streak > 0) == r["win"]:
                streak += 1 if r["win"] else -1
            else:
                break
        live = None
        if self.cur and self.cur.get("teams"):
            c = self.cur
            p = next((x for x in c["players"] if x["name"] == me), None) if me else None
            live = {"mode": PLAYLISTS.get(c["playlist"], ""), "time": c.get("time", 0), "ot": c.get("ot", False),
                    "teams": c["teams"], "myTeam": p["team"] if p else None}
        return {"type": "rl", "status": self.status, "connected": self.connected, "me": me, "meHow": how,
                "started": self.started, "w": w, "l": l, "n": len(res), "streak": streak, "tot": tot,
                "modes": sorted(modes.values(), key=lambda x: -(x["w"] + x["l"])),
                "last": res[-12:][::-1], "live": live}


# --------------------------------------------------------------------------- diagnostic
# Note ce que le jeu envoie vraiment (événements, champs) pour voir si une nouvelle saison a ajouté des infos,
# par exemple le MMR ou le rang. Les pseudos et identifiants des autres joueurs sont masqués dans le texte.
LOOK = ("mmr", "rank", "skill", "tier", "division", "div", "rating", "elo", "matchmaking")


class Diag:
    def __init__(self):
        self.started = time.time()
        self.events = {}          # nom d'événement → nombre reçu
        self.fields = {}          # chemin de champ → exemple de valeur
        self.samples = {}         # nom d'événement → dernier message (tronqué)
        self.attempts = 0
        self.last_error = ""
        self.connected_at = 0

    def walk(self, obj, path=""):
        if isinstance(obj, dict):
            for k, v in obj.items():
                self.walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(obj, list):
            for v in obj[:3]:
                self.walk(v, path + "[]")
        elif path not in self.fields or len(self.fields) < 400:
            self.fields.setdefault(path, obj)

    def note(self, ev, data):
        self.events[ev] = self.events.get(ev, 0) + 1
        self.walk(data, ev)
        if ev not in self.samples or self.events[ev] % 50 == 1:
            self.samples[ev] = data


def _mask(obj, me):
    """Masque pseudos et identifiants des autres joueurs avant copie."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            kl = k.lower()
            if kl in ("name", "playername") and isinstance(v, str):
                out[k] = "(moi)" if me and v == me else "(joueur)"
            elif kl in ("primaryid", "id", "onlineid", "epicaccountid", "uniqueid") and isinstance(v, (str, int)):
                out[k] = "(id)"
            else:
                out[k] = _mask(v, me)
        return out
    if isinstance(obj, list):
        return [_mask(v, me) for v in obj]
    return obj


def diag_text(st):
    sess = getattr(st, "rl", None)
    d = getattr(sess, "diag", None)
    lines = [f"DIAG ROCKET LEAGUE · Stream Deck PC v{getattr(st, 'version', '?')} · {time.strftime('%Y-%m-%d %H:%M')}"]
    status, inst = api_status()
    lines.append(f"Jeu trouvé : {'oui' if inst else 'non'}{' · ' + inst if inst else ''}")
    lines.append(f"API dans le fichier : {status}")
    if inst:
        for name in ("TAStatsAPI.ini", "DefaultStatsAPI.ini"):
            p = os.path.join(inst, "TAGame", "Config", name)
            v = ini_values(p)
            if v is not None:
                try:
                    mt = time.strftime("%d/%m %H:%M", time.localtime(os.path.getmtime(p)))
                except OSError:
                    mt = "?"
                lines.append(f"{name} (modifié le {mt}) : PacketSendRate={v.get('packetsendrate', '—')} · Port={v.get('port', '—')} · "
                             f"WebPort={v.get('webport', '—')} → {'activé' if _on(v) else 'COUPÉ'}")
        try:
            import psutil
            rl_run = any((p.info.get("name") or "").lower() == "rocketleague.exe" for p in psutil.process_iter(["name"]))
        except Exception:
            rl_run = None
        lines.append(f"Rocket League lancé : {'oui' if rl_run else 'non' if rl_run is not None else '?'}")
    if not sess or not d:
        lines.append("Suivi pas encore démarré.")
        return "\n".join(lines)
    me = sess.me()[0]
    lines.append(f"Connecté au jeu : {'oui' if sess.connected else 'non'} · essais de connexion : {d.attempts}"
                 + (f" · dernière erreur : {d.last_error}" if d.last_error and not sess.connected else ""))
    lines.append(f"Matchs suivis cette session : {len(sess.matches)} · pseudo : {'réglé' if sess.name else ('détecté' if me else 'pas encore')}")
    if not d.events:
        lines.append("Aucun message reçu du jeu depuis le démarrage (lance une partie, même en entraînement).")
    else:
        lines.append("Événements reçus : " + ", ".join(f"{k} ×{v}" for k, v in sorted(d.events.items(), key=lambda x: -x[1])))
        hits = [(k, v) for k, v in d.fields.items() if any(w in k.lower().rsplit(".", 1)[-1] for w in LOOK)]
        lines.append("Champs MMR / rang : " + ("; ".join(f"{k} = {json.dumps(v)[:40]}" for k, v in hits) if hits
                                               else "AUCUN (le jeu n'envoie toujours pas le MMR)"))
        lines.append(f"Tous les champs vus ({len(d.fields)}) :")
        lines.append(", ".join(sorted(d.fields))[:6000])
        for ev, data in d.samples.items():
            lines.append(f"Exemple {ev} : {json.dumps(_mask(data, me), ensure_ascii=False)[:1500]}")
    return "\n".join(lines)


def repair(st, sess):
    """Une mise à jour du jeu (nouvelle saison…) peut remettre le fichier de config à zéro et couper les stats.
    Si tu les avais activées, on les réactive tout seul. Renvoie True si le fichier a été réécrit."""
    if sess.status == "on":
        if not st.cfg.get("rl_api_wanted"):
            st.cfg["rl_api_wanted"] = True
            st.save_cfg()
        sess.repair_warned = False
        return False
    if sess.status != "off" or not st.cfg.get("rl_api_wanted") or not sess.install:
        return False
    try:
        write_ini(sess.install)
    except OSError:
        if not getattr(sess, "repair_warned", False):
            sess.repair_warned = True
            st.event("warn", "Rocket League : la mise à jour du jeu a coupé les stats. Clique sur « Activer » dans la carte "
                             "Rocket League, puis relance le jeu.")
        return False
    sess.status, sess.install = api_status()
    st.event("info", "Rocket League : la mise à jour du jeu avait coupé les stats, elles sont réactivées. "
                     "Relance Rocket League pour qu'elles remarchent.")
    return True


@contextlib.asynccontextmanager
async def _closing(ws):
    try:
        yield ws
    finally:
        try:
            await ws.close()
        except Exception:
            pass


async def loop(st, broadcast):
    """Se connecte au jeu quand il tourne ; prévient les tablettes à chaque match terminé."""
    import websockets
    sess = Session(st)
    sess.diag = Diag()
    st.rl = sess
    while True:
        sess.status, sess.install = api_status()
        try:
            if repair(st, sess):
                await broadcast(sess.summary())
        except Exception:
            pass
        try:
            sess.diag.attempts += 1
            ws_cm = None
            for host in ("127.0.0.1", "[::1]"):        # le jeu peut n'écouter qu'en IPv6 (localhost)
                try:
                    ws_cm = await websockets.connect(f"ws://{host}:{WEB_PORT}", open_timeout=3, ping_interval=None,
                                                     max_size=2 ** 22, compression=None)
                    sess.diag.host = host
                    break
                except OSError as e:
                    sess.diag.last_error = f"{type(e).__name__}: {e}"[:160]
            if ws_cm is None:
                raise ConnectionRefusedError(sess.diag.last_error or "refusé")
            async with _closing(ws_cm) as ws:
                sess.connected = True
                sess.diag.last_error = ""
                sess.diag.connected_at = time.time()
                st.event("info", "Rocket League connecté : la session est suivie.")
                await broadcast(sess.summary())
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                        data = msg.get("Data")
                        if isinstance(data, str):
                            data = json.loads(data)
                        sess.diag.note(msg.get("Event", "?"), data or {})
                        kind = sess.on_message(msg.get("Event", ""), data or {})
                    except (ValueError, TypeError, KeyError):
                        continue
                    if kind == "match":
                        s = sess.summary()
                        last = s["last"][0] if s["last"] else None
                        if last and last["win"] is not None:
                            st.event("info", f"Rocket League : {'victoire' if last['win'] else 'défaite'} ({last['mode']}) — session {s['w']} V / {s['l']} D")
                        await broadcast(s)
                    # (pas d'envoi pendant le match : la tablette n'affiche que la session, et ça épargne sa batterie)
        except Exception as e:
            sess.diag.last_error = f"{type(e).__name__}: {e}"[:160]
        if sess.connected:
            sess.connected = False
            sess.cur = None
            await broadcast(sess.summary())
        await asyncio.sleep(5)


def current(st):
    s = getattr(st, "rl", None)
    return s.summary() if s else None
