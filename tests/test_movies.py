import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DATA_DIR"] = tempfile.mkdtemp()
import tracker
from playwright.sync_api import sync_playwright

def card(slug, et, title):
    return (f'<a href="/movies/hyderabad/{slug}/{et}"><div>UA</div><div>{title}</div>'
            f'<div>8.1/10 12K votes</div></a>')
d = Path(tempfile.mkdtemp()); 
def write(cards): (d/"list.html").write_text("<html><body>"+"".join(cards)+"</body></html>")
base = [card("avengers-doomsday","ET00439706","Avengers: Doomsday"), card("dune-part-three","ET00111111","Dune: Part Three")]
write(base)
alerts = []
tracker.send_alert = lambda cfg, text, urgent=False, **kw: alerts.append(text)
cfg = {"city": "hyderabad"}
with sync_playwright() as pw:
    b = pw.chromium.launch(headless=True, **({"executable_path": os.environ["CHROME_PATH"]} if os.environ.get("CHROME_PATH") else {}))
    p = b.new_page()
    real_goto = p.goto
    p.goto = lambda url, **kw: real_goto(f"file://{d}/list.html", **kw)
    state = {}
    tracker.check_new_movies(p, cfg, state, first_run=True)
    assert not alerts and len(state["movies"]) == 2
    tracker.check_new_movies(p, cfg, state, first_run=False)
    assert not alerts, "no change -> no alert"
    write(base + [card("toy-story-6","ET00222222","Toy Story 6")])
    tracker.check_new_movies(p, cfg, state, first_run=False)
    print(alerts)
    assert len(alerts) == 1 and "Toy Story 6" in alerts[0] and "ET00222222" in alerts[0]
    tracker.check_new_movies(p, cfg, state, first_run=False)
    assert len(alerts) == 1, "no repeat"
    b.close()
print("MOVIE TESTS PASSED")
