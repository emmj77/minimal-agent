"""Seed agent.db.skills with the flattened skill catalog (100-150 short, concrete skills).

A skill is a short recipe a worker receives when a todo names its id: title, one-line
description, tags, and a body of real terminal moves. Rules (write zones, network, etc.)
live in the PROJECT, never here. Each body: the commands, a pitfall, a way to verify.

This module builds the full list, assigns stable ids, and writes agent.db.skills.
Run: python3 -m minimal_agent.seed_skills_v2
"""
from . import agentdb, skills


def S(title, desc, tags, body):
    return {"title": title, "description": desc, "tags": tags, "body": body.strip()}


# ── FILES & SHELL ────────────────────────────────────────────────────────────
FILES = [
    S("list-dir", "List a folder, named, with sizes.", "list,ls,folder,dir",
      """- ls -la DIR            # names, perms, sizes, hidden files
- ls -lh --sort=size DIR # biggest first
- tree -L 2 DIR          # nested view, 2 levels
Read the real output before acting. Never guess a path."""),
    S("find-files", "Find files by name or pattern.", "find,search,name,glob",
      """- find DIR -iname '*.png'        # case-insensitive
- find DIR -name '*.py' -mtime -7 # changed in last 7 days
- find DIR -type d -name node_modules -prune -o -type f -print
Report the exact paths found; never invent one."""),
    S("grep-content", "Search text inside files.", "grep,search,content,text",
      """- grep -rn 'pattern' DIR         # recursive, with line numbers
- rg 'pattern' DIR                # ripgrep, faster
- grep -rl 'pattern' DIR          # filenames only
Cite file:line. An unmatched search is reported as empty, not summarised."""),
    S("read-file", "Read a text file safely (head/tail/full).", "read,cat,file",
      """- cat FILE
- head -n 50 FILE ; tail -n 50 FILE
- wc -l FILE                      # size check first on big files
Never write a file you have not read."""),
    S("create-file", "Create a new text file with content.", "create,write,file,new",
      """- printf 'content\\n' > FILE      # new file, overwrites
- printf 'more\\n' >> FILE         # append
- : > FILE                        # truncate to empty (safe clear)
Prefer write-tool for multi-line. Confirm the file exists after."""),
    S("append-file", "Append lines to an existing file.", "append,write,log",
      """- printf 'line\\n' >> FILE
- tee -a FILE <<'EOF' ... EOF     # here-doc append
Check with tail FILE."""),
    S("copy-file", "Copy files or folders.", "copy,cp,duplicate",
      """- cp SRC DST
- cp -r SRC_DIR DST_DIR           # recurse
- cp -a SRC DST                   # keep perms and times
Verify with ls -la DST."""),
    S("move-file", "Move or rename a file/folder.", "move,mv,rename",
      """- mv OLD NEW
- mv SRC DIR/                    # into a dir
Nothing is deleted by mv. Verify with ls."""),
    S("trash-file", "Send a file to trash (never hard-delete).", "trash,remove,tidy,delete",
      """- gio trash -- PATH              # to the desktop trash, reversible
- gio trash -- *.tmp             # several
NEVER delete outright. Trash is the only removal allowed. Empty with: gio trash --empty"""),
    S("diff-files", "Compare two files.", "diff,compare,changes",
      """- diff -u A B
- diff -r DIR1 DIR2
Read the diff; report only real differences, line by line."""),
    S("make-dir", "Create a directory (only if the project allows it).", "mkdir,folder,create",
      """- mkdir -p DIR/SUB              # parents as needed
Blocked when the project sets create_folder:false — respect it, do not force."""),
    S("file-perms", "Change permissions or owner.", "chmod,chown,perms",
      """- chmod 644 FILE                # rw-r--r--
- chmod +x SCRIPT                # executable
- chown user:group FILE          # may need sudo (usually forbidden)
Report the new mode with ls -l."""),
    S("archive-zip", "Zip or unzip archives.", "zip,unzip,archive,tar",
      """- zip -r OUT.zip DIR
- unzip IN.zip -d DEST
- tar czf OUT.tar.gz DIR         # tar.gz
- tar xzf IN.tar.gz -C DEST
Verify the extraction listing."""),
    S("disk-usage", "Report disk usage; where the fat is.", "disk,du,space,df",
      """- df -h                          # per filesystem
- du -sh DIR/* | sort -h | tail  # biggest children
- du -h --max-depth=1 DIR | sort -h
Name what occupies, with its figure."""),
    S("symlink-warn", "Why to avoid symlinks here; use real copies.", "symlink,ln,copy",
      """This project forbids symlinks. Copy real files instead:
- cp SRC DST
- cp -r DIR DST
Never: ln -s. If a tool wants a link, copy the target."""),
    S("sort-uniq", "Sort and deduplicate text streams.", "sort,uniq,text",
      """- sort FILE | uniq
- sort -u FILE                   # unique sorted
- sort FILE | uniq -c | sort -nr # counts, most frequent first"""),
    S("count-lines", "Count lines, words, bytes.", "wc,count,lines",
      """- wc -l FILE   # lines
- wc -w FILE   # words
- wc -c FILE   # bytes
- find DIR -type f | wc -l  # file count"""),
    S("head-tail-live", "Follow a growing file (tail -f).", "tail,follow,log,live",
      """- tail -f FILE              # follow appended lines
- tail -n 100 -f FILE       # last 100 then follow
Stop with Ctrl-C; do not let it run in a blocking step."""),
    S("watch-command", "Re-run a command on an interval.", "watch,repeat,monitor",
      """- watch -n 2 'df -h'        # every 2s
- for i in 1 2 3; do CMD; sleep 1; done
Bounded loops only; never an unbounded sleep-and-poll."""),
    S("base64", "Encode/decode base64.", "base64,encode,decode",
      """- base64 FILE > OUT.b64
- base64 -d OUT.b64 > FILE
Confirm the decoded size with wc -c."""),
    S("checksum", "Compute file checksums.", "sha256,md5,checksum",
      """- sha256sum FILE
- md5sum FILE
Return the fingerprint so a download can be verified."""),
    S("sed-edit", "In-place text substitution.", "sed,replace,edit",
      """- sed -i 's/old/new/g' FILE         # replace all
- sed -i 's/old/new/g' *.txt
- sed -n '10,20p' FILE             # print a line range
Prefer the patch tool for code; sed for quick, verified swaps."""),
    S("awk-columns", "Extract columns from text.", "awk,columns,parse",
      """- awk '{print $1, $3}' FILE      # cols 1 and 3
- awk -F: '{print $1}' /etc/passwd
- awk '$3 > 100' FILE             # filter by number"""),
]

