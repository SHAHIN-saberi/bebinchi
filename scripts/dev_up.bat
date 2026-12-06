@echo off
setlocal EnableDelayedExpansion
REM ---------------------------------------------------------------------------
REM  Guided first run for Windows (C-395-C-402, C-499).
REM
REM      scripts\dev_up.bat
REM
REM  The Windows counterpart of `scripts/dev_up.sh`. The shell version needs
REM  bash, `read -s`, and POSIX paths, none of which a stock Windows box has.
REM
REM  In order:
REM    1. refuses to run unless Docker Desktop is up;
REM    2. writes `.env` with fresh random secrets (never printed, never
REM       committed, access tightened) from `.env.example`;
REM    3. builds and starts the single container;
REM    4. waits for `/health/ready` for up to 180 s (C-450);
REM    5. optionally creates the first administrator - the email is read
REM       normally, the password with echo disabled, and both reach
REM       `bootstrap_admin` through stdin so neither appears in argv, `.env`, or
REM       a log (C-398);
REM    6. offers the data menu that fills the catalogue.
REM
REM  A rerun never overwrites an existing `.env`, and `bootstrap_admin` refuses
REM  when an administrator already exists (C-402).
REM
REM  Style note: the subroutines below communicate through *variables*, not
REM  through stdout. `for /f ... (`call :label`)` starts a fresh cmd that has no
REM  access to this file's labels, so capturing a subroutine's output that way
REM  silently returns nothing. Variables are shared because `call :label` runs
REM  in this same cmd process.
REM ---------------------------------------------------------------------------

REM `%~dp0` ends with a backslash and may contain `..`, so it is resolved once
REM through a real directory change. The change is *kept*: `docker compose`
REM reads `../..` relative paths out of the compose file, and the scripts assume
REM they are run from the repository root. Popping back here would leave every
REM later command running from wherever the operator opened the window.
set "ROOT=%~dp0.."
pushd "%ROOT%" >nul 2>&1
if errorlevel 1 (
  echo Could not enter the repository root.
  exit /b 1
)
set "ROOT=%CD%"
set "COMPOSE_FILE=%ROOT%\infra\compose\compose.yaml"
set "ENV_FILE=%ROOT%\.env"

if "%APP_PORT%"=="" set "APP_PORT=8000"
set "IN_CONTAINER_DATA=/var/lib/bbchi"
set "APP_SERVICE=app"
set "TEMPLATE=%ROOT%\.env.example"

call :main
set "EXITCODE=%ERRORLEVEL%"
popd >nul 2>&1
exit /b %EXITCODE%

REM ===========================================================================
REM  Output helpers
REM ===========================================================================

:say
echo.
echo %~1
exit /b 0

:warn
echo [warning] %~1 1>&2
exit /b 0

:die
echo [error] %~1 1>&2
exit /b 1

REM Run a command inside the container.
:in_container
docker compose -f "%COMPOSE_FILE%" exec -T %APP_SERVICE% %*
exit /b %ERRORLEVEL%

REM ===========================================================================
REM  Main
REM ===========================================================================

:main
where docker >nul 2>&1
if errorlevel 1 (
  call :die "docker is not installed or not on PATH. Install Docker Desktop and reopen this window."
  exit /b 1
)

REM `docker info` is the only reliable way to tell "installed" from "running";
REM a stopped Docker Desktop makes every later compose call hang for a minute
REM and then fail with a socket error that does not mention Docker Desktop.
docker info >nul 2>&1
if errorlevel 1 (
  call :die "Docker is installed but not running. Start Docker Desktop, wait for the whale to settle, then rerun."
  exit /b 1
)

docker compose version >nul 2>&1
if errorlevel 1 (
  call :die "The docker compose plugin is not available. Update Docker Desktop."
  exit /b 1
)

if exist "%ENV_FILE%" (
  call :say "Using the existing .env (not overwritten)."
) else (
  call :write_env
  if errorlevel 1 exit /b 1
)

