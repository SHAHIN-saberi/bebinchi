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
REM    2. writes `.env` with fresh random secrets from `.env.example`;
REM    3. builds and starts the single container;
REM    4. waits for `/health/ready` for up to 180 s (C-450);
REM    5. optionally creates the first administrator, with both the email and
REM       the password reaching `bootstrap_admin` through stdin (C-398);
REM    6. offers the data menu that fills the catalogue.
REM
REM  A rerun never overwrites an existing `.env`, and `bootstrap_admin` refuses
REM  when an administrator already exists (C-402).
REM
REM  ---------------------------------------------------------------------------
REM  Why this file avoids multi-line `( ... )` blocks
REM
REM  The first version used them everywhere, the way normal batch code does. It
REM  closed instantly on a real Windows machine. A `.bat` launched by
REM  double-click has no pause, so a syntax error flashes a window and is gone
REM  before anyone can read it.
REM
REM  The failures were all of one kind: inside a block, a `)` inside a quoted
REM  string or a `!VAR!` next to one is resolved by counting parens before the
REM  quotes are honoured, and the block ends early. Everything after it is then
REM  parsed as a top-level command and the script dies on a line that looks
REM  fine on its own.
REM
REM  So: no multi-line blocks. Control flow is `if ... goto label` on a single
REM  statement, subroutines are labels, and every message is written without a
REM  parenthesis in it.
REM ---------------------------------------------------------------------------

REM ---------------------------------------------------------------------------
REM  Re-launch in a console that stays open
REM
REM  This is the answer to "I double-clicked it and the window vanished". A
REM  `.bat` started that way runs in a console that closes the moment the script
REM  ends, so a failure message is gone before it can be read -- and if the
REM  failure is a *parse* error, no line of this file runs at all, so no `pause`
REM  at the bottom can rescue it.
REM
REM  The only mechanism that survives a parse error is a child console:
REM  `cmd /k` keeps the window after the child exits, whatever the exit code.
REM  The wrapper below is deliberately trivial -- four statements, no
REM  parentheses, no variables -- because it is the one part that cannot be
REM  allowed to fail.
REM
REM  Running from an existing terminal passes `--inner` on the command line, so
REM  that window is reused and nothing is spawned.
REM ---------------------------------------------------------------------------
if "%~1"=="--inner" goto inner
start "bbchi setup" /d "%~dp0" cmd /k ""%~f0" --inner"
exit /b 0

:inner
set "ROOT=%~dp0.."
pushd "%ROOT%" >nul 2>&1
if errorlevel 1 goto no_root
set "ROOT=%CD%"

REM A transcript of what this run did, kept next to the repository rather than
REM in %TEMP%, because the useful case is "it failed and I cannot copy the
REM window". Every step appends to it, and the failure handlers print its path.
REM It holds no secret: the password never enters a command line or a variable
REM that gets logged, only the staging file, which is overwritten and deleted.
set "LOG_FILE=%ROOT%\setup-log.txt"
echo. >> "%LOG_FILE%"
echo ======================================== >> "%LOG_FILE%"
echo Started %DATE% %TIME% >> "%LOG_FILE%"
echo ======================================== >> "%LOG_FILE%"
set "COMPOSE_FILE=%ROOT%\infra\compose\compose.yaml"
set "COMPOSE_REGISTRY=%ROOT%\infra\compose\compose.registry.yaml"
set COMPOSE_ARGS=-f "%COMPOSE_FILE%"
set "ENV_FILE=%ROOT%\.env"
set "TEMPLATE=%ROOT%\.env.example"
set "IN_CONTAINER_DATA=/var/lib/bbchi"
set "APP_SERVICE=app"
if "%APP_PORT%"=="" set "APP_PORT=8000"

call :main
set "EXITCODE=%ERRORLEVEL%"
popd >nul 2>&1
exit /b %EXITCODE%

:no_root
echo [error] Could not enter the repository root.
echo         Run this file from inside the bebinchi folder.
pause
exit /b 1

REM ===========================================================================
REM  Output
REM ===========================================================================

:say
echo.
echo %~1
exit /b 0

:warn
echo [warning] %~1
echo [warning] %~1 >> "%LOG_FILE%"
exit /b 0