# ── GIT ──────────────────────────────────────────────────────────────────────
GIT = [
    S("git-status", "See the working tree state.", "git,status,state",
      """- git status
- git status -s                  # short
Read what is staged, modified, untracked before committing."""),
    S("git-diff", "Read changes (unstaged or staged).", "git,diff,changes",
      """- git diff                       # unstaged
- git diff --staged              # staged
- git diff HEAD~1 -- FILE
Commit only what was read and named."""),
    S("git-log", "Read history.", "git,log,history",
      """- git log --oneline -20
- git log --oneline --graph --all
- git log -p FILE                # with patch
Cite the commit hash."""),
    S("git-add-commit", "Stage and commit.", "git,commit,add",
      """- git add -A
- git add PATH
- git commit -m "type: message"
Frequent, small commits with clear messages."""),
    S("git-branch", "List, create, switch branches.", "git,branch,checkout",
      """- git branch -a
- git switch -c new-branch       # create+switch
- git switch main
Report the active branch with git branch --show-current."""),
    S("git-undo", "Safely undo changes.", "git,undo,restore,reset",
      """- git restore FILE              # discard unstaged changes
- git restore --staged FILE      # unstage
- git revert HASH               # undo a commit with a new commit
Never force-push or hard-reset shared branches."""),
    S("git-stash", "Stash and restore work in progress.", "git,stash",
      """- git stash
- git stash list
- git stash pop
Useful to switch context without committing half-work."""),
    S("git-remote-push", "Push to a remote.", "git,push,remote",
      """- git remote -v
- git push origin BRANCH
- git push -u origin BRANCH      # set upstream first time
Verify with git status (ahead/behind)."""),
    S("git-clone", "Clone a repository.", "git,clone,repo",
      """- git clone URL DIR
- git clone --depth 1 URL DIR    # shallow
Do not run arbitrary code from a clone; inspect first."""),
    S("git-blame", "Find who/when changed a line.", "git,blame,history",
      """- git blame FILE
- git blame -L 10,20 FILE        # a line range
Cite the commit and author."""),
]

