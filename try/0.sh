cat > /tmp/p.py <<'E'
p='server/test_page.py'; s=open(p,encoding='utf-8').read()
a='            "slow": lambda: '; assert s.count(a)==1
s=s.replace(a,'            "pace": lambda: pace(page, api, load, base, model.parent),\n'+a)
b='def slow(page, api, load, base, folder, errors):\n'; assert s.count(b)==1
s=s.replace(b,'''def pace(page, api, load, base, folder):
    import os, shutil
    model = folder / "pace.py"
    page.context.add_cookies([{"name": "cad-making", "value": "on", "url": base}])
    page.add_init_script("window.links = 0; for (const c of [WebGL2RenderingContext]) { const was = c.prototype.linkProgram; c.prototype.linkProgram = function (...a) { window.links++; return was.apply(this, a); }; }")
    model.write_text("from build123d import *\\nseed = Pos(0, 0, -200) * Box(5, 5, 5)\\nseed.label = 'seed'\\nshow(seed)\\n", "utf-8")
    assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
    load("light")
    page.evaluate("import('/static/store.js').then(m => { window.app = m.app; })")
    wait_until(page, "window.app?.viewer.model")
    page.wait_for_timeout(3000)
    import collections
    w = int(os.environ.get("PACE_W", "0"))
    if w: page.set_viewport_size({"width": w, "height": w * 3 // 4})
    page.on("console", lambda m: print("CONSOLE", m.text[:1500], flush=True) if "cad-making" in m.text else None)
    cdp = page.context.new_cdp_session(page); cdp.send("Profiler.enable"); cdp.send("Profiler.setSamplingInterval", {"interval": 500})
    for turn in (1, 2):
        text = Path("examples/gearbox.py").read_text("utf-8")
        page.evaluate("() => { window.at = []; window.links = 0; window.go = true; const f = t => { at.push([t, !!app.viewer.staged()]); if (go) requestAnimationFrame(f); }; f(performance.now()); }")
        cdp.send("Profiler.start"); t0 = page.evaluate("performance.now()")
        model.write_text(text, "utf-8")
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
        shown = api("state")["build"]["shown"]
        wait_until(page, f"app.viewer.model?.id === {shown} && !app.viewer.staged()", 180)
        at, links = page.evaluate("[(window.go = false, window.at), window.links]")
        prof = cdp.send("Profiler.stop")["profile"]; t1 = page.evaluate("performance.now()")
        nodes = {n["id"]: n for n in prof["nodes"]}; up = {c: n["id"] for n in prof["nodes"] for c in n.get("children", [])}
        name = lambda i: f"{nodes[i]['callFrame']['functionName'] or '(anonymous)'}:{nodes[i]['callFrame']['url'].split('/')[-1][:20]}:{nodes[i]['callFrame']['lineNumber'] + 1}"
        big = [(a[0], b[0]) for a, b in zip(at, at[1:]) if a[1] and b[1] and b[0] - a[0] > 200]
        own, all_, t = collections.Counter(), collections.Counter(), prof["startTime"]
        for n, d in zip(prof["samples"], prof["timeDeltas"]):
            t += d; ms = t0 + (t - prof["startTime"]) / 1000
            if not any(a <= ms <= b for a, b in big): continue
            own[name(n)] += d / 1000; seen = set()
            while n: seen.add(name(n)); n = up.get(n)
            for x in seen: all_[x] += d / 1000
        print(f"STOPS turn {turn} n {len(big)} ms {[round(b - a) for a, b in big][:20]}", flush=True)
        print("OWN", [(k, round(v)) for k, v in own.most_common(18)], flush=True)
        print("ALL", [(k, round(v)) for k, v in all_.most_common(45)], flush=True)
        gaps = [b[0] - a[0] for a, b in zip(at, at[1:]) if a[1] and b[1]]
        stops = [g for g in gaps if g > 250]
        print(f"PACE turn {turn} parts {page.evaluate('app.viewer.model.parts.length')} played {sum(gaps)/1000:.1f} s frames {len(gaps)} median {sorted(gaps)[len(gaps)//2]:.0f} ms longest {max(gaps):.0f} ms over250 {len(stops)} sum {sum(stops)/1000:.1f} s links {links}", flush=True)
        model.write_text("from build123d import *\\nseed = Pos(0, 0, -200) * Box(5, 5, 5)\\nseed.label = 'seed'\\nshow(seed)\\n", "utf-8")
        assert api("open", {"path": str(model), "wait": 240})["build"]["status"] == "ok"
        page.wait_for_timeout(4000)


'''+b)
open(p,'w',encoding='utf-8').write(s)
E
python3 /tmp/p.py
for w in 320 1280; do echo "WIDTH $w"; PACE_W=$w timeout 600 uv run --no-project --python ">=3.12,<3.15" --with playwright python server/test_page.py pace > /tmp/o.txt 2>&1 || tail -15 /tmp/o.txt; grep -E "PACE|STOPS|OWN|ALL|CONSOLE" /tmp/o.txt; done; true