:die
echo [error] %~1
echo [error] %~1 >> "%LOG_FILE%"
exit /b 1

REM Single-line block form, used where one statement has to follow a test.
:run_container
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% %*
exit /b %ERRORLEVEL%

REM ===========================================================================
REM  Main
REM ===========================================================================

:main
where docker >nul 2>&1
if errorlevel 1 goto no_docker

REM `docker info` is the only reliable way to tell "installed" from "running".
REM A stopped Docker Desktop makes every later compose call hang for about a
REM minute and then fail with a socket error that never mentions Docker.
docker info >nul 2>&1
if errorlevel 1 goto docker_stopped

docker compose version >nul 2>&1
if errorlevel 1 goto no_compose

call :check_registry
if "!REGISTRY_OK!"=="0" call :registry_warning

if exist "%ENV_FILE%" goto env_exists
call :write_env
if errorlevel 1 exit /b 1
goto env_ready

:env_exists
call :say "Using the existing .env, not overwritten."

:env_ready
call :say "Building and starting the container."
call :say "The first build downloads images and compiles LightFM. Expect several minutes."
docker compose !COMPOSE_ARGS! up -d --build
if errorlevel 1 goto compose_failed

call :wait_ready
if errorlevel 1 exit /b 1

call :say "Ready: http://127.0.0.1:%APP_PORT%/"
call :ask_admin
call :run_menu
call :say "Open http://127.0.0.1:%APP_PORT%/ and sign in."
exit /b 0

:no_docker
call :die "docker is not installed or not on PATH."
call :say "Install Docker Desktop, reopen this window, and run this file again."
pause
exit /b 1

:docker_stopped
call :die "Docker is installed but not running."
call :say "Start Docker Desktop, wait for the whale to stop animating, and run this file again."
pause
exit /b 1

:no_compose
call :die "The docker compose plugin is not available."
call :say "Update Docker Desktop to a current version."
pause
exit /b 1

:compose_failed
call :die "docker compose failed. The container did not start."
call :say "Read the output above. Runbook section 1 lists the known causes."
call :say "The full transcript is in setup-log.txt."
pause
exit /b 1

REM Before spending minutes on a build that cannot succeed, ask Docker Hub for
REM an anonymous pull token. That is the exact request that fails with the
REM reported error, it takes a second, and it fails *before* the pull.
REM
REM A failure here is not necessarily fatal -- a machine can have the base
REM images cached already, or route through a mirror -- so this warns and
REM continues rather than refusing. It exists so the operator sees one clear
REM line instead of two screens of BuildKit output that blame the Dockerfile.

:check_registry
set "REGISTRY_OK=1"
set "REGISTRY_WHY="
curl -s -o "%TEMP%\bbchi_token.txt" -w "%%{http_code}" --max-time 12 "https://auth.docker.io/token?scope=repository%%3Adocker%%2Fdockerfile%%3Apull&service=registry.docker.io" > "%TEMP%\bbchi_status.txt" 2>nul
set "REGISTRY_STATUS="
set /p REGISTRY_STATUS=<"%TEMP%\bbchi_status.txt"
del "%TEMP%\bbchi_status.txt" >nul 2>&1
del "%TEMP%\bbchi_token.txt" >nul 2>&1

if "!REGISTRY_STATUS!"=="200" exit /b 0
set "REGISTRY_OK=0"
if "!REGISTRY_STATUS!"=="000" set "REGISTRY_WHY=no-response"
if "!REGISTRY_STATUS!"=="403" set "REGISTRY_WHY=forbidden"
if "!REGISTRY_STATUS!"=="429" set "REGISTRY_WHY=rate-limited"
if "!REGISTRY_WHY!"=="" set "REGISTRY_WHY=status-!REGISTRY_STATUS!"
exit /b 0