# ── PROCESSES & SYSTEM ───────────────────────────────────────────────────────
SYS = [
    S("list-processes", "See running processes.", "ps,process,list,top",
      """- ps aux | grep NAME
- pgrep -af PATTERN
- top -b -n1 | head -20
Name the pid before acting on it."""),
    S("kill-process", "Stop a process by pid (never your own).", "kill,process,stop",
      """- kill PID                      # SIGTERM, clean
- kill -9 PID                   # only if it ignores SIGTERM
NEVER kill your own pid or its ancestors. Verify it is gone with ps -p PID."""),
    S("system-info", "Report OS, kernel, hardware.", "system,uname,info,hardware",
      """- uname -a
- lsb_release -a
- lscpu | head ; free -h ; nvidia-smi
Cite exact figures."""),
    S("memory-usage", "Report RAM usage.", "memory,ram,free",
      """- free -h
- cat /proc/meminfo | head
- ps aux --sort=-%mem | head
Name the top consumers."""),
    S("cpu-load", "Report CPU load.", "cpu,load,uptime",
      """- uptime                       # load averages
- mpstat -P ALL 1 3
- ps aux --sort=-%cpu | head
Compare load to core count (nproc)."""),
    S("service-status", "Check a systemd service.", "systemd,service,status",
      """- systemctl status NAME
- systemctl is-active NAME
- journalctl -u NAME -n 50 --no-pager
Do not start/stop services without explicit intent."""),
    S("port-check", "Check if a port is listening.", "port,netstat,listen",
      """- ss -ltnp | grep :PORT
- lsof -i :PORT
- nc -zv 127.0.0.1 PORT
Report open/closed with the owning pid."""),
    S("dmesg-errors", "Read recent kernel messages/errors.", "dmesg,kernel,error",
      """- dmesg | tail -50
- dmesg -l err
Cite the line and time; do not summarise an error not read."""),
    S("cron-list", "Inspect scheduled jobs.", "cron,schedule,timer",
      """- crontab -l
- ls /etc/cron.*
- systemctl list-timers
Read before editing any schedule."""),
    S("env-vars", "Inspect environment variables.", "env,variable,config",
      """- env | grep KEY
- printenv KEY
- echo $KEY
Never print secrets to a shared log."""),
]

