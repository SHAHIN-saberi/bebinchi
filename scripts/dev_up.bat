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
set "COMPOSE_MIRROR=%ROOT%\infra\compose\compose.mirror.yaml"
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
REM `echo.` then the text. When %~1 is empty, `echo %~1` collapses to a bare
REM `echo` and cmd answers "ECHO is off." -- which is what put a stray
REM "ECHO is off." in the middle of the mirror report.
echo.
if "%~1"=="" exit /b 0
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

REM A full run downloads images, builds LightFM, waits for readiness, asks for
REM an administrator and then offers the data menu. Someone who ran this
REM yesterday and only wants to train a model should not sit through all of
REM it. `--inner` is the console relaunch and is not a choice; every other
REM argument is passed straight through so `dev_up.bat 1` does one thing.
if "%~1"=="--inner" goto main_stage
if not "%~1"=="" goto main_stage

:main_choose
call :say ""
call :say "What do you want to do?"
echo   1^) Full setup      build, wait for ready, create the admin
echo   2^) Start only      use the image already built, wait for ready
echo   3^) Rebuild         re-run the build, then start and wait
echo   4^) Data menu       the app is already running
echo   5^) Status and logs show what is running and why it is not ready
echo   6^) Quit
set "STAGE="
set /p "STAGE=Choice, default 1: "
if "!STAGE!"=="" set "STAGE=1"
if "!STAGE!"=="1" goto main_stage
if "!STAGE!"=="2" goto stage_start
if "!STAGE!"=="3" goto stage_rebuild
if "!STAGE!"=="4" goto stage_data
if "!STAGE!"=="5" goto stage_status
if "!STAGE!"=="6" exit /b 0
call :warn "Not a menu option. Nothing was run."
goto main_choose

:main_stage

REM `docker info` is the only reliable way to tell "installed" from "running".
REM A stopped Docker Desktop makes every later compose call hang for about a
REM minute and then fail with a socket error that never mentions Docker.
docker info >nul 2>&1
if errorlevel 1 goto docker_stopped

docker compose version >nul 2>&1
if errorlevel 1 goto no_compose

REM The env file and the mirror probe are only needed by a path that builds or
REM starts something. `Status and logs` and `Quit` must not leave a new `.env`
REM behind or spend twelve seconds probing a registry they will not use.
call :prepare_build
if errorlevel 1 exit /b 1
goto env_ready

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

:prepare_build
call :check_registry
if "!REGISTRY_OK!"=="0" call :registry_warning
if exist "%ENV_FILE%" goto prepare_env_exists
call :write_env
if errorlevel 1 exit /b 1
exit /b 0

:prepare_env_exists
call :say "Using the existing .env, not overwritten."
exit /b 0

:stage_start
REM No build, and no registry probe either. Both exist to get images; an image
REM that is already built needs neither, and the probe alone costs up to 12 s.
call :say "Starting the existing image without rebuilding."
docker compose !COMPOSE_ARGS! up -d
if errorlevel 1 goto compose_failed
call :wait_ready
if errorlevel 1 exit /b 1
call :say "Ready: http://127.0.0.1:%APP_PORT%/"
call :run_menu
exit /b 0

:stage_rebuild
call :prepare_build
if errorlevel 1 exit /b 1
call :say "Rebuilding. Layer cache is kept, so unchanged steps are not repeated."
docker compose !COMPOSE_ARGS! up -d --build
if errorlevel 1 goto compose_failed
call :wait_ready
if errorlevel 1 exit /b 1
call :say "Ready: http://127.0.0.1:%APP_PORT%/"
call :run_menu
exit /b 0

:stage_data
REM `docker compose exec` is the real test: it fails when nothing is running,
REM and it needs no parsing of container names or `ps` output formats.
docker compose !COMPOSE_ARGS! exec -T %APP_SERVICE% true >nul 2>&1
if errorlevel 1 goto stage_data_not_running
call :run_menu
exit /b 0

:stage_data_not_running
call :warn "The container is not running, so the data steps cannot reach it."
call :say "Run option 1 or 2 from the first menu."
exit /b 1