:registry_warning
call :warn "Docker Hub is refusing pulls right now. Reason: !REGISTRY_WHY!"
call :say "This is not a problem with the project. It is the network between you and Docker Hub."
call :say ""
call :say "Three things fix it, in order of how often they work:"
call :say "  1. Sign in to Docker Hub in Docker Desktop, then run this file again."
call :say "  2. Turn off the VPN or company proxy for this build, then run it again."
call :say "  3. Build through a mirror. This wizard can do that now."
call :say ""
call :say "A 403 or 429 from the token endpoint is usually fixed by a mirror."
set "MIRROR="
set /p "MIRROR=Mirror to build through, blank to skip and try anyway: "
if "!MIRROR!"=="" goto registry_skip_mirror
call :apply_mirror "!MIRROR!"
exit /b 0

:registry_skip_mirror
call :say "Skipped. The build will be attempted against Docker Hub directly."
exit /b 0

REM %1 = mirror host, e.g. https://mirror.gcr.io
REM
REM Adds the override file and, crucially, makes the prefix end in a slash:
REM the ARG is concatenated straight onto the image name, so
REM `https://mirror.gcr.io` without it produces `https://mirror.gcr.ionode:...`
REM which fails with a confusing "invalid reference format".
:apply_mirror
set "MIRROR_VALUE=%~1"
REM A bare hostname is a plausible thing to type and Docker would read it as a
REM *user* rather than a registry. Assume https, which is what every mirror
REM serves, rather than failing with "invalid reference format".
if "!MIRROR_VALUE:~0,8!"=="https://" goto apply_mirror_scheme_ok
if "!MIRROR_VALUE:~0,7!"=="http://" goto apply_mirror_scheme_ok
set "MIRROR_VALUE=https://!MIRROR_VALUE!"

:apply_mirror_scheme_ok
REM Strip a trailing backslash, which cmd will not compare against inside
REM quotes without doubling, then guarantee exactly one trailing slash.
REM Getting this wrong produces `https://mirror.gcr.ionode:26.13.0-bookworm`,
REM which fails with "invalid reference format" and no clue why.
if "!MIRROR_VALUE:~-1!"=="\\" set "MIRROR_VALUE=!MIRROR_VALUE:~0,-1!"
if "!MIRROR_VALUE:~-1!"=="/" goto apply_mirror_done
set "MIRROR_VALUE=!MIRROR_VALUE!/"

:apply_mirror_done
set "BBCHI_BASE_REGISTRY=!MIRROR_VALUE!"
REM Not `set "COMPOSE_ARGS=-f "%A%" -f "%B%""`: the final quote closes the `set`
REM value, the inner ones become literal, and the argument list reaches docker
REM mangled. A space-separated list of already-quoted paths is clearer.
set COMPOSE_ARGS=-f "%COMPOSE_FILE%" -f "%COMPOSE_REGISTRY%"
call :say "Building through !MIRROR_VALUE!"
call :say "This only affects this run. To make it permanent, set BBCHI_BASE_REGISTRY in your environment."
exit /b 0

REM ===========================================================================
REM  .env
REM ===========================================================================

:write_env
call :say "Creating .env with fresh secrets."
if not exist "%TEMPLATE%" goto no_template

REM PowerShell is present on every supported Windows, and Python is not on the
REM host at this point. Base64 of random bytes is URL-safe once the padding is
REM stripped, which matters because both values land unquoted in a dotenv line.
set "SECRET_KEY="
set "GRAPH_PASSWORD="
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "[Convert]::ToBase64String((1..50 ^| %%{Get-Random -Max 256}).Replace('+','').Replace('/','').Replace('=','')"`) do set "SECRET_KEY=%%S"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "[Convert]::ToBase64String((1..24 ^| %%{Get-Random -Max 256}).Replace('+','').Replace('/','').Replace('=','')"`) do set "GRAPH_PASSWORD=%%S"

if "!SECRET_KEY!"=="" goto no_secret
if "!GRAPH_PASSWORD!"=="" goto no_secret

REM The replacement values are prepared before the loop so that the only `set`
REM inside the loop body is LINE itself. The loop reads `!LINE!`, not `%LINE%`:
REM `%LINE%` is expanded when the body is parsed, which is before the `set` on
REM the previous line has run.
REM
REM The body is written without a `(` or `)` block of its own. `call :label`
REM per line keeps it that way and is also why the body cannot contain `goto`:
REM a `for` body is parsed as one unit.
set "ENV_LINE_SECRET=BBCHI_SECRET_KEY=!SECRET_KEY!"
set "ENV_LINE_GRAPH=BBCHI_NEO4J_PASSWORD=!GRAPH_PASSWORD!"
break > "%ENV_FILE%.tmp"
for /f "usebackq delims=" %%L in ("%TEMPLATE%") do call :write_env_line "%%L"
set "ENV_LINE_SECRET="
set "ENV_LINE_GRAPH="