# ── NETWORK & WEB ────────────────────────────────────────────────────────────
WEB = [
    S("curl-get", "Fetch a URL with curl.", "curl,http,get,download",
      """- curl -s URL
- curl -sL URL -o FILE          # follow redirects, save
- curl -s -I URL                # headers only
Read the status/body; do not trust a silent empty response."""),
    S("wget-download", "Download a file with wget.", "wget,download,http",
      """- wget -q URL -O FILE
- wget -c URL                   # resume
Verify size with ls -la and a checksum (sha256sum)."""),
    S("http-post", "POST data to an API.", "curl,post,api,json",
      """- curl -s -X POST URL -H 'Content-Type: application/json' -d '{"k":"v"}'
- curl -s -X POST URL --data-binary @body.json
Check the response body/status; report the real answer."""),
    S("web-search", "Search the web and open the best page.", "web,search,research",
      """- use the web_search tool for the query
- then open the 2-3 best results and read them
Answer citing the URL. Never summarise a page you did not read."""),
    S("web-extract", "Read one web page cleanly.", "web,extract,read,article",
      """- use the web_extract tool on the URL
- if it fails (JS/403), fall back to a browser fetch
Cite the URL and the section you used."""),
    S("api-ping", "Check a service is reachable.", "ping,health,api,check",
      """- curl -s -o /dev/null -w '%{http_code}' URL
- ping -c 3 HOST
Report the exact code / latency, not a guess."""),
    S("dns-lookup", "Resolve a hostname.", "dns,dig,resolve,host",
      """- dig +short HOST
- nslookup HOST
- getent hosts HOST
Cite the resolved address(es)."""),
    S("json-pretty", "Pretty-print / query JSON.", "json,jq,format",
      """- jq . FILE                     # pretty-print
- jq '.key.sub' FILE             # extract a path
- curl -s URL | jq .
Return the exact field asked, not the whole blob."""),
    S("scrape-text", "Extract text from an HTML page.", "html,scrape,text,parse",
      """- python3 -c "import sys,html,re; t=open('PAGE.html').read(); print(re.sub('<[^>]+>',' ',t))"
- lynx -dump PAGE.html         # if available
Keep it offline on a saved file; do not hammer a server."""),
    S("rate-limit-safe", "Fetch politely, avoid hammering.", "http,rate,polite,download",
      """- space requests: sleep 1 between calls
- one file at a time, valid name, checksum returned
Network is off unless the project enables it."""),
]

# ── CODE / DEV ───────────────────────────────────────────────────────────────
CODE = [
    S("search-code", "Search code by text or shape (ast-grep).", "code,search,ast,ripgrep",
      """- rg 'pattern' SRC/
- ast-grep -p 'func $F($$$) { $$$ }' SRC/   # by shape
Cite file:line. Never quote from memory."""),
    S("python-run", "Run a Python script or snippet.", "python,run,execute",
      """- python3 SCRIPT.py
- python3 -c 'print(1+1)'
- python3 -m MODULE
Check exit code and real output."""),
    S("python-venv", "Create/activate a virtualenv.", "python,venv,env,deps",
      """- python3 -m venv .venv
- source .venv/bin/activate
- pip install -r requirements.txt
Activate once per shell session."""),
    S("pip-install", "Install Python packages.", "pip,install,package",
      """- pip install PKG
- pip install -r requirements.txt
- pip freeze > requirements.txt
Prefer a venv; do not pollute the system python."""),
    S("pytest-run", "Run tests with pytest.", "test,pytest,verify",
      """- pytest
- pytest -q TESTS/
- pytest -k 'name' -x           # stop at first failure
Read the failing assertion; fix the cause, not the test."""),
    S("node-run", "Run a Node script.", "node,javascript,run,npm",
      """- node SCRIPT.js
- npm run SCRIPT
- npx TOOL
Check node --version compatibility first."""),
    S("compile-check", "Syntax-check a source file.", "compile,syntax,lint,check",
      """- python3 -m py_compile FILE.py
- node --check FILE.js
- gcc -fsyntax-only FILE.c
Do this before running anything large."""),
    S("ruff-lint", "Lint Python with ruff.", "lint,ruff,python,style",
      """- ruff check .
- ruff check --fix .
- ruff format .
Fix real issues; do not silence warnings blindly."""),
    S("git-tag-release", "Tag a release.", "git,tag,release,version",
      """- git tag -a v1.0.0 -m 'release'
- git push origin v1.0.0
Tag only a tested, committed state."""),
    S("run-make", "Run a Makefile target.", "make,build,target",
      """- make
- make target
- make -n target               # dry run first
Read what the target does before running a destructive one."""),
    S("docker-basic", "Basic Docker operations.", "docker,container,image",
      """- docker ps -a
- docker run IMAGE CMD
- docker logs CONT
- docker stop CONT
Name the container; never prune volumes blindly."""),
    S("ssh-connect", "Connect to a host over SSH.", "ssh,remote,connect",
      """- ssh user@host
- ssh -p PORT user@host
- ssh user@host 'CMD'          # one command
Only to hosts you are authorized to reach."""),
    S("rsync-copy", "Sync files to a remote/local path.", "rsync,sync,copy",
      """- rsync -av SRC/ DST/
- rsync -av --delete SRC/ DST/  # mirror (careful with --delete)
Dry-run with -n first on a delete-mode sync."""),
    S("format-json5", "Validate and format structured files.", "json,yaml,validate,format",
      """- python3 -m json.tool FILE.json
- yq . FILE.yaml
- yamllint FILE.yaml
Catch a syntax error before it breaks a loader."""),
    S("ast-grep-edit", "Structural code edit with ast-grep.", "ast-grep,edit,refactor",
      """- ast-grep --pattern 'OLD($$$)' --rewrite 'NEW($$$)' -l py SRC/
Do a dry run (no -U) first, read the diff, then apply."""),
    S("debug-print", "Add quick trace/debug output.", "debug,print,trace,log",
      """- printf 'DBG %s\\n' "$VAR" >&2
- python3 -c 'import pdb; ...'
Prefer stderr for traces; remove before committing."""),
]