:stage_status
call :say "Container state:"
docker compose !COMPOSE_ARGS! ps
call :say "Last 40 log lines:"
docker compose !COMPOSE_ARGS! logs --tail 40 %APP_SERVICE%
call :say "The same output is in setup-log.txt."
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

REM ---------------------------------------------------------------------------
REM  Registry probe
REM ---------------------------------------------------------------------------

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

REM ---------------------------------------------------------------------------
REM  Mirrors
REM
REM  Docker Hub answered 403 or 429, so no `FROM` can resolve. The wizard walks
REM  a list of mirrors, uses the first one that actually serves the images, and
REM  falls through to Docker Hub if none does.
REM
REM  The chain is ordered by what actually serves these exact pinned tags.
REM
REM    docker.iranserver.com   full proxy, has every pinned tag
REM    docker.arvancloud.ir    lazy cache: has python, lags on node/neo4j patches
REM    mirror.gcr.io           Google's cache; accurate, but filtered from Iran
REM
REM  ArvanCloud alone is not enough, and that is what the transcript showed:
REM  it serves `library/python:3.12.16-bookworm` but answered 404 for
REM  `library/node:26.13.0-bookworm` and `library/neo4j:5.26.32-community`.
REM  A lazy pull-through cache only holds tags someone has already asked for,
REM  and those two patch tags were published days before the run. It does have
REM  `node:26`, `node:latest` and `neo4j:5.26-community`, so it is not a broken
REM  mirror -- just behind. Iranserver carries all three, which is why it is
REM  tried first.
REM
REM  All three take `library/`. The earlier note here claimed GCR must not have
REM  it; that was wrong. `mirror.gcr.io/v2/library/node/manifests/<tag>` returns
REM  a real index and `/v2/node/...` returns 404, so the special case was
REM  building exactly the path that fails -- and it is why all three GCR probes
REM  failed on a mirror that serves the images perfectly well.
REM
REM  `node:26.13.0-bookworm` is shorthand for `docker.io/library/node:...`; a
REM  mirror is a registry, so it expects the namespace written out.
REM ---------------------------------------------------------------------------

:registry_warning
call :warn "Docker Hub refused the pull. Reason: !REGISTRY_WHY!"
call :say "This is not a problem with the project."

REM A 403 that does not change when the VPN is toggled is local, not a
REM routing problem. It is *not* a sign-in problem either: the failing request
REM is the one for an **anonymous** token, which BuildKit makes precisely when
REM it has no credentials and is not willing to send any. `docker logout` does
REM not change it, and advising a credential reset sent one operator after a
REM fault that was not there. The local causes are the daemon's registry
REM mirrors and a TLS-inspecting proxy; `:run_local_checks` names both, then
REM gets out of the way and builds through a mirror.
if not "!REGISTRY_WHY!"=="forbidden" goto registry_warning_network
call :run_local_checks

:registry_warning_network
call :say "Trying mirrors automatically. Each one is checked with a real image request."

REM BBCHI_MIRROR may arrive from the environment or not exist at all; under
REM `setlocal EnableDelayedExpansion` an undefined name expands to nothing,
REM which is the branch we want, but defining it keeps the intent obvious.
if not defined BBCHI_MIRROR goto probe_mirrors_now
if "!BBCHI_MIRROR!"=="" goto probe_mirrors_now
goto mirror_from_env

:probe_mirrors_now
call :probe_mirrors
if not "!MIRROR_HOST!"=="" goto mirror_found
call :say "No mirror serves all three base images. Falling back to Docker Hub; the build may still fail."
call :say "Set BBCHI_MIRROR to a registry that carries node, python and neo4j."
exit /b 0

:mirror_from_env
call :say "BBCHI_MIRROR is set, so it is used as given: !BBCHI_MIRROR!"
call :use_mirror "!BBCHI_MIRROR!"
exit /b 0

:mirror_found
call :say "Using mirror: !MIRROR_HOST!"
call :use_mirror "!MIRROR_HOST!"
exit /b 0