call :say "Building and starting the container (the first build downloads images and compiles LightFM; expect several minutes)."
docker compose -f "%COMPOSE_FILE%" up -d --build
if errorlevel 1 (
  call :die "docker compose failed. Read the output above; the container did not start."
  exit /b 1
)

call :wait_ready
if errorlevel 1 exit /b 1

call :say "Ready: http://127.0.0.1:%APP_PORT%/"

call :ask_admin
call :run_menu

call :say "Open http://127.0.0.1:%APP_PORT%/ and sign in."
exit /b 0

REM ===========================================================================
REM  .env
REM ===========================================================================

:write_env
call :say "Creating .env with fresh secrets."
if not exist "%TEMPLATE%" (
  call :die ".env.example is missing; the checkout is incomplete."
  exit /b 1
)

REM PowerShell is present on every supported Windows, and Python is not on the
REM host at this point (it only exists inside the container). Base64 of random
REM bytes is URL-safe once the three padding characters are stripped, which
REM matters because both values end up unquoted in a dotenv line.
set "SECRET_KEY="
set "GRAPH_PASSWORD="
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "[Convert]::ToBase64String((1..50 ^| %%{Get-Random -Max 256})).Replace('+','').Replace('/','').Replace('=','')"`) do set "SECRET_KEY=%%S"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "[Convert]::ToBase64String((1..24 ^| %%{Get-Random -Max 256})).Replace('+','').Replace('/','').Replace('=','')"`) do set "GRAPH_PASSWORD=%%S"

if "!SECRET_KEY!"=="" (
  call :die "Could not generate a secret key; PowerShell returned nothing."
  exit /b 1
)
if "!GRAPH_PASSWORD!"=="" (
  call :die "Could not generate the graph password; PowerShell returned nothing."
  exit /b 1
)

REM Only the two required lines are rewritten; every other template line is
REM copied verbatim so a change in `.env.example` still reaches the operator.
REM
REM Two details that look cosmetic and are not:
REM  * the match uses `!LINE!` (delayed expansion, resolved when the line runs)
REM    rather than `%LINE%` (resolved when the block is parsed, which is before
REM    the first `set` inside it). `%LINE%` would compare the line read on the
REM    *previous* iteration and rewrite the wrong one. This relies on
REM    `setlocal EnableDelayedExpansion` at the top of the file;
REM  * the write is `echo(!LINE!` behind a redirect inside an `if`, because a
REM    template line containing `&`, `|`, `<` or `>` is re-parsed by cmd and
REM    either truncates the file or runs part of it. `echo(` rather than
REM    `echo ` also keeps a blank template line blank instead of writing
REM    "ECHO is on.".
REM
REM The replacement values are assigned before the loop so that the only `set`
REM inside it is `LINE`, which keeps the delayed-expansion reasoning above to a
REM single variable.
set "ENV_LINE_SECRET=BBCHI_SECRET_KEY=!SECRET_KEY!"
set "ENV_LINE_GRAPH=BBCHI_NEO4J_PASSWORD=!GRAPH_PASSWORD!"
break > "%ENV_FILE%.tmp"
for /f "usebackq delims=" %%L in ("%TEMPLATE%") do call :write_env_line "%%L"
set "ENV_LINE_SECRET="
set "ENV_LINE_GRAPH="
move /y "%ENV_FILE%.tmp" "%ENV_FILE%" >nul
if errorlevel 1 (
  call :die "Could not replace .env; close any program that has it open."
  exit /b 1
)
if not exist "%ENV_FILE%" (
  call :die "Could not write .env."
  exit /b 1
)

REM `.env` holds two live credentials. A plain copy inherits the parent
REM folder's ACL, which on Windows commonly means every local account can read
REM it. Restrict it to the current user.
icacls "%ENV_FILE%" /inheritance:r /grant:r "%USERNAME%:F" >nul 2>&1
if errorlevel 1 call :warn "Could not tighten .env permissions. It is git-ignored, but check who can read it."

call :say ".env written."
exit /b 0