# ── DOCUMENTS ────────────────────────────────────────────────────────────────
DOCS = [
    S("pdf-extract", "Extract text from a PDF.", "pdf,text,extract",
      """- pdftotext IN.pdf OUT.txt
- pdftotext -f 2 -l 5 IN.pdf -   # a page range to stdout
Cite the page an answer comes from.""" ),
    S("pdf-merge", "Merge or split PDFs.", "pdf,merge,split",
      """- pdfunite A.pdf B.pdf OUT.pdf
- pdfseparate IN.pdf page-%d.pdf
Verify the page count after (pdfinfo OUT.pdf)."""),
    S("docx-read", "Read a Word document.", "docx,word,read,office",
      """- pandoc IN.docx -t plain
- python3 -c "from docx import Document; ..."  # python-docx
Extract text faithfully; keep headings."""),
    S("office-to-pdf", "Convert office docs to PDF.", "office,convert,pdf,libreoffice",
      """- libreoffice --headless --convert-to pdf FILE
- soffice --headless --convert-to pdf FILE
Check the output file exists."""),
    S("markdown-render", "Render markdown to HTML/PDF.", "markdown,render,html,pdf",
      """- pandoc README.md -o README.html
- pandoc README.md -o README.pdf
Keep the source; render is a derived artifact."""),
    S("summarize-document", "Summarise a long document faithfully.", "summary,document,abstract",
      """- read the whole file first
- produce a short, faithful summary; no invented facts
- cite section headings you drew from"""),
    S("translate-document", "Translate a document faithfully.", "translate,language,document",
      """- read the source fully
- translate preserving structure and meaning
- write the translation to a new file; verify length is plausible"""),
    S("csv-inspect", "Inspect/convert CSV.", "csv,table,inspect",
      """- head -5 FILE.csv
- column -s, -t FILE.csv
- python3 -c "import csv; ..."
Name columns before acting on rows."""),
    S("xlsx-read", "Read an Excel workbook.", "xlsx,excel,spreadsheet",
      """- python3 -c "import openpyxl; wb=openpyxl.load_workbook('F.xlsx'); ..."
- in2csv F.xlsx > F.csv        # if available
Report the sheet and cells used."""),
]