REM Try each known mirror in order. Sets MIRROR_HOST to the first that answers
REM a real manifest request for *all three* base images, or leaves it empty.
REM
REM A `/v2/` ping is not enough: several of these proxies answer `200` to the
REM API version endpoint and then `404` for the image, which is the failure the
REM operator would otherwise see minutes later as `manifest unknown`.
:probe_mirrors
set "MIRROR_HOST="
call :probe_one "docker.iranserver.com"
if not "!MIRROR_HOST!"=="" exit /b 0
call :probe_one "docker.arvancloud.ir"
if not "!MIRROR_HOST!"=="" exit /b 0
call :probe_one "mirror.gcr.io"
exit /b 0

REM %1 = host, without scheme. Sets MIRROR_HOST when every base image resolves.
:probe_one
set "PROBE_HOST=%~1"
call :mirror_images "!PROBE_HOST!"

REM All three base images are probed, not just node. A mirror can carry a
REM popular image and not a niche one, and the build would then fail on the
REM second or third `FROM` after minutes of work, with a `manifest unknown`
REM that names no mirror. The user's transcript failed on `FROM ${NEO4J_IMAGE}`
REM and `FROM ${PYTHON_IMAGE}` by turns; checking only node would have declared
REM that mirror good.
set "PROBE_OK=1"
set "PROBE_MISSING="
call :probe_path "library/node" "26.13.0-bookworm" "node"
call :probe_path "library/python" "3.12.16-bookworm" "python"
call :probe_path "library/neo4j" "5.26.32-community" "neo4j"

if not "!PROBE_MISSING!"=="" goto probe_one_partial
set "MIRROR_HOST=!PROBE_HOST!"
call :say "  !PROBE_HOST! serves all three base images."
exit /b 0

:probe_one_partial
call :say "  !PROBE_HOST! is missing: !PROBE_MISSING!"
exit /b 0

REM %1 = repository path, %2 = tag, %3 = name for the message.
REM Clears PROBE_OK and records the name in PROBE_MISSING when unusable.
:probe_path
REM The OCI distribution API, which is the only path a registry serves:
REM
REM   GET /v2/<repository>/manifests/<tag>
REM
REM The first version of this probe requested
REM `https://host/library/node:26.13.0-bookworm` -- the image *reference*, not
REM the API path. ArvanCloud answered `400 Bad Request`, which the wizard
REM reported as "did not answer" and then fell back to Docker Hub, even though
REM the mirror was reachable and working. A 400 from a live host is not a
REM network failure; it was a malformed URL.
set "PROBE_URL=https://!PROBE_HOST!/v2/%~1/manifests/%~2"

REM `HEAD` rather than `GET`: the manifest body for a multi-platform image is
REM a few hundred bytes, but there is no reason to download it twice, and
REM `curl -I` reports the same status code.
curl -s -I -o NUL -w "%%{http_code}" --max-time 15 "!PROBE_URL!" > "%TEMP%\bbchi_probe.txt" 2>nul
set "PROBE_STATUS="
set /p PROBE_STATUS=<"%TEMP%\bbchi_probe.txt"
del "%TEMP%\bbchi_probe.txt" >nul 2>&1

REM `405 Method Not Allowed` means the registry is there and simply will not
REM answer HEAD. Asking with GET costs one small manifest and keeps a working
REM mirror from being discarded -- the same mistake `401` caused.
if not "!PROBE_STATUS!"=="405" goto probe_path_check
curl -s -o NUL -w "%%{http_code}" --max-time 15 -H "Accept: application/vnd.oci.image.index.v1+json" "!PROBE_URL!" > "%TEMP%\bbchi_probe.txt" 2>nul
set "PROBE_STATUS="
set /p PROBE_STATUS=<"%TEMP%\bbchi_probe.txt"
del "%TEMP%\bbchi_probe.txt" >nul 2>&1