REM One template line into `.env`, with the two required keys substituted.
REM
REM Split out of `write_env` for two reasons: a `for /f` body cannot contain a
REM `goto`, and keeping the per-line logic in a small subroutine is what makes
REM the delayed-expansion rule in the header checkable by eye.
REM %1 = the raw line, already stripped of its line ending by `for /f`.
REM
REM The caller wraps it in quotes and `%~1` removes exactly that one pair, so a
REM template line that itself contains `"` still arrives intact. `.env.example`
REM has none today; the point is that adding one must not corrupt the file.
:write_env_line
set "LINE=%~1"
if "!LINE:~0,17!"=="BBCHI_SECRET_KEY=" set "LINE=!ENV_LINE_SECRET!"
if "!LINE:~0,20!"=="BBCHI_NEO4J_PASSWORD=" set "LINE=!ENV_LINE_GRAPH!"
REM `echo(` rather than `echo ` so a blank template line stays blank instead of
REM becoming "ECHO is on.". The redirect sits outside the `if` because cmd
REM parses the whole line before branching, and an empty `!LINE!` would make
REM `echo ` a bare `echo`, which is harmless but noisy in the file.
if "!LINE!"=="" goto write_env_blank
>>"%ENV_FILE%.tmp" echo(!LINE!
exit /b 0
:write_env_blank
>>"%ENV_FILE%.tmp" echo.
exit /b 0

REM ===========================================================================
REM  Readiness
REM ===========================================================================

:wait_ready
call :say "Waiting for /health/ready (up to 180 s)."
set /a WAITED=0
:wait_loop
if !WAITED! geq 180 goto wait_failed

REM `curl.exe` ships with Windows 10 1803 and later. `findstr` rather than a
REM `for /f` capture, because the body is JSON with characters cmd would treat
REM as operators.
REM No `if ( ... goto ... )` here: jumping out of a parenthesised block skips
REM the block's closing paren, and cmd then mis-parses the rest of the file.
REM The condition is inverted onto two flat lines instead.
curl -fsS "http://127.0.0.1:%APP_PORT%/health/ready" > "%TEMP%\bbchi_health.txt" 2>nul
if errorlevel 1 goto wait_retry
findstr /C:"ready" "%TEMP%\bbchi_health.txt" >nul 2>&1
if not errorlevel 1 goto wait_ok
:wait_retry
timeout /t 2 /nobreak >nul
set /a WAITED+=2
goto wait_loop

:wait_ok
del "%TEMP%\bbchi_health.txt" >nul 2>&1
exit /b 0

:wait_failed
del "%TEMP%\bbchi_health.txt" >nul 2>&1
call :warn "The service did not become ready in 180 s. Last container logs:"
docker compose -f "%COMPOSE_FILE%" logs --tail 40 %APP_SERVICE%
call :die "Startup failed. Fix the cause above and rerun this script."
exit /b 1

REM ===========================================================================
REM  First administrator (C-395-C-402)
REM ===========================================================================

:ask_admin
call :say "Create the first application administrator now?"
set "ANSWER="
set /p "ANSWER=[y/N] "
if /i not "!ANSWER!"=="y" (
  call :say "Skipped. Rerun this script later to create it."
  exit /b 0
)

set "ADMIN_EMAIL="
set /p "ADMIN_EMAIL=Initial administrator email: "
if "!ADMIN_EMAIL!"=="" (
  call :warn "No email was entered; nothing was created."
  exit /b 0
)

call :read_secret "Password (not echoed, at least 10 characters): "
set "ADMIN_PASSWORD=!SECRET_VALUE!"
if "!ADMIN_PASSWORD!"=="" (
  call :warn "No password was read; nothing was created."
  exit /b 0
)

REM Both values travel on stdin, one per line, exactly as the shell wizard does
REM it, so neither appears in the process table or in a log.
REM
REM They are staged through a file because `echo %PASSWORD%` re-parses the value
REM as command syntax: a password containing `&`, `|`, `<`, `>` or `^` would
REM either break the command or execute part of itself. PowerShell receives
REM both values in the environment (not on its command line) and writes the
REM bytes without a parser in between.
set "BBCHI_ADMIN_EMAIL=!ADMIN_EMAIL!"
set "BBCHI_ADMIN_PASSWORD=!ADMIN_PASSWORD!"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $lines=@($env:BBCHI_ADMIN_EMAIL,$env:BBCHI_ADMIN_PASSWORD); [IO.File]::WriteAllLines((Join-Path $env:TEMP 'bbchi_admin.txt'), $lines, (New-Object Text.UTF8Encoding $false))"
set "ADMIN_RESULT=!ERRORLEVEL!"
set "BBCHI_ADMIN_EMAIL="
set "BBCHI_ADMIN_PASSWORD="
if not "!ADMIN_RESULT!"=="0" (
  set "ADMIN_PASSWORD="
  call :warn "Could not stage the credentials for the container (exit !ADMIN_RESULT!)."
  exit /b 0
)

docker compose -f "%COMPOSE_FILE%" exec -T %APP_SERVICE% python apps/api/manage.py bootstrap_admin < "%TEMP%\bbchi_admin.txt"
set "ADMIN_RESULT=!ERRORLEVEL!"

REM The staging file is deleted whatever happened: it holds a live password.
REM `powershell -NoProfile -Command "Remove-Item ..."` is used instead of `del`
REM because `del` leaves the bytes recoverable from the file system's free
REM space for a while, and the overwrite below costs one process.
powershell -NoProfile -Command "$p=Join-Path $env:TEMP 'bbchi_admin.txt'; if (Test-Path $p) { $len=(Get-Item $p).Length; [IO.File]::WriteAllBytes($p, (New-Object byte[] $len)); Remove-Item $p -Force }" >nul 2>&1

set "ADMIN_PASSWORD="
set "BBCHI_ADMIN_PASSWORD="
if not "!ADMIN_RESULT!"=="0" (
  call :warn "bootstrap_admin failed (exit !ADMIN_RESULT!). The app is running; rerun this script to try again."
)
exit /b 0

REM Read a value without showing it. %1 = prompt.
REM Sets SECRET_VALUE in the caller's environment.
REM
REM Batch has no `read -s`. `Read-Host -AsSecureString` is the only built-in way
REM to suppress the echo, and its result is a SecureString that has to be
REM unwrapped. The unwrapped value is handed over through a per-process
REM environment variable rather than the command line, and the variable is
REM cleared immediately after use. A temp file is not used here because the
REM value would sit on disk for the lifetime of the next command.
:read_secret
set "SECRET_VALUE="
set "BBCHI_SECRET_READ="
set "BBCHI_SECRET_PROMPT=%~1"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "$s=Read-Host -AsSecureString $env:BBCHI_SECRET_PROMPT; [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))"`) do set "SECRET_VALUE=%%S"
set "BBCHI_SECRET_PROMPT="
if "!SECRET_VALUE!"=="" exit /b 1
exit /b 0

REM ===========================================================================
REM  Container file transfer
REM
REM  Everything below runs *inside* the container, where Neo4j and the pinned
REM  LightFM build are. The image has no `data\` or `datasets\` (they are
REM  git-ignored), so a host file the operator names is copied in and every
REM  output is copied back before the step returns. Nothing is left behind only
REM  in a container layer.
REM
REM  Subroutines set variables instead of echoing, because `for /f` cannot
REM  capture a label from this file (see the header).
REM ===========================================================================

REM %1 = host path, %2 = name in the container. Sets PUSHED_PATH.
:push_in
set "PUSHED_PATH="
if not exist "%~1" (
  call :warn "Not found: %~1"
  exit /b 1
)
docker compose -f "%COMPOSE_FILE%" exec -T %APP_SERVICE% mkdir -p "%IN_CONTAINER_DATA%/incoming" >nul 2>&1
docker compose -f "%COMPOSE_FILE%" cp "%~1" "%APP_SERVICE%:%IN_CONTAINER_DATA%/incoming/%~2" >nul 2>&1
if errorlevel 1 (
  call :warn "Could not copy %~1 into the container."
  exit /b 1
)
set "PUSHED_PATH=%IN_CONTAINER_DATA%/incoming/%~2"
exit /b 0

REM %1 = container path, %2 = host path.
:pull_out
if exist "%~2\" rmdir /s /q "%~2" >nul 2>&1
if exist "%~2" del /q "%~2" >nul 2>&1
docker compose -f "%COMPOSE_FILE%" cp "%APP_SERVICE%:%~1" "%~2" >nul 2>&1
if errorlevel 1 call :warn "Could not copy back %~1 (it may not have been written)."
exit /b 0

REM %1 = prompt, %2 = default (may be empty). Sets ASKED_PATH.
:ask_path
set "ASKED_PATH="
if "%~2"=="" (
  set /p "ASKED_PATH=%~1: "
) else (
  set /p "ASKED_PATH=%~1 [%~2]: "
)
if "!ASKED_PATH!"=="" set "ASKED_PATH=%~2"
exit /b 0

REM %1 = path. Sets DEFAULT_PATH only when the file is really there: a default
REM that is already known to be absent produces a file-not-found that reads as
REM a bug rather than as "run the collect step first".
:default_if_exists
set "DEFAULT_PATH="
if exist "%~1" set "DEFAULT_PATH=%~1"
exit /b 0

:step_wikidata
call :say "Collecting the Wikidata seed."
call :say "  Writes %IN_CONTAINER_DATA%/datasets/raw/wikidata/ (capped pilot sample, CC0)."
call :say "  This talks to query.wikidata.org and takes a few minutes."
call :in_container python google_drive/collect_wikidata_seed.py
if errorlevel 1 (
  call :die "The collector failed. Check that Docker has network access and rerun."
  exit /b 1
)
call :pull_out "%IN_CONTAINER_DATA%/datasets/raw/wikidata" "%ROOT%\datasets\raw\wikidata"
call :say "Seed copied to %ROOT%\datasets\raw\wikidata\"
exit /b 0

:step_import
call :say "Importing the seed into catalogue.json."

call :default_if_exists "%ROOT%\datasets\raw\wikidata\catalog_seed.csv"
set "IMPORT_DEFAULT=!DEFAULT_PATH!"
call :ask_path "Seed CSV" "!IMPORT_DEFAULT!"
set "SEED=!ASKED_PATH!"
if "!SEED!"=="" (
  call :die "A seed CSV is required. Run the collect step (option 1) first."
  exit /b 1
)

call :default_if_exists "%ROOT%\datasets\raw\wikidata\entity_labels.csv"
set "LABEL_DEFAULT=!DEFAULT_PATH!"
call :ask_path "Entity-labels CSV (blank to skip)" "!LABEL_DEFAULT!"
set "LABELS=!ASKED_PATH!"

call :push_in "!SEED!" catalog_seed.csv
if errorlevel 1 exit /b 1
set "SEED_IN=!PUSHED_PATH!"

set "LABELS_ARG="
if not "!LABELS!"=="" (
  call :push_in "!LABELS!" entity_labels.csv
  if errorlevel 1 exit /b 1
  set "LABELS_ARG=--labels !PUSHED_PATH!"
) else (
  call :warn "No labels file; QIDs carry the genres and unnamed values go to review."
)

call :in_container python scripts/import_catalogue.py --seed "!SEED_IN!" !LABELS_ARG! --out "%IN_CONTAINER_DATA%/data/derived/catalogue.json"
if errorlevel 1 (
  call :die "Import failed."
  exit /b 1
)
call :pull_out "%IN_CONTAINER_DATA%/data/derived" "%ROOT%\data\derived"
call :pull_out "%IN_CONTAINER_DATA%/data/review" "%ROOT%\data\review"
call :say "catalogue.json -> %ROOT%\data\derived\"
call :say "Review file -> %ROOT%\data\review\ (values the taxonomy does not approve yet)."
exit /b 0

:step_load
call :say "Loading catalogue.json into the graph."
call :default_if_exists "%ROOT%\data\derived\catalogue.json"
set "LOAD_DEFAULT=!DEFAULT_PATH!"
call :ask_path "catalogue.json" "!LOAD_DEFAULT!"
set "CATALOGUE=!ASKED_PATH!"
if "!CATALOGUE!"=="" (
  call :die "A catalogue is required. Run the import step (option 2) first."
  exit /b 1
)
call :push_in "!CATALOGUE!" catalogue.json
if errorlevel 1 exit /b 1
call :in_container python scripts/load_catalogue.py --catalogue "!PUSHED_PATH!"
if errorlevel 1 (
  call :die "The load failed; nothing was written."
  exit /b 1
)
call :say "Titles are now readable through the same query the API uses."
exit /b 0

:step_train
call :say "Training the models."
call :default_if_exists "%ROOT%\data\raw\ml-25m\ratings.csv"
set "RATINGS_DEFAULT=!DEFAULT_PATH!"
call :ask_path "MovieLens ratings.csv (blank to skip)" "!RATINGS_DEFAULT!"
set "RATINGS=!ASKED_PATH!"
if "!RATINGS!"=="" (
  call :warn "No ratings.csv, so there is nothing to train on. Skipping the trainers."
  exit /b 0
)

if not exist "%ROOT%\data\derived\catalogue.json" (
  call :die "Run the import step first: there is no catalogue to train against."
  exit /b 1
)

call :push_in "!RATINGS!" ratings.csv
if errorlevel 1 exit /b 1
set "RATINGS_IN=!PUSHED_PATH!"

REM The catalogue has to be inside the container too, and a previous import
REM already pulled it back to the host, so it is re-pushed rather than assumed.
call :push_in "%ROOT%\data\derived\catalogue.json" catalogue.json
if errorlevel 1 exit /b 1
set "CAT_IN=!PUSHED_PATH!"

call :in_container python scripts/prepare_movielens.py --ratings "!RATINGS_IN!" --out "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 (
  call :die "Preparation failed."
  exit /b 1
)
call :pull_out "%IN_CONTAINER_DATA%/data/raw/interactions.csv" "%ROOT%\data\raw\interactions.csv"

call :in_container python scripts/build_models.py --catalogue "!CAT_IN!"
if errorlevel 1 (
  call :die "Build failed."
  exit /b 1
)
call :in_container python scripts/train_stage1.py --interactions "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 (
  call :die "Stage 1 failed."
  exit /b 1
)
call :in_container python scripts/train_stage2.py --interactions "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 (
  call :die "Stage 2 failed."
  exit /b 1
)
call :in_container python scripts/build_models.py --check
call :say "Trained. models\ is a named volume, so it survives a rebuild of the image."
exit /b 0

:run_menu
call :say "What would you like to do?"
echo   1^) Collect the Wikidata seed           ^(needs internet^)
echo   2^) Import the seed into catalogue.json  ^(writes data\review\^)
echo   3^) Load catalogue.json into the graph   ^(required before the app shows titles^)
echo   4^) Train the models                    ^(needs MovieLens ratings.csv^)
echo   5^) All of the above, in order
echo   6^) Nothing - just finish setup
set "CHOICE="
set /p "CHOICE=Choice [6]: "
if "!CHOICE!"=="" set "CHOICE=6"

if "!CHOICE!"=="1" (
  call :step_wikidata
  exit /b 0
)
if "!CHOICE!"=="2" (
  call :step_import
  exit /b 0
)
if "!CHOICE!"=="3" (
  call :step_load
  exit /b 0
)
if "!CHOICE!"=="4" (
  call :step_train
  exit /b 0
)
if "!CHOICE!"=="5" (
  call :step_wikidata
  if errorlevel 1 exit /b 1
  call :step_import
  if errorlevel 1 exit /b 1
  call :step_load
  if errorlevel 1 exit /b 1
  call :step_train
  if errorlevel 1 exit /b 1
  exit /b 0
)
if "!CHOICE!"=="6" (
  call :say "Nothing else to do."
  exit /b 0
)
call :warn "Not a menu option; nothing was run."
exit /b 0