# ── MEDIA / IMAGE / 3D (thin wrappers over the tools) ────────────────────────
MEDIA = [
    S("image-info", "Report an image's properties.", "image,info,metadata,png",
      """- identify IMG.png            # ImageMagick: size, format
- file IMG.jpg
- exiftool IMG.jpg
Report exact dimensions/format."""),
    S("image-resize", "Resize an image.", "image,resize,convert,thumbnail",
      """- convert IN.png -resize 50% OUT.png
- convert IN.png -resize 800x800\\> OUT.png
Look at the result before delivering."""),
    S("image-convert", "Convert image formats.", "image,convert,format,png,jpg",
      """- convert IN.png OUT.jpg
- convert IN.svg OUT.png -density 300
Check the output opens."""),
    S("image-crop", "Crop an image.", "image,crop,cut",
      """- convert IN.png -crop WxH+X+Y OUT.png
Verify the crop dimensions after."""),
    S("image-to-ascii", "Turn an image into ASCII art.", "ascii,image,art",
      """- jp2a --width=80 IN.jpg
- convert IN.png -resize 80x pbm:- | ...
Keep it small; ASCII for text contexts."""),
    S("analyze-image", "Analyse an image with vision.", "image,vision,analyze,see",
      """- use the vision tool on ONE image at a time
- describe what is actually seen, down to detail
In doubt, re-call ALONE (never grouped) and tie the answer to the filename."""),
    S("generate-image", "Generate an image with ComfyUI.", "image,generate,comfyui,draw",
      """- check the server: curl -s localhost:8188/system_stats
- call the comfyui generate tool with the prompt
- LOOK at the result before returning it"""),
    S("mesh-inspect", "Inspect a 3D mesh.", "3d,mesh,inspect,glb",
      """- use the mesh inspect tool (Blender backend)
- report vertices/tris/bounds
Measure before saying it holds."""),
    S("mesh-convert", "Convert a 3D mesh format.", "3d,mesh,convert,fbx,glb",
      """- use the mesh convert tool (glb<->fbx)
- verify the output file loads
Never claim success without opening it."""),
    S("audio-info", "Report audio file properties.", "audio,info,duration,wav",
      """- ffprobe FILE
- soxi FILE                   # sox
Report duration, sample rate, channels."""),
    S("audio-convert", "Convert audio format.", "audio,convert,format,ffmpeg",
      """- ffmpeg -i IN.wav OUT.mp3
- ffmpeg -i IN.ogg -ar 16000 OUT.wav
Verify duration is preserved."""),
    S("transcribe-audio", "Transcribe audio to text.", "audio,transcribe,stt,voice",
      """- use the transcription tool on the audio file
- write the transcript to a file
Keep timestamps if provided."""),
    S("voice-text", "Vocalise a text to a wav.", "voice,tts,audio,speak",
      """- use the text_to_speech tool
- name the output .wav explicitly
The reply stays the answer; the wav is the deliverable.audio"""),
]

# ── DATA / DB ────────────────────────────────────────────────────────────────
DATA = [
    S("sqlite-query", "Query a SQLite database.", "sqlite,db,query,sql",
      """- sqlite3 DB '.tables'
- sqlite3 DB 'SELECT * FROM t LIMIT 5;'
- sqlite3 -header -column DB 'SELECT ...'
Read the schema before writing."""),
    S("sqlite-schema", "Show a SQLite schema.", "sqlite,schema,ddl",
      """- sqlite3 DB '.schema'
- sqlite3 DB '.schema TABLE'
Name the table and columns you use."""),
    S("sqlite-insert", "Insert/update rows in SQLite.", "sqlite,insert,update,sql",
      """- sqlite3 DB "INSERT INTO t (a,b) VALUES (1,'x');"
- sqlite3 DB "UPDATE t SET a=2 WHERE id=1;"
Verify with a SELECT after."""),
    S("yaml-query", "Read a field from a YAML file.", "yaml,yq,query,config",
      """- yq '.key.sub' FILE.yaml
- yq -r '.list[]' FILE.yaml
Return the exact path queried, with its value."""),
    S("text-to-recs", "Turn text into structured records.", "text,parse,structure,data",
      """- read the source
- extract fields into a clean table (csv/json)
- verify counts match the source"""),
]

