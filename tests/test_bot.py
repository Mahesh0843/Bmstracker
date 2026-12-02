import json, os, sys, threading, time, urllib.parse, http.server, tempfile
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["TELEGRAM_API"] = "http://127.0.0.1:8899"
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import tracker

sent, updates = [], []
BLOCKED = {"444"}

class TG(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        body = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        method = self.path.rsplit("/", 1)[1]
        if method == "getUpdates":
            off = int(body.get("offset", ["0"])[0])
            res = [u for u in updates if u["update_id"] >= off]
            if not res: time.sleep(0.3)
            out = {"ok": True, "result": res}
        else:
            chat = body["chat_id"][0]
            if chat in BLOCKED:
                self.send_response(403); self.end_headers(); self.wfile.write(b"{}"); return
            sent.append((chat, body["text"][0]))
            out = {"ok": True, "result": {}}
        self.send_response(200); self.end_headers(); self.wfile.write(json.dumps(out).encode())

srv = http.server.ThreadingHTTPServer(("127.0.0.1", 8899), TG)
threading.Thread(target=srv.serve_forever, daemon=True).start()

def msg(uid, chat, text): updates.append({"update_id": uid, "message": {"chat": {"id": int(chat)}, "text": text}})

bot = tracker.TelegramBot("TOKEN", admin_id="999")
tracker.BOT = bot
bot.start()
msg(1, "111", "/start"); msg(2, "222", "/start"); msg(3, "444", "/start")
msg(4, "222", "/stop"); msg(5, "333", "/status"); msg(6, "111", "hello")
time.sleep(2.5)

print("subs:", sorted(bot.subs))
assert bot.subs == {"999", "111"}  # 444 dropped when welcome msg got 403
assert any(c == "111" and "Subscribed" in t for c, t in sent)
assert any(c == "222" and "stopped" in t for c, t in sent)
assert any(c == "333" and "First check" in t for c, t in sent)
assert sum(1 for c, t in sent if c == "999" and "New subscriber" in t) == 2

sent.clear()
cfg = json.load(open(tracker.CONFIG_PATH)); cfg["venues"] = {k: v for k, v in cfg["venues"].items()}
cfg["repeat_open_alert"] = 1
tracker.time.sleep  # noop
res = {"status": "ok", "date_has_shows": True, "venues": {"Prasads": {"Prasads: Large Screen":
       [{"time": "03:00 AM", "tag": "PCX", "status": "available"}]}}}
state = {}
tracker.diff_and_alert(cfg, state, "ET00439706", "20261217", res, first_run=True)
assert [c for c, _ in sent] == ["999"], sent          # first snapshot -> admin only
sent.clear()
res["venues"]["AMB Cinemas"] = {"AMB Cinemas: Gachibowli": [{"time": "12:01 AM", "tag": "", "status": ""}]}
tracker.diff_and_alert(cfg, state, "ET00439706", "20261217", res, first_run=False)
print("broadcast to:", sorted(c for c, _ in sent))
assert sorted(c for c, _ in sent) == ["111", "999"]
print("subs after 403:", sorted(bot.subs))
assert "444" not in bot.subs
assert json.load(open(tracker.SUBS_PATH)) == ["111", "999"]
print(sent[0][1])
print("\nBOT TESTS PASSED")