:probe_path_check
call :probe_ok
if "!PROBE_OK!"=="1" exit /b 0
set "PROBE_OK=0"
REM Two `set` lines in a row would append the name twice: each line is
REM expanded separately, so the second sees what the first just wrote.
if not "!PROBE_MISSING!"=="" goto probe_path_append
set "PROBE_MISSING=%~3"
exit /b 0

:probe_path_append
set "PROBE_MISSING=!PROBE_MISSING! %~3"
exit /b 0

REM %1 = mirror host. Sets MIRROR_NODE, MIRROR_PYTHON, MIRROR_NEO4J to the three
REM full references that mirror expects.
REM
REM GCR maps the short Docker Hub name itself, so it takes `node:tag`. Every
REM other registry is addressed by repository path and needs `library/`, which
REM is where Docker Hub keeps its official images.
:mirror_images
set "MI_HOST=%~1"
set "MIRROR_NODE=!MI_HOST!/library/node:26.13.0-bookworm"
set "MIRROR_PYTHON=!MI_HOST!/library/python:3.12.16-bookworm"
set "MIRROR_NEO4J=!MI_HOST!/library/neo4j:5.26.32-community"
exit /b 0

REM True when the last probe returned a usable answer.
REM
REM `200` is the obvious success. `401` is also success: a registry that wants
REM a token for an *anonymous* pull answers `401` with a `WWW-Authenticate`
REM header, and that is a perfectly healthy mirror. Treating it as a failure
REM discarded mirrors that work. `404` and `400` mean the repository is not
REM there, which is the case this check exists to catch.
:probe_ok
set "PROBE_OK=0"
if "!PROBE_STATUS!"=="200" set "PROBE_OK=1"
if "!PROBE_STATUS!"=="401" set "PROBE_OK=1"
if "!PROBE_STATUS!"=="000" set "PROBE_OK=0"
exit /b 0

REM Name the two local causes of a 403 on the anonymous token endpoint.
REM
REM Neither is changed by the VPN, which is exactly why the wizard mentions
REM them: the operator's instinct is to fight the network, and the report that
REM produced this check had the wizard's own probe succeeding against the same
REM host that the build then failed to reach.
:run_local_checks
set "MIRRORS_LINE="
for /f "usebackq delims=" %%L in (`docker info --format "{{json .RegistryConfig.Mirrors}}" 2^>nul`) do set "MIRRORS_LINE=%%L"
if "!MIRRORS_LINE!"=="" goto local_checks_proxy
if "!MIRRORS_LINE!"=="[]" goto local_checks_proxy
call :say "Docker Desktop has registry mirrors: !MIRRORS_LINE!"
call :say "Those are pull mirrors. BuildKit resolves FROM against the registry in the"
call :say "image name and does not consult them, so they do not fix this."

:local_checks_proxy
call :say "If the build fails again, the remaining local cause is a proxy that"
call :say "inspects TLS: Docker Desktop, Settings, Resources, Proxies."
exit /b 0

REM %1 = mirror host, bare or with scheme. Sets the three BBCHI_MIRROR_*
REM variables and adds the override file to COMPOSE_ARGS.
:use_mirror
set "USE_HOST=%~1"
if "!USE_HOST:~0,8!"=="https://" set "USE_HOST=!USE_HOST:~8!"
if "!USE_HOST:~0,7!"=="http://" set "USE_HOST=!USE_HOST:~7!"
if "!USE_HOST:~-1!"=="/" set "USE_HOST=!USE_HOST:~0,-1!"

call :mirror_images "!USE_HOST!"
set "BBCHI_MIRROR_NODE=!MIRROR_NODE!"
set "BBCHI_MIRROR_PYTHON=!MIRROR_PYTHON!"
set "BBCHI_MIRROR_NEO4J=!MIRROR_NEO4J!"
set COMPOSE_ARGS=-f "%COMPOSE_FILE%" -f "%COMPOSE_MIRROR%"
call :say "Base images will come from !USE_HOST!"
call :say "  !MIRROR_NODE!"
call :say "This affects this run only. To make it permanent, set BBCHI_MIRROR in your environment."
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