# ── MEMORY / NOTES / REPORT ──────────────────────────────────────────────────
MEM = [
    S("search-memory", "Search the memory / past sessions.", "memory,recall,search,session",
      """- use the session_search / memory tools
- cite the entry you relied on
Never invent a past fact."""),
    S("write-note", "Write a short note to a file.", "note,write,log,memory",
      """- printf 'note\\n' >> notes.md
- keep it one line per idea
Never annotate an obsolete note; replace it."""),
    S("report", "Write a final report of what was done.", "report,summary,final",
      """- state what was DONE, with the commands and their real output
- name what failed and why
- no narrative, no invented result"""),
    S("read-log", "Read a log and surface errors, in time order.", "log,error,read,debug",
      """- read_file the log
- grep -iE 'error|fail|exception' FILE | tail -50
- cite file:line with its time
Do not summarise an error you did not read."""),
    S("git-review", "Review a diff like a reviewer.", "review,diff,git,quality",
      """- git diff main...HEAD
- read each hunk; name the line that breaks
- comment only on real issues"""),
]


ALL = (FILES + GIT + SYS + WEB + CODE + DOCS + MEDIA + DATA + MEM)

# ── TEXT PROCESSING ──────────────────────────────────────────────────────────
TEXT = [
    S("replace-text", "Replace a string across files.", "replace,sed,text,edit",
      """- grep -rl 'OLD' DIR | xargs sed -i 's/OLD/NEW/g'
- read one changed file after to confirm
Prefer the patch tool for code; sed for bulk text."""),
    S("extract-lines", "Extract a line range or matching lines.", "extract,lines,sed,range",
      """- sed -n '10,20p' FILE
- grep 'pattern' FILE
- awk 'NR>=10 && NR<=20' FILE
Cite the line numbers."""),
    S("split-text", "Split a file into chunks.", "split,chunk,text",
      """- split -l 1000 FILE part_
- csplit FILE '/pattern/' '{*}'
Name the resulting parts."""),
    S("join-files", "Concatenate files in order.", "cat,join,concat",
      """- cat A B C > OUT
- cat DIR/*.txt > OUT
Verify the line count matches the sum."""),
    S("word-frequency", "Count word frequency.", "word,frequency,count,text",
      """- tr -s ' ' '\\n' < FILE | sort | uniq -c | sort -nr | head -20
Name the top terms with counts."""),
    S("clean-whitespace", "Trim trailing spaces / blank lines.", "whitespace,clean,trim",
      """- sed -i 's/[ \\t]*$//' FILE         # trailing spaces
- sed -i '/^$/d' FILE               # drop blank lines
Check wc -l before/after."""),
    S("csv-to-json", "Convert CSV to JSON.", "csv,json,convert",
      """- python3 -c "import csv,sys,json; r=list(csv.DictReader(open('F.csv'))); print(json.dumps(r,indent=2))"
- mlr --c2j cat F.csv    # if miller installed
Verify the record count."""),
    S("json-to-csv", "Convert JSON array to CSV.", "json,csv,convert",
      """- python3 -c "import json,csv,sys; d=json.load(open('F.json')); w=csv.DictWriter(sys.stdout,fieldnames=d[0]); w.writeheader(); w.writerows(d)"
Check the header matches fields."""),
    S("template-fill", "Fill a template with values.", "template,fill,replace,generate",
      """- envsubst < tpl.txt > out.txt        # $VAR substitution
- sed 's/{{name}}/VALUE/g' tpl > out
Confirm no unreplaced placeholder remains."""),
    S("base64-decode", "Decode base64 to a file.", "base64,decode,binary",
      """- base64 -d IN.b64 > OUT
- echo '...' | base64 -d > OUT
Check the decoded size / file type."""),
]

