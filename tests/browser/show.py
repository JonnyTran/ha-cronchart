import sys,json
t=sys.stdin.read()
try: d=json.loads(t)
except Exception: print(t[:1500]); sys.exit()
for k,v in d["res"].items(): print(k,json.dumps(v,ensure_ascii=False)[:700])
print("ncalls",d["ncalls"]); [print(json.dumps(c)[:200]) for c in d["calls"]]; print("errs",d["errs"])