move /y "%ENV_FILE%.tmp" "%ENV_FILE%" >nul
if errorlevel 1 goto env_locked
if not exist "%ENV_FILE%" goto env_locked

REM `.env` holds two live credentials. A plain copy inherits the parent folder
REM ACL, which on Windows commonly lets every local account read it.
icacls "%ENV_FILE%" /inheritance:r /grant:r "%USERNAME%:F" >nul 2>&1
if errorlevel 1 call :warn "Could not restrict .env permissions. It is git-ignored; check who can read it."

call :say ".env written."
exit /b 0

REM %1 = one template line, already stripped of its line ending by `for /f`.
REM The caller wraps it in quotes and `%~1` removes exactly that one pair.
:write_env_line
set "LINE=%~1"
if "!LINE:~0,17!"=="BBCHI_SECRET_KEY=" set "LINE=!ENV_LINE_SECRET!"
if "!LINE:~0,20!"=="BBCHI_NEO4J_PASSWORD=" set "LINE=!ENV_LINE_GRAPH!"
if "!LINE!"=="" goto write_env_blank
REM `echo(` rather than `echo ` so that a line holding only spaces survives and
REM a blank one does not become "ECHO is on.". The redirect is on the outside so
REM cmd does not parse the value as part of the command that follows.
>>"%ENV_FILE%.tmp" echo(!LINE!
exit /b 0

:write_env_blank
>>"%ENV_FILE%.tmp" echo.
exit /b 0

:no_template
call :die ".env.example is missing; the checkout is incomplete."
pause
exit /b 1

:no_secret
call :die "PowerShell did not return a generated secret."
call :say "Check that PowerShell runs: powershell -NoProfile -Command 1+1"
pause
exit /b 1

:env_locked
call :die "Could not replace .env."
call :say "Close any editor or antivirus window that has it open, then run this file again."
pause
exit /b 1

REM ===========================================================================
REM  Readiness
REM ===========================================================================

:wait_ready
call :say "Waiting for /health/ready, up to 180 s."
set /a WAITED=0

:wait_loop
if !WAITED! geq 180 goto wait_failed
REM `curl.exe` ships with Windows 10 1803 and later. `findstr` instead of a
REM `for /f` capture because the body is JSON full of characters cmd treats as
REM operators.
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
docker compose !COMPOSE_ARGS! logs --tail 40 %APP_SERVICE%
call :die "Startup failed. Fix the cause above and run this file again."
call :say "Runbook section 1 covers the known first-run failures."
call :say "The full transcript of this run is in setup-log.txt next to the repository."
pause
exit /b 1

REM ===========================================================================
REM  First administrator (C-395-C-402)
REM ===========================================================================

:ask_admin
call :say "Create the first application administrator now?"
set "ANSWER="
set /p "ANSWER=Type y to create it, anything else to skip: "
if /i not "!ANSWER!"=="y" goto admin_skipped

set "ADMIN_EMAIL="
set /p "ADMIN_EMAIL=Initial administrator email: "
if "!ADMIN_EMAIL!"=="" goto admin_no_email

call :read_secret "Password, not echoed, at least 10 characters: "
set "ADMIN_PASSWORD=!SECRET_VALUE!"
if "!ADMIN_PASSWORD!"=="" goto admin_no_password

REM Both values reach `bootstrap_admin` on stdin, one per line, exactly as the
REM shell wizard does it, so neither appears in the process table or a log.
REM
REM A file is used because `echo %PASSWORD%` re-parses the value as command
REM syntax: a password containing `&`, `|`, `<` or `>` would break the command
REM or run part of itself. PowerShell receives both values in the environment,
REM never on its command line, and writes the bytes with no parser between.
set "BBCHI_ADMIN_EMAIL=!ADMIN_EMAIL!"
set "BBCHI_ADMIN_PASSWORD=!ADMIN_PASSWORD!"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $l=@($env:BBCHI_ADMIN_EMAIL,$env:BBCHI_ADMIN_PASSWORD); [IO.File]::WriteAllLines((Join-Path $env:TEMP 'bbchi_admin.txt'), $l, (New-Object Text.UTF8Encoding $false))"
set "ADMIN_RESULT=!ERRORLEVEL!"
set "BBCHI_ADMIN_EMAIL="
set "BBCHI_ADMIN_PASSWORD="
if not "!ADMIN_RESULT!"=="0" goto admin_stage_failed

docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python apps/api/manage.py bootstrap_admin < "%TEMP%\bbchi_admin.txt"
set "ADMIN_RESULT=!ERRORLEVEL!"

REM The staging file holds a live password. Overwrite the bytes, then delete,
REM so a later undelete does not recover it. `del` alone leaves the block on
REM disk until something else reuses it.
powershell -NoProfile -Command "$p=Join-Path $env:TEMP 'bbchi_admin.txt'; if (Test-Path $p) { $n=(Get-Item $p).Length; [IO.File]::WriteAllBytes($p, (New-Object byte[] $n)); Remove-Item $p -Force }" >nul 2>&1

set "ADMIN_PASSWORD="
if not "!ADMIN_RESULT!"=="0" goto admin_failed
call :say "Administrator created."
exit /b 0

:admin_skipped
call :say "Skipped. Run this file again later to create it."
exit /b 0

:admin_no_email
call :warn "No email was entered; nothing was created."
exit /b 0

:admin_no_password
call :warn "No password was read; nothing was created."
exit /b 0

:admin_stage_failed
set "ADMIN_PASSWORD="
call :warn "Could not stage the credentials for the container."
exit /b 0

:admin_failed
call :warn "bootstrap_admin failed. The app is running."
call :say "Run this file again to retry, or create the account later."
exit /b 0

REM Read a value without echoing it. %1 = prompt. Sets SECRET_VALUE.
REM
REM Batch has no `read -s`. `Read-Host -AsSecureString` is the only built-in
REM way to suppress the echo. The prompt travels in an environment variable so
REM the command line stays free of text cmd would have to quote, and the
REM unwrapped value comes back through a `for /f` capture.
:read_secret
set "SECRET_VALUE="
set "BBCHI_SECRET_PROMPT=%~1"
for /f "usebackq delims=" %%S in (`powershell -NoProfile -Command "$s=Read-Host -AsSecureString $env:BBCHI_SECRET_PROMPT; [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))"`) do set "SECRET_VALUE=%%S"
set "BBCHI_SECRET_PROMPT="
if "!SECRET_VALUE!"=="" exit /b 1
exit /b 0

REM ===========================================================================
REM  Container file transfer
REM
REM  Everything below runs inside the container, where Neo4j and the pinned
REM  LightFM build are. The image has no `data\` or `datasets\` because they are
REM  git-ignored, so a host file the operator names is copied in and every
REM  output is copied back before the step returns.
REM
REM  The subroutines set variables instead of echoing. `for /f` cannot capture
REM  a label from this file: it starts a new cmd that has no access to them.
REM ===========================================================================

REM %1 = host path, %2 = name in the container. Sets PUSHED_PATH.
:push_in
set "PUSHED_PATH="
if not exist "%~1" goto push_missing
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% mkdir -p "%IN_CONTAINER_DATA%/incoming" >nul 2>&1
docker compose !COMPOSE_ARGS! cp "%~1" "%APP_SERVICE%:%IN_CONTAINER_DATA%/incoming/%~2" >nul 2>&1
if errorlevel 1 goto push_failed
set "PUSHED_PATH=%IN_CONTAINER_DATA%/incoming/%~2"
exit /b 0

:push_missing
call :warn "Not found: %~1"
exit /b 1

:push_failed
call :warn "Could not copy %~1 into the container."
exit /b 1

REM %1 = container path, %2 = host path.
:pull_out
if exist "%~2\" rmdir /s /q "%~2" >nul 2>&1
if exist "%~2" del /q "%~2" >nul 2>&1
docker compose !COMPOSE_ARGS! cp "%APP_SERVICE%:%~1" "%~2" >nul 2>&1
if errorlevel 1 call :warn "Could not copy back %~1. It may not have been written."
exit /b 0

REM %1 = prompt, %2 = default, may be empty. Sets ASKED_PATH.
:ask_path
set "ASKED_PATH="
set "ASK_PROMPT=%~1"
if "%~2"=="" goto ask_plain
set /p "ASKED_PATH=!ASK_PROMPT! [%~2]: "
goto ask_default

:ask_plain
set /p "ASKED_PATH=!ASK_PROMPT!: "

:ask_default
if "!ASKED_PATH!"=="" set "ASKED_PATH=%~2"
exit /b 0

REM %1 = path. Sets DEFAULT_PATH only when the file is really there. A default
REM that is already known to be absent produces a file-not-found that reads as
REM a bug rather than as "run the collect step first".
:default_if_exists
set "DEFAULT_PATH="
if exist "%~1" set "DEFAULT_PATH=%~1"
exit /b 0

:step_wikidata
call :say "Collecting the Wikidata seed."
call :say "Writes a capped pilot sample under datasets\raw\wikidata. CC0."
call :say "This talks to query.wikidata.org and takes a few minutes."
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python google_drive/collect_wikidata_seed.py
if errorlevel 1 goto wikidata_failed
call :pull_out "%IN_CONTAINER_DATA%/datasets/raw/wikidata" "%ROOT%\datasets\raw\wikidata"
call :say "Seed copied to datasets\raw\wikidata\"
exit /b 0

:wikidata_failed
call :die "The collector failed."
call :say "Check that Docker has network access, then run this file again."
pause
exit /b 1

:step_import
call :say "Importing the seed into catalogue.json."

call :default_if_exists "%ROOT%\datasets\raw\wikidata\catalog_seed.csv"
call :ask_path "Seed CSV" "!DEFAULT_PATH!"
set "SEED=!ASKED_PATH!"
if "!SEED!"=="" goto import_no_seed

call :default_if_exists "%ROOT%\datasets\raw\wikidata\entity_labels.csv"
call :ask_path "Entity-labels CSV, blank to skip" "!DEFAULT_PATH!"
set "LABELS=!ASKED_PATH!"

call :push_in "!SEED!" catalog_seed.csv
if errorlevel 1 exit /b 1
set "SEED_IN=!PUSHED_PATH!"

set "LABELS_ARG="
if "!LABELS!"=="" goto import_no_labels
call :push_in "!LABELS!" entity_labels.csv
if errorlevel 1 exit /b 1
set "LABELS_ARG=--labels !PUSHED_PATH!"
goto import_run

:import_no_labels
call :warn "No labels file. QIDs carry the genres; unnamed values go to review."

:import_run
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/import_catalogue.py --seed "!SEED_IN!" !LABELS_ARG! --out "%IN_CONTAINER_DATA%/data/derived/catalogue.json"
if errorlevel 1 goto import_failed
call :pull_out "%IN_CONTAINER_DATA%/data/derived" "%ROOT%\data\derived"
call :pull_out "%IN_CONTAINER_DATA%/data/review" "%ROOT%\data\review"
call :say "catalogue.json written to data\derived\"
call :say "Review file written to data\review\. Values the taxonomy does not approve yet."
exit /b 0

:import_no_seed
call :die "A seed CSV is required."
call :say "Run the collect step first, option 1 from the menu."
pause
exit /b 1

:import_failed
call :die "Import failed."
pause
exit /b 1

:step_load
call :say "Loading catalogue.json into the graph."
call :default_if_exists "%ROOT%\data\derived\catalogue.json"
call :ask_path "catalogue.json" "!DEFAULT_PATH!"
set "CATALOGUE=!ASKED_PATH!"
if "!CATALOGUE!"=="" goto load_no_catalogue

call :push_in "!CATALOGUE!" catalogue.json
if errorlevel 1 exit /b 1
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/load_catalogue.py --catalogue "!PUSHED_PATH!"
if errorlevel 1 goto load_failed
call :say "Titles are now readable through the same query the API uses."
exit /b 0

:load_no_catalogue
call :die "A catalogue is required."
call :say "Run the import step first, option 2 from the menu."
pause
exit /b 1

:load_failed
call :die "The load failed and nothing was written."
pause
exit /b 1

:step_train
call :say "Training the models."
call :default_if_exists "%ROOT%\data\raw\ml-25m\ratings.csv"
call :ask_path "MovieLens ratings.csv, blank to skip" "!DEFAULT_PATH!"
set "RATINGS=!ASKED_PATH!"
if "!RATINGS!"=="" goto train_no_ratings
if not exist "%ROOT%\data\derived\catalogue.json" goto train_no_catalogue

call :push_in "!RATINGS!" ratings.csv
if errorlevel 1 exit /b 1
set "RATINGS_IN=!PUSHED_PATH!"

REM The catalogue is re-pushed rather than assumed to still be in the container:
REM a rebuild or a `down` between steps removes it, and the trainer would then
REM fail with a message about a missing file the operator can plainly see on
REM their own disk.
call :push_in "%ROOT%\data\derived\catalogue.json" catalogue.json
if errorlevel 1 exit /b 1
set "CAT_IN=!PUSHED_PATH!"

docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/prepare_movielens.py --ratings "!RATINGS_IN!" --out "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 goto train_prepare_failed
call :pull_out "%IN_CONTAINER_DATA%/data/raw/interactions.csv" "%ROOT%\data\raw\interactions.csv"

docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/build_models.py --catalogue "!CAT_IN!"
if errorlevel 1 goto train_build_failed
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/train_stage1.py --interactions "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 goto train_stage1_failed
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/train_stage2.py --interactions "%IN_CONTAINER_DATA%/data/raw/interactions.csv"
if errorlevel 1 goto train_stage2_failed
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% python scripts/build_models.py --check
call :say "Trained. models\ is a named volume, so it survives a rebuild of the image."
exit /b 0

:train_no_ratings
call :warn "No ratings.csv, so there is nothing to train on. Skipping the trainers."
exit /b 0

:train_no_catalogue
call :die "There is no catalogue to train against."
call :say "Run the import step first, option 2 from the menu."
pause
exit /b 1

:train_prepare_failed
call :die "prepare_movielens.py failed."
pause
exit /b 1

:train_build_failed
call :die "build_models.py failed."
pause
exit /b 1

:train_stage1_failed
call :die "train_stage1.py failed."
pause
exit /b 1

:train_stage2_failed
call :die "train_stage2.py failed."
pause
exit /b 1

:run_menu
call :say "What would you like to do?"
echo   1^) Collect the Wikidata seed           needs internet
echo   2^) Import the seed into catalogue.json  writes data\review\
echo   3^) Load catalogue.json into the graph   required before the app shows titles
echo   4^) Train the models                    needs MovieLens ratings.csv
echo   5^) All of the above, in order
echo   6^) Nothing, just finish setup
set "CHOICE="
set /p "CHOICE=Choice, default 6: "
if "!CHOICE!"=="" set "CHOICE=6"

if "!CHOICE!"=="1" goto menu_1
if "!CHOICE!"=="2" goto menu_2
if "!CHOICE!"=="3" goto menu_3
if "!CHOICE!"=="4" goto menu_4
if "!CHOICE!"=="5" goto menu_5
if "!CHOICE!"=="6" goto menu_6
call :warn "Not a menu option. Nothing was run."
exit /b 0

:menu_1
call :step_wikidata
exit /b 0

:menu_2
call :step_import
exit /b 0

:menu_3
call :step_load
exit /b 0

:menu_4
call :step_train
exit /b 0

:menu_5
call :step_wikidata
if errorlevel 1 goto menu_5_stop
call :step_import
if errorlevel 1 goto menu_5_stop
call :step_load
if errorlevel 1 goto menu_5_stop
call :step_train
if errorlevel 1 goto menu_5_stop
exit /b 0

:menu_5_stop
call :say "Stopped after a failed step. Fix the cause above, then run this file again."
exit /b 1

:menu_6
call :say "Nothing else to do."
exit /b 0