# ── SECURITY / SAFETY ────────────────────────────────────────────────────────
SAFE = [
    S("check-command", "Read a command before running it.", "safety,review,command",
      """- a destructive command (delete, overwrite, format) is read twice
- never run an unknown binary from a download
- prefer gio trash over any delete
When in doubt, stop and report the ambiguity."""),
    S("secret-scan", "Avoid leaking secrets.", "secret,security,pii,leak",
      """- grep -rniE 'api[_-]?key|password|token|secret' SRC/   # find hardcoded secrets
- never echo a secret to a shared log
Report WHERE a secret was found, never its value."""),
    S("network-guard", "Check network is allowed before fetching.", "network,guard,offline",
      """- if the project sets network:false, do NOT fetch
- use already-local files instead
Report that network is disabled instead of failing silently."""),
    S("sandbox-aware", "Respect landrun write zones.", "sandbox,landrun,write,zone",
      """- write ONLY inside the project's write_zones
- everything else is read-only; a write there is blocked by landrun
If a needed write is outside the zone, report it — do not bypass."""),
    S("no-symlink", "Copy instead of symlink.", "symlink,copy,safety",
      """- never create a symlink (ln -s forbidden here)
- copy real files: cp / cp -r
If a tool wants a link, copy the target instead."""),
    S("confirm-scope", "Confirm scope before a bulk action.", "scope,confirm,bulk,careful",
      """- list what a bulk command will touch FIRST (dry run / --dry-run / -n)
- read the list; only then run it for real
A total action is validated by a trash-move, never a hard delete."""),
]

# ── INHERITED LA WORKFLOWS (thin) ────────────────────────────────────────────
INHERITED = [
    S("krita-tools", "Find and call Krita tools (kritamcp).", "krita,drawing,paint,layer",
      """- check the server answers on 127.0.0.1:5678
- use krita_tools_find 'words' to discover the exact tool
- call it; LOOK at the canvas before claiming a result"""),
    S("blender-tools", "Find and call Blender tools (bpy).", "blender,3d,bpy",
      """- use blender_tools_find 'words' to discover the operator
- <=3 answers returns the full card; beyond, names then tool_show
- run ONE step; never bulk-load all tools"""),
    S("unity-tools", "Find and call Unity CLI tools.", "unity,editor,game",
      """- use the unity CLI to list editors/projects
- unity_tools_find '' everything lists by family
- the editor writes the project; the CLI drives it"""),
    S("manage-spec", "Form/update the loaded project's spec.", "spec,canon,project",
      """- load the spec: whole, a section, or a line range
- update 1-5 lines at a time, after a load
The spec lives with the project; the worker edits only its allowed zone."""),
    S("skill-workshop", "Inspect and edit the skill/table catalogs.", "skill,table,catalog,edit",
      """- list current skills/rows first (never guess an id)
- edit one field at a time; verify after
Ids are never renumbered; a row is edited in place."""),
    S("program-mgr", "Install / remove / open programs.", "install,remove,apt,program",
      """- apt list --installed | grep NAME
- sudo apt install PKG       # needs permission, usually forbidden
- xdg-open PATH             # open a file/app
A removal is named twice (name + confirm): that is the mark of intent."""),
    S("phone-tunnel", "Check the phone bridge (wireguard).", "tunnel,phone,wireguard,wg0",
      """- wg show wg0
- ip a show wg0
A route is proven by the FACT (handshake/route), never by the word 'up'."""),
    S("models-bench", "Ask several models the same question and compare.", "model,bench,compare",
      """- list the models first
- ask each the SAME question
- compare returned answers; report differences, not opinions"""),
]


ALL = (FILES + GIT + SYS + WEB + CODE + DOCS + MEDIA + DATA + MEM
       + TEXT + SAFE + INHERITED)


def run():
    rows = []
    for i, s in enumerate(ALL, start=1):
        rows.append((i, s["title"], s["description"], s["tags"], s["body"]))
    skills.seed(rows)
    return len(rows)


if __name__ == "__main__":
    print("seeded agent.db skills:", run())

