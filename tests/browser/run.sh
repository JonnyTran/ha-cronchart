L=$(cd "$(dirname "$0")" && pwd); B=$(ls -d ~/.cache/ms-playwright/chromium_headless_shell-1234/*/*headless* | head -1)
python3 -I -m http.server 18977 --bind 127.0.0.1 --directory $L >/dev/null 2>&1 & S=$!; sleep 1
timeout 40 "$B" --headless --no-sandbox --disable-gpu --user-data-dir=$L/prof --window-size=920,2600 --timeout=15000 --virtual-time-budget=20000 --dump-dom http://127.0.0.1:18977/h/index.html 2>$L/err.txt | python3 -I -c 'import sys,re,html;t=sys.stdin.read();m=re.search("RESULT(.*?)END</pre>",t,re.S);print(html.unescape(m[1]) if m else t[-1500:])'
timeout 40 "$B" --headless --no-sandbox --disable-gpu --user-data-dir=$L/prof --window-size=920,2600 --virtual-time-budget=20000 --screenshot=$L/shot.png http://127.0.0.1:18977/h/index.html >/dev/null 2>&1
kill $S; ls -l $L/shot.png; grep -iE 'console|error' $L/err.txt | head -5
