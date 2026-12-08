import urllib.request
with urllib.request.urlopen('http://127.0.0.1:8099/health',timeout=5) as response:
    if response.status!=200:raise SystemExit(1)
