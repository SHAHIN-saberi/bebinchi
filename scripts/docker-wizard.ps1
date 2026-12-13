#Requires -Version 5.1
<#
    Guided first run for Windows (C-395-C-402, C-499).

        scripts\dev_up.bat              full setup, interactive
        scripts\dev_up.bat 2            start only
        scripts\dev_up.bat --help

    The Windows counterpart of `scripts/dev_up.sh`. This file does the work;
    `dev_up.bat` is a three-line launcher that keeps the console open and
    refuses to start without PowerShell.

    Why PowerShell instead of batch. The batch version reached 992 lines and
    59 labels, and every feature cost a fight with `cmd`'s parser: `( )` blocks
    cannot contain a `)` inside a quoted string, `%VAR%` is expanded when a
    line is parsed rather than when it runs, `call :label` per line was needed
    to work around that, and a `for /f` body is parsed as one unit. None of it
    was the problem being solved. PowerShell has typed variables, real
    functions, `Read-Host -AsSecureString`, `try/finally`, and `$LASTEXITCODE`.

    What did *not* change, and must not: C-395-C-402 and C-499 hold regardless
    of the language. The administrator's email and password travel to
    `bootstrap_admin` on stdin, never as an argument, never in `.env`, never
    in a log line. See `Invoke-AskAdmin`.
#>

[CmdletBinding()]
param(
    # 1 full setup, 2 start only, 3 rebuild, 4 data menu, 5 status, 6 quit.
    # Omitted means ask. Kept as [string] so `dev_up.bat 2` passes through
    # unchanged and an empty or unknown value reaches the validation below.
    [string]$Stage = '',

    # Bypass the interactive menu entirely with the data step to run:
    # collect, import, load, train, all, none.
    [string]$Data = '',

    [switch]$Help
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# ---------------------------------------------------------------------------
# Paths and constants
# ---------------------------------------------------------------------------

# `$PSCommandPath`, not `$MyInvocation.MyCommand.Path`: when this file is
# dot-sourced (`. .\scripts\docker-wizard.ps1`, which is how it is easy to try
# from a VS Code terminal), `$MyInvocation.MyCommand.Path` is empty on Windows
# PowerShell 5.1, so `$Root` became the current directory and `.env` was read
# from and written to the wrong place. `$PSCommandPath` is the running script
# either way. `$PSScriptRoot` would do, but it is empty in some dot-source
# cases on 5.1 as well; this form is the dependable one.
$ScriptPath = $PSCommandPath
if (-not $ScriptPath) {
    # Parsed through a string (Invoke-Expression on a here-string, a test
    # harness) leaves no path at all. Falling back to the current directory is
    # wrong, and guessing is worse, so say so instead of writing into it.
    Write-Host 'This wizard must be run as a file, not pasted or dot-sourced without a path.' -ForegroundColor Red
    throw 'Cannot determine the repository root.'
}
$ScriptDir = Split-Path -Parent $ScriptPath
$Root = Split-Path -Parent $ScriptDir

# Captured once, at file scope, where `$MyInvocation` really describes how
# this file was started. `Complete-Wizard` and `Write-Die` read it later.
$script:WizardDotSourced = ($MyInvocation.InvocationName -eq '.')

$ENV_FILE = Join-Path $Root '.env'
$TEMPLATE = Join-Path $Root '.env.example'
$COMPOSE_FILE = Join-Path $Root 'infra/compose/compose.yaml'
$COMPOSE_MIRROR = Join-Path $Root 'infra/compose/compose.mirror.yaml'
$LOG_FILE = Join-Path $Root 'setup-log.txt'

$IN_CONTAINER_DATA = '/var/lib/bbchi'
$APP_SERVICE = 'app'
$APP_PORT = if ($env:APP_PORT) { $env:APP_PORT } else { '8000' }

# The three base images, as the Dockerfile defaults to them.
$BASE_TAGS = [ordered]@{
    node   = '26.13.0-bookworm'
    python = '3.12.16-bookworm'
    neo4j  = '5.26.32-community'
}

# Tried in order. Ranked by what actually serves these pinned tags:
#   docker.iranserver.com  full proxy, has every tag
#   docker.arvancloud.ir   lazy cache: has python, lags on node/neo4j patches
#   mirror.gcr.io          accurate, but filtered from Iran
$MIRRORS = @('docker.iranserver.com', 'docker.arvancloud.ir', 'mirror.gcr.io')

$READY_TIMEOUT_SECONDS = 180

# Declared here rather than at the bottom so `StrictMode` cannot trip on a
# function that reads it before the assignment at the entry point runs.
$script:ComposeArgs = @('-f', $COMPOSE_FILE)

# ---------------------------------------------------------------------------
# Output
#
# The batch version needed a `:say` subroutine that special-cased the empty
# string, because `echo %~1` with `%~1` empty collapses to a bare `echo` and
# cmd answers "ECHO is off." PowerShell has no such problem.
# ---------------------------------------------------------------------------

function Write-Say([string]$Message = '') {
    # Write-Host does not reach the pipeline, so nothing needs `$null =` here.
    if ($Message) { Write-Host $Message } else { Write-Host '' }
}

function Write-LogLines {
    param([Parameter(Mandatory)][AllowEmptyString()][string[]]$Lines)

    # setup-log.txt can be touched by overlapping wizard launches, an editor,
    # or a sync/AV scanner. Use shared append access, retry short transient
    # locks, and never let logging prevent setup or hide the real error.
    for ($attempt = 0; $attempt -lt 5; $attempt++) {
        $stream = $null
        $writer = $null
        try {
            $stream = [IO.File]::Open(
                $LOG_FILE,
                [IO.FileMode]::Append,
                [IO.FileAccess]::Write,
                [IO.FileShare]::ReadWrite
            )
            $writer = [IO.StreamWriter]::new($stream, [Text.UTF8Encoding]::new($false))
            $writer.AutoFlush = $true
            foreach ($line in $Lines) { $writer.WriteLine($line) }
            return
        }
        catch {
            if ($attempt -eq 4) {
                Write-Host "Could not write setup-log.txt after retries; continuing without log output. $($_.Exception.Message)" -ForegroundColor Yellow
            }
            else {
                Start-Sleep -Milliseconds (100 * ($attempt + 1))
            }
        }
        finally {
            if ($writer) { try { $writer.Dispose() } catch { } }
            elseif ($stream) { try { $stream.Dispose() } catch { } }
        }
    }
}

function Write-Warn([string]$Message) {
    Write-Host $Message -ForegroundColor Yellow
    Write-LogLines -Lines @("[warning] $Message")
}

function Complete-Wizard([int]$Code) {
    # `exit` from a dot-sourced script closes the operator's own PowerShell
    # window, taking the scrollback they were about to read with it. The .bat
    # launcher, on the other hand, needs a real exit code. The two cases are
    # distinguished rather than guessed: dot-sourced, throw so the file stops
    # and the session survives; run as a file, `exit` with the code.
    if ($script:WizardDotSourced) {
        # A plain exception: `return` would only leave the innermost function,
        # and `Write-Die` is called from inside about twenty of them, so the
        # script would carry on after a fatal error. An exception unwinds the
        # whole stack and leaves the caller's session alive.
        throw "The wizard stopped with exit code $Code."
    }
    exit $Code
}

function Write-Die([string]$Message) {
    Write-Host $Message -ForegroundColor Red
    Write-LogLines -Lines @("[error] $Message")
    # Same reasoning as Complete-Wizard: a failure must not close the window
    # the operator is reading it in.
    Complete-Wizard 1
}

function Initialize-Log {
    $stamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    Write-LogLines -Lines @(
        ''
        '========================================'
        "Started $stamp"
        '========================================'
    )
}

# ---------------------------------------------------------------------------
# Process helpers
#
# A single place that runs `docker`, records the output in the transcript, and
# returns the exit code, so no call site has to remember to do all three.
# ---------------------------------------------------------------------------

function Invoke-Native {
    # Runs a native executable, writes its output to the console and the
    # transcript, and returns its exit code.
    #
    # Why this function exists. `& docker info 2>&1` in a script whose
    # `$ErrorActionPreference` is `Stop` is a trap on Windows PowerShell 5.1,
    # and 5.1 is what `powershell.exe` is on every Windows that ships it.
    # A native command's stderr, redirected like that, arrives as an
    # ErrorRecord with `FullyQualifiedErrorId = NativeCommandError`; under
    # `Stop` the first one terminates the script. That is not a theory: it
    # stopped this wizard on a real machine, dying on `docker info` and
    # printing Docker's raw npipe text, so the sentence written for a stopped
    # Docker Desktop was never reached. A bare `&` with no redirect would not
    # log stderr; keeping `2>&1` without relaxing the preference would die
    # again.
    #
    # So the preference is relaxed for exactly the span of the native call and
    # put back afterwards, and every line is flattened to a plain string
    # before it can reach the caller. `$LASTEXITCODE` is read on the line
    # after the command, in this function's own scope, so no assumption is
    # made about how it crosses a child scope.
    param(
        [Parameter(Mandatory, Position = 0)][string]$FilePath,
        # Positional and typed, not `ValueFromRemainingArguments`: a docker
        # argument that happens to start with a dash (`-T`, `--tail`) must be
        # data, and the remaining-arguments mechanism does not guarantee that.
        [Parameter(Position = 1)][string[]]$Arguments = @()
    )
    $previousPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $writer = $null
    $logStream = $null
    try {
        # Compose builds can be silent for minutes while a large dependency is
        # downloading or compiling. Buffering the whole native process here
        # made the terminal look hung; operators understandably pressed Ctrl+C
        # and killed a healthy build. Stream every line to the terminal and log
        # as soon as it arrives instead.
        try {
            $logStream = [IO.File]::Open(
                $LOG_FILE,
                [IO.FileMode]::Append,
                [IO.FileAccess]::Write,
                [IO.FileShare]::ReadWrite
            )
            $writer = [IO.StreamWriter]::new($logStream, [Text.UTF8Encoding]::new($false))
            $writer.AutoFlush = $true
        }
        catch {
            if ($logStream) { $logStream.Dispose(); $logStream = $null }
            Write-Host "Could not append native output to setup-log.txt; continuing without log output. $($_.Exception.Message)" -ForegroundColor Yellow
        }
        & $FilePath @Arguments 2>&1 | ForEach-Object {
            $line = [string]$_
            Write-Host $line
            if ($writer) {
                try { $writer.WriteLine($line) }
                catch {
                    try { $writer.Dispose() } catch { }
                    $writer = $null
                    $logStream = $null
                    Write-Host 'Could not append to setup-log.txt; continuing without log output.' -ForegroundColor Yellow
                }
            }
        }
        $code = [int]$LASTEXITCODE
    }
    finally {
        if ($writer) { try { $writer.Dispose() } catch { } }
        elseif ($logStream) { try { $logStream.Dispose() } catch { } }
        $ErrorActionPreference = $previousPreference
    }
    return $code
}

function Invoke-Compose {
    # `ValueFromRemainingArguments` is right *here*: every argument is a
    # position in a docker command line, and a caller writing
    # `Invoke-Compose exec -T app ...` means the literal token `-T`. It is the
    # documented PowerShell behaviour, and the alternative is quoting every
    # call site. It is forwarded as one array so `-Arguments` binds by name
    # and is never re-parsed.
    param(
        [Parameter(ValueFromRemainingArguments = $true)][string[]]$Arguments = @()
    )
    # `$script:ComposeArgs`, not `@ComposeArgs`: splatting is only valid as a
    # command argument, and this is an expression. Writing `@ComposeArgs`
    # here was a parse error, so the whole file failed to load and none of
    # its error handling ever ran.
    $all = @('compose') + @($script:ComposeArgs) + @($Arguments)
    return (Invoke-Native -FilePath 'docker' -Arguments $all)
}


# ---------------------------------------------------------------------------
# Docker preconditions
#
# `docker info` is the only reliable way to tell "installed" from "running": a
# stopped Docker Desktop makes every later compose call hang for the better
# part of a minute and then fail with a socket error that never mentions
# Docker.
# ---------------------------------------------------------------------------

function Start-DockerDesktop {
    # Docker Desktop is installed but its engine is not listening, which is
    # what `npipe:////./pipe/dockerDesktopLinuxEngine` missing means. Offering
    # to start it turns the most common first-run failure from "read a stack
    # trace and give up" into one keypress, and it is the failure the operator
    # in front of us actually hit.
    $exe = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        return
    }
    Write-Say ''
    Write-Say 'Docker Desktop is installed but its engine is not running.'
    $answer = Read-Host 'Start it now and wait for it to come up? [Y/n]'
    if ($answer -and $answer -notmatch '^[Yy]') {
        return
    }
    Write-Say 'Starting Docker Desktop.'
    try {
        Start-Process -FilePath $exe -ErrorAction Stop | Out-Null
    }
    catch {
        Write-Warn "Could not start it automatically: $($_.Exception.Message)"
        Write-Say 'Start it from the Start menu, then run this file again.'
        return
    }
    # The engine takes a while on a cold start; 90 s covers it on the machine
    # this was written against, and every 3 s the probe costs one process.
    $deadline = (Get-Date).AddSeconds(90)
    Write-Say 'Waiting for the engine (up to 90 s). This is expected to be slow once.'
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        if ((Invoke-Native -FilePath 'docker' -Arguments @('info')) -eq 0) {
            Write-Say 'Docker is up.'
            return
        }
    }
    Write-Warn 'The engine did not answer within 90 s. It may still be starting.'
    Write-Say 'Wait for the whale to stop animating, then run this file again.'
}

function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        Write-Say 'Install Docker Desktop, reopen this window, and run this file again.'
        Write-Die 'docker is not installed or not on PATH.'
    }
    # Both probes go through Invoke-Native, which is the only place allowed to
    # touch a native command's stderr. A bare `& docker info 2>&1` here is what
    # killed the wizard on PowerShell 5.1 before it could print the sentence
    # below it. See that function's comment.
    if ((Invoke-Native -FilePath 'docker' -Arguments @('info')) -ne 0) {
        Start-DockerDesktop
        Write-Say 'Start Docker Desktop, wait for the whale to stop animating, and run this file again.'
        Write-Say 'If it is already running, check that "Use the WSL 2 based engine" is on'
        Write-Say 'in Settings > General, and that the WSL kernel is installed.'
        Write-Die 'Docker is installed but not running.'
    }
    if ((Invoke-Native -FilePath 'docker' -Arguments @('compose', 'version')) -ne 0) {
        Write-Say 'Update Docker Desktop to a current version.'
        Write-Die 'The docker compose plugin is not available.'
    }
}

# ---------------------------------------------------------------------------
# Base images
#
# Docker Hub answers 403 to a large part of the world, and a 403 from the
# *anonymous* token endpoint stops every `FROM` from resolving. BuildKit does
# not consult the daemon's `registry-mirrors` for `FROM`, so the only fix is
# to rewrite the image references, which is what compose.mirror.yaml exists
# for.
#
# A registry is addressed by repository path, so every mirror takes the
# `library/` namespace written out:
#
#   <host>/v2/library/node/manifests/<tag>     a real index
#   <host>/v2/node/manifests/<tag>             404, on GCR as well
#
# That is why there is no per-mirror special case.
# ---------------------------------------------------------------------------

function Test-Manifest {
    # $true when the registry serves that exact repository:tag.
    param(
        [Parameter(Mandatory)][string]$Host_,
        [Parameter(Mandatory)][string]$Repository,
        [Parameter(Mandatory)][string]$Tag
    )
    $uri = "https://$Host_/v2/$Repository/manifests/$Tag"
    try {
        $response = Invoke-WebRequest -Uri $uri -Method Head -TimeoutSec 15 `
            -ErrorAction Stop -UseBasicParsing
        $status = [int]$response.StatusCode
    }
    catch {
        # Invoke-WebRequest throws on any non-2xx, and the exception carries
        # the response. 405 means HEAD is unsupported, not that the image is
        # missing, so it is retried with GET.
        $status = 0
        if ($_.Exception.Response) {
            $status = [int]$_.Exception.Response.StatusCode
        }
        if ($status -eq 405) {
            try {
                $uriGet = $uri
                $headers = @{ Accept = 'application/vnd.oci.image.index.v1+json' }
                $get = Invoke-WebRequest -Uri $uriGet -TimeoutSec 15 -Headers $headers `
                    -ErrorAction Stop -UseBasicParsing
                $status = [int]$get.StatusCode
            }
            catch {
                $status = 0
                if ($_.Exception.Response) {
                    $status = [int]$_.Exception.Response.StatusCode
                }
            }
        }
    }
    # 200 is an index; 401 is a token challenge for an anonymous pull and
    # equally healthy. Anything else means the tag is not there.
    return ($status -eq 200 -or $status -eq 401)
}

function Test-Mirror {
    # Returns the first repository the mirror is missing, or $null when it
    # serves all three. A mirror with node but not neo4j fails minutes into
    # the build, on the third FROM, with a `manifest unknown` naming no host.
    param([Parameter(Mandatory)][string]$Host_)
    foreach ($name in $BASE_TAGS.Keys) {
        if (-not (Test-Manifest -Host_ $Host_ -Repository "library/$name" -Tag $BASE_TAGS[$name])) {
            return "library/$name"
        }
    }
    return $null
}

function Resolve-BaseImages {
    # Sets the three BBCHI_MIRROR_* variables and appends the override file to
    # $script:ComposeArgs. Does nothing when Docker Hub is reachable, so an
    # ordinary run is byte-for-byte unchanged.
    $chosen = ''
    if ($env:BBCHI_MIRROR) {
        $chosen = $env:BBCHI_MIRROR -replace '^https?://', '' -replace '/$', ''
        Write-Say "BBCHI_MIRROR is set; using $chosen as given."
    }
    else {
        $hubStatus = 0
        try {
            $probe = 'https://auth.docker.io/token?scope=repository%3Adocker%2Fdockerfile%3Apull&service=registry.docker.io'
            $hub = Invoke-WebRequest -Uri $probe -TimeoutSec 12 -UseBasicParsing -ErrorAction Stop
            $hubStatus = [int]$hub.StatusCode
        }
        catch {
            if ($_.Exception.Response) { $hubStatus = [int]$_.Exception.Response.StatusCode }
        }
        if ($hubStatus -eq 200) { return }

        Write-Say "Docker Hub refused the anonymous token (status $hubStatus). Checking mirrors."
        foreach ($candidate in $MIRRORS) {
            $missing = Test-Mirror -Host_ $candidate
            if (-not $missing) {
                $chosen = $candidate
                Write-Say "  $candidate serves all three base images."
                break
            }
            Write-Say "  $candidate is missing: $missing"
        }
    }

    if (-not $chosen) {
        Write-Say 'No mirror answered; building against Docker Hub as before.'
        return
    }
    Write-Say "Base images will come from $chosen"
    $env:BBCHI_MIRROR_NODE = "$chosen/library/node:$($BASE_TAGS.node)"
    $env:BBCHI_MIRROR_PYTHON = "$chosen/library/python:$($BASE_TAGS.python)"
    $env:BBCHI_MIRROR_NEO4J = "$chosen/library/neo4j:$($BASE_TAGS.neo4j)"
    $script:ComposeArgs = $script:ComposeArgs + @('-f', $COMPOSE_MIRROR)
}

# ---------------------------------------------------------------------------
# .env
#
# Fresh secrets on first run, never overwritten afterwards. Base64 of random
# bytes is URL-safe once the padding is stripped, which matters because both
# values land unquoted in a dotenv line.
# ---------------------------------------------------------------------------

function New-UrlSafeSecret {
    param([int]$ByteCount)
    $bytes = New-Object byte[] $ByteCount
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).Replace('+', '').Replace('/', '').Replace('=', '')
}

function Write-EnvFile {
    if (-not (Test-Path -LiteralPath $TEMPLATE)) {
        Write-Die '.env.example is missing; the checkout is incomplete.'
    }
    Write-Say 'Creating .env with fresh secrets.'
    $secretKey = New-UrlSafeSecret -ByteCount 50
    $graphPassword = New-UrlSafeSecret -ByteCount 24
    if (-not $secretKey -or -not $graphPassword) {
        Write-Die 'Could not generate the secrets.'
    }

    $lines = foreach ($line in [IO.File]::ReadAllLines($TEMPLATE)) {
        if ($line.StartsWith('BBCHI_SECRET_KEY=')) { "BBCHI_SECRET_KEY=$secretKey" }
        elseif ($line.StartsWith('BBCHI_NEO4J_PASSWORD=')) { "BBCHI_NEO4J_PASSWORD=$graphPassword" }
        else { $line }
    }

    $temp = "$ENV_FILE.tmp"
    try {
        # No BOM: a dotenv parser reading the first key would see one.
        [IO.File]::WriteAllLines($temp, $lines, (New-Object Text.UTF8Encoding $false))
        Move-Item -LiteralPath $temp -Destination $ENV_FILE -Force
    }
    catch {
        if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
        Write-Say 'Close any editor or antivirus window that has it open, then run this file again.'
        Write-Die 'Could not replace .env.'
    }

    # `.env` holds two live credentials. A fresh file inherits the parent
    # folder's ACL, which on Windows commonly lets every local account read it.
    try {
        $acl = New-Object Security.AccessControl.FileSecurity
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
        $acl.SetAccessRuleProtection($true, $false)   # break inheritance, drop inherited
        $rule = New-Object Security.AccessControl.FileSystemAccessRule(
            $identity, 'FullControl', 'Allow')
        $acl.AddAccessRule($rule)
        Set-Acl -LiteralPath $ENV_FILE -AclObject $acl
    }
    catch {
        Write-Warn 'Could not restrict .env permissions. It is git-ignored; check who can read it.'
    }

    Write-Say '.env written.'
}

# ---------------------------------------------------------------------------
# Readiness (C-450)
# ---------------------------------------------------------------------------

function Wait-Ready {
    Write-Say "Waiting for /health/ready, up to $READY_TIMEOUT_SECONDS s."
    $deadline = (Get-Date).AddSeconds($READY_TIMEOUT_SECONDS)
    while ((Get-Date) -lt $deadline) {
        try {
            $body = Invoke-WebRequest -Uri "http://127.0.0.1:$APP_PORT/health/ready" `
                -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
            if ($body.Content -match '"status"\s*:\s*"ready"') { return $true }
        }
        catch {
            # Not up yet, or not ready yet. Either way, try again.
        }
        Start-Sleep -Seconds 2
    }

    Write-Warn "The service did not become ready in $READY_TIMEOUT_SECONDS s. Last container logs:"
    Invoke-Compose logs --tail 40 $APP_SERVICE | Out-Null
    Write-Say 'Runbook section 1 covers the known first-run failures.'
    Write-Say 'The full transcript of this run is in setup-log.txt next to the repository.'
    Write-Die 'Startup failed. Fix the cause above and run this file again.'
}

# ---------------------------------------------------------------------------
# First administrator (C-395-C-402, C-499)
#
# The email and password reach `bootstrap_admin` on stdin, one per line,
# exactly as the shell wizard does it. They never appear in a command line
# (which the process table exposes), never in `.env`, and never in the
# transcript. The staging file is overwritten with zeroes before deletion, so
# a later undelete does not recover it.
#
# `Read-Host -AsSecureString` is what batch had to stand on its head for.
# ---------------------------------------------------------------------------

function Invoke-AskAdmin {
    Write-Say 'Create the first application administrator now?'
    $answer = Read-Host 'Type y to create it, anything else to skip'
    if ($answer -notmatch '^[yY]') {
        Write-Say 'Skipped. Run this file again later to create it.'
        return
    }

    $email = Read-Host 'Initial administrator email'
    if (-not $email) {
        Write-Warn 'No email was entered; nothing was created.'
        return
    }

    $secure = Read-Host 'Password, not echoed, at least 10 characters' -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    }
    if (-not $password) {
        Write-Warn 'No password was read; nothing was created.'
        return
    }

    $stage = Join-Path ([IO.Path]::GetTempPath()) 'bbchi_admin.txt'
    $result = 1
    try {
        [IO.File]::WriteAllLines($stage, @($email, $password),
            (New-Object Text.UTF8Encoding $false))

        $result = Invoke-Compose exec -T $APP_SERVICE python apps/api/manage.py bootstrap_admin
        if ($null -eq $result) { $result = 1 }
    }
    finally {
        # Overwrite the bytes, then remove. `Remove-Item` alone leaves the
        # block on disk until something else reuses it.
        $password = $null
        if (Test-Path -LiteralPath $stage) {
            try {
                $length = (Get-Item -LiteralPath $stage).Length
                [IO.File]::WriteAllBytes($stage, (New-Object byte[] $length))
            }
            catch { }
            Remove-Item -LiteralPath $stage -Force -ErrorAction SilentlyContinue
        }
    }

    if ($result -ne 0) {
        Write-Warn 'bootstrap_admin failed. The app is running.'
        Write-Say 'Run this file again to retry, or create the account later.'
        return
    }
    Write-Say 'Administrator created.'
}

# ---------------------------------------------------------------------------
# Container file transfer
#
# Everything below runs inside the container, where Neo4j and the pinned
# LightFM build are. The image has no `data\` or `datasets\`, because they are
# git-ignored, so a host file the operator names is copied in and every output
# is copied back before the step returns.
# ---------------------------------------------------------------------------

function Push-In {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Name
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        Write-Warn "Not found: $Path"
        return $null
    }
    # `$null =` rather than `| Out-Null`: Invoke-Compose returns an exit code,
    # and a bare call would put that code on this function's output stream,
    # so the caller would receive `0` and a path.
    $mkdirCode = Invoke-Compose exec -T $APP_SERVICE python -c "from pathlib import Path; Path('/var/lib/bbchi/incoming').mkdir(parents=True, exist_ok=True)"
    if ($mkdirCode -ne 0) {
        Write-Warn 'Could not create the container incoming directory.'
        return $null
    }
    $copyCode = Invoke-Compose cp $Path "${APP_SERVICE}:$IN_CONTAINER_DATA/incoming/$Name"
    if ($copyCode -ne 0) {
        Write-Warn "Could not copy $Path into the container."
        return $null
    }
    return "$IN_CONTAINER_DATA/incoming/$Name"
}

function Pull-Out {
    param(
        [Parameter(Mandatory)][string]$ContainerPath,
        [Parameter(Mandatory)][string]$HostPath
    )

    $parent = Split-Path -Parent $HostPath
    New-Item -ItemType Directory -Force -Path $parent | Out-Null
    $stagedPath = Join-Path $parent ".bbchi-copy-$([guid]::NewGuid().ToString('N'))"
    $code = Invoke-Compose cp "${APP_SERVICE}:$ContainerPath" $stagedPath
    if ($code -ne 0 -or -not (Test-Path -LiteralPath $stagedPath)) {
        Remove-Item -LiteralPath $stagedPath -Recurse -Force -ErrorAction SilentlyContinue
        Write-Warn "Could not copy back $ContainerPath. The existing host copy was left untouched."
        return $false
    }

    try {
        if (Test-Path -LiteralPath $HostPath) {
            Remove-Item -LiteralPath $HostPath -Recurse -Force
        }
        Move-Item -LiteralPath $stagedPath -Destination $HostPath -Force
        return $true
    }
    catch {
        Remove-Item -LiteralPath $stagedPath -Recurse -Force -ErrorAction SilentlyContinue
        Write-Warn "Could not install the copied files at $HostPath."
        return $false
    }
}

function Read-PathOrDefault {
    # A default that is already known to be absent produces a file-not-found
    # that reads as a bug rather than as "run the collect step first".
    param(
        [Parameter(Mandatory)][string]$Prompt,
        [string]$Default = ''
    )
    if ($Default -and (Test-Path -LiteralPath $Default)) {
        $answer = Read-Host "$Prompt [$Default]"
        if (-not $answer) { return $Default }
        return $answer
    }
    return (Read-Host "$Prompt (blank to skip)")
}

# ---------------------------------------------------------------------------
# Data steps
# ---------------------------------------------------------------------------

function Invoke-StepWikidata {
    Write-Say 'Collecting the Wikidata seed.'
    Write-Say 'Writes a capped pilot sample under datasets\raw\wikidata. CC0.'
    Write-Say 'This talks to query.wikidata.org and takes a few minutes.'
    $code = Invoke-Compose exec -T $APP_SERVICE python google_drive/collect_wikidata_seed.py
    if ($code -ne 0) {
        Write-Say 'Check that Docker has network access, then run this file again.'
        Write-Die 'The collector failed.'
    }
    if (-not (Pull-Out '/app/datasets/raw/wikidata' (Join-Path $Root 'datasets/raw/wikidata'))) {
        Write-Die 'The collector succeeded but its seed could not be copied to the project. Retry after checking the host path.'
    }
    Write-Say 'Seed copied to datasets\raw\wikidata\'
}

function Invoke-StepImport {
    Write-Say 'Importing the seed into catalogue.json.'

    $seedDefault = Join-Path $Root 'datasets/raw/wikidata/catalog_seed.csv'
    $seed = Read-PathOrDefault -Prompt 'Seed CSV' -Default $seedDefault
    if (-not $seed) {
        Write-Die 'A seed CSV is required. Run the collect step first, menu option 1.'
    }
    $labels = Read-PathOrDefault -Prompt 'Entity-labels CSV, blank to skip' `
        -Default (Join-Path $Root 'datasets/raw/wikidata/entity_labels.csv')

    $seedIn = Push-In -Path $seed -Name 'catalog_seed.csv'
    if (-not $seedIn) { return }

    $labelsArgs = @()
    if ($labels) {
        $labelsIn = Push-In -Path $labels -Name 'entity_labels.csv'
        if ($labelsIn) { $labelsArgs = @('--labels', $labelsIn) }
    }
    else {
        Write-Warn 'No labels file. QIDs carry the genres; unnamed values go to review.'
    }

    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/import_catalogue.py `
        --seed $seedIn @labelsArgs `
        --out "$IN_CONTAINER_DATA/data/derived/catalogue.json" `
        --review-dir "$IN_CONTAINER_DATA/data/review"
    if ($code -ne 0) { Write-Die 'Import failed.' }

    if (-not (Pull-Out "$IN_CONTAINER_DATA/data/derived" (Join-Path $Root 'data/derived'))) {
        Write-Die 'Imported catalogue could not be copied back to data\derived\.'
    }
    if (-not (Pull-Out "$IN_CONTAINER_DATA/data/review" (Join-Path $Root 'data/review'))) {
        Write-Die 'Review file could not be copied back to data\review\.'
    }
    Write-Say 'catalogue.json written to data\derived\'
    Write-Say 'Review file written to data\review\. Values the taxonomy does not approve yet.'
}

function Invoke-StepLoad {
    Write-Say 'Loading catalogue.json into the graph.'
    $catalogue = Read-PathOrDefault -Prompt 'catalogue.json' `
        -Default (Join-Path $Root 'data/derived/catalogue.json')
    if (-not $catalogue) {
        Write-Die 'A catalogue is required. Run the import step first, menu option 2.'
    }
    $inside = Push-In -Path $catalogue -Name 'catalogue.json'
    if (-not $inside) { return }
    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/load_catalogue.py --catalogue $inside
    Write-Say 'Titles are now readable through the same query the API uses.'
    if ($code -ne 0) { Write-Die 'The load failed and nothing was written.' }
}

function Invoke-StepDownload {
    # Runs on the host, not in the container: the file is 250 MB and the
    # container has no business fetching it, and the trainers read it from
    # `data/raw/` after it has been copied in.
    Write-Say ''
    Write-Say 'Which MovieLens data do you want?'
    Write-Host '  1) ml-latest-small   100k ratings,   9k titles,  ~1 MB   seconds'
    Write-Host '  2) ml-25m            25M ratings,   62k titles,  ~250 MB  slow'
    Write-Host '  3) Cancel'
    $which = Read-Host 'Choice, default 1'
    if (-not $which) { $which = '1' }
    switch ($which) {
        '1' { $set = 'ml-latest-small' }
        '2' { $set = 'ml-25m' }
        default { Write-Say 'Nothing downloaded.'; return }
    }

    $caBundle = Read-Host 'Trusted CA bundle PEM path (Enter if not needed)'
    Write-Say "Downloading $set. A dropped connection resumes where it stopped."
    $script = Join-Path $ScriptDir 'fetch_data.py'
    $downloadArgs = @('--set', $set)
    if ($caBundle) { $downloadArgs += @('--ca-bundle', $caBundle) }
    & python $script @downloadArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Warn 'The download did not finish.'
        Write-Say "Run this step again and it continues from the byte it reached:"
        $retry = "python `"$script`" --set $set"
        if ($caBundle) { $retry += " --ca-bundle `"$caBundle`"" }
        Write-Say "  $retry"
        Write-Say 'If the error says CERTIFICATE_VERIFY_FAILED, use your trusted proxy CA bundle or install its root CA in Windows.'
        Write-Say 'You can also set SSL_CERT_FILE before starting the wizard; do not disable TLS verification.'
        return
    }
    Write-Say ''
    Write-Say 'The train step will find this file without being asked.'
}

function Invoke-StepVerify {
    Write-Say 'Verify manually downloaded MovieLens files.'
    Write-Say 'Give the verifier the ZIP or extracted folder; required CSVs are installed under data\raw\.'
    Write-Host '  1) ml-latest-small'
    Write-Host '  2) ml-25m'
    $which = Read-Host 'Dataset, default 2'
    if (-not $which) { $which = '2' }
    switch ($which) {
        '1' { $set = 'ml-latest-small' }
        '2' { $set = 'ml-25m' }
        default { Write-Warn 'Unknown dataset selection; nothing was verified.'; return }
    }
    Write-Say "Official ZIP: https://files.grouplens.org/datasets/movielens/$set.zip"

    $sourceDefault = Join-Path $Root "data/raw/$set.zip"
    if (-not (Test-Path -LiteralPath $sourceDefault)) {
        $nestedArchive = Join-Path $Root "data/raw/$set/$set.zip"
        $datasetFolder = Join-Path $Root "data/raw/$set"
        if (Test-Path -LiteralPath $nestedArchive) { $sourceDefault = $nestedArchive }
        elseif (Test-Path -LiteralPath $datasetFolder -PathType Container) { $sourceDefault = $datasetFolder }
        else { $sourceDefault = '' }
    }
    $source = Read-PathOrDefault -Prompt 'MovieLens ZIP or extracted folder path' -Default $sourceDefault
    if (-not $source -or -not (Test-Path -LiteralPath $source)) {
        Write-Warn 'Choose the downloaded ZIP or its extracted folder, then run verification again.'
        return
    }

    $verifier = Join-Path $ScriptDir 'verify_movielens.py'
    & python $verifier --set $set --source $source
    if ($LASTEXITCODE -ne 0) {
        Write-Warn 'Verification failed; no training files were installed.'
        return
    }
}

function Find-Ratings {
    # Both dataset folders are checked: the small one is what the download
    # step offers first, and the 25M path is what the runbook documents.
    foreach ($name in @('ml-25m', 'ml-latest-small')) {
        $candidate = Join-Path $Root "data/raw/$name/ratings.csv"
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    return ''
}

function Invoke-StepTrain {
    # Reachable from the interactive menu without a container, where every
    # command below would fail one at a time with a Docker error instead of
    # one clear sentence.
    if (-not (Test-ContainerRunning)) {
        Write-Warn 'The container is not running, so the trainers cannot reach it.'
        Write-Say 'Start it with option 1 or 2 from the first menu, then come back.'
        return
    }
    Write-Say 'Training the models.'
    # A downloaded dataset is found here without a prompt. Only when there is
    # none does the operator get asked for a path, which keeps the common
    # case from looking like the wizard forgot what it just downloaded.
    $found = Find-Ratings
    $ratings = Read-PathOrDefault -Prompt 'MovieLens ratings.csv, blank to skip' -Default $found
    if (-not $ratings) {
        Write-Warn 'No ratings.csv, so there is nothing to train on. Skipping the trainers.'
        return
    }

    $cataloguePath = Join-Path $Root 'data/derived/catalogue.json'
    if (-not (Test-Path -LiteralPath $cataloguePath)) {
        Write-Die 'There is no catalogue to train against. Run the import step first, menu option 2.'
    }

    $linksPath = Join-Path (Split-Path -Parent $ratings) 'links.csv'
    if (-not (Test-Path -LiteralPath $linksPath)) {
        $linksPath = Read-PathOrDefault -Prompt 'MovieLens links.csv (required for safe title matching)' -Default ''
    }
    if (-not $linksPath -or -not (Test-Path -LiteralPath $linksPath)) {
        Write-Die 'links.csv is required. Download a MovieLens dataset from the data menu.'
    }

    $ratingsIn = Push-In -Path $ratings -Name 'ratings.csv'
    if (-not $ratingsIn) { return }
    $linksIn = Push-In -Path $linksPath -Name 'links.csv'
    if (-not $linksIn) { return }
    # Re-push the catalogue rather than assuming it is still inside the
    # container; a rebuild or `down` between steps removes transient copies.
    $catIn = Push-In -Path $cataloguePath -Name 'catalogue.json'
    if (-not $catIn) { return }

    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/prepare_movielens.py `
        --ratings $ratingsIn --links $linksIn --catalogue $catIn `
        --out "$IN_CONTAINER_DATA/data/raw/interactions.csv"
    if ($code -ne 0) { Write-Die 'prepare_movielens.py failed.' }
    if (-not (Pull-Out "$IN_CONTAINER_DATA/data/raw/interactions.csv" (Join-Path $Root 'data/raw/interactions.csv'))) {
        Write-Die 'Prepared interactions could not be copied back to data\raw\.'
    }

    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/build_models.py --catalogue $catIn
    if ($code -ne 0) { Write-Die 'build_models.py failed.' }

    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/train_stage1.py `
        --interactions "$IN_CONTAINER_DATA/data/raw/interactions.csv"
    if ($code -ne 0) { Write-Die 'train_stage1.py failed.' }

    $code = Invoke-Compose exec -T $APP_SERVICE python scripts/train_stage2.py `
        --interactions "$IN_CONTAINER_DATA/data/raw/interactions.csv"
    if ($code -ne 0) { Write-Die 'train_stage2.py failed.' }

    Invoke-Compose exec -T $APP_SERVICE python scripts/build_models.py --check | Out-Null
    Write-Say 'Trained. models\ is a named volume, so it survives a rebuild of the image.'
}

# ---------------------------------------------------------------------------
# The data menu. Same options as the shell wizard, same order.
# ---------------------------------------------------------------------------

function Invoke-RunMenu {
    param([string]$Preset = '')

    $choice = $Preset
    if (-not $choice) {
        Write-Say ''
        Write-Say 'What would you like to do?'
        Write-Host '  1) Download the MovieLens ratings      needed before training'
        Write-Host '  2) Collect the Wikidata seed           needs internet'
        Write-Host '  3) Import the seed into catalogue.json  writes data\review\'
        Write-Host '  4) Load catalogue.json into the graph   required before the app shows titles'
        Write-Host '  5) Train the models                    needs option 1 done'
        Write-Host '  6) All of the above, in order'
        Write-Host '  7) Verify manually downloaded MovieLens files'
        Write-Host '  8) Nothing, just finish setup'
        $choice = Read-Host 'Choice, default 8'
        if (-not $choice) { $choice = '8' }
    }

    switch ($choice) {
        '1' { Invoke-StepDownload }
        '2' { if (Assert-DataContainer) { Invoke-StepWikidata } }
        '3' { if (Assert-DataContainer) { Invoke-StepImport } }
        '4' { if (Assert-DataContainer) { Invoke-StepLoad } }
        '5' { if (Assert-DataContainer) { Invoke-StepTrain } }
        '6' {
            if (-not (Assert-DataContainer)) { return }
            try {
                # Download first: "all of it" without ratings skips the
                # trainers with a warning, and the operator then has to run
                # the whole sequence again to get them.
                Invoke-StepDownload
                Invoke-StepWikidata
                Invoke-StepImport
                Invoke-StepLoad
                Invoke-StepTrain
            }
            catch {
                Write-Say 'Stopped after a failed step. Fix the cause above, then run this file again.'
                throw
            }
        }
        '7' { Invoke-StepVerify }
        '8' { Write-Say 'Nothing else to do.' }
        'verify' { Invoke-StepVerify }
        'download' { Invoke-StepDownload }
        'collect' { Invoke-StepWikidata }
        'import' { Invoke-StepImport }
        'load' { Invoke-StepLoad }
        'train' { Invoke-StepTrain }
        'all' { Invoke-RunMenu -Preset '6' }
        'none' { Write-Say 'Nothing else to do.' }
        default { Write-Warn 'Not a menu option. Nothing was run.' }
    }
}

# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------

function Get-EnvValue {
    param([Parameter(Mandatory)][string]$Name)
    $value = ''
    foreach ($line in [IO.File]::ReadAllLines($ENV_FILE)) {
        if ($line -match "^\s*$([regex]::Escape($Name))\s*=(.*)$") {
            $value = $Matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return $value
}

function Assert-RequiredEnv {
    if (-not (Test-Path -LiteralPath $ENV_FILE)) {
        Write-Say 'No .env file exists. Run Full setup (option 1) first to create it.'
        Write-Die 'The existing image cannot start without .env.'
    }

    $missing = @()
    if (-not (Get-EnvValue -Name 'BBCHI_SECRET_KEY')) {
        $missing += 'BBCHI_SECRET_KEY'
    }
    $graphPassword = Get-EnvValue -Name 'BBCHI_NEO4J_PASSWORD'
    if ($graphPassword.Length -lt 8) {
        $missing += 'BBCHI_NEO4J_PASSWORD (at least 8 characters)'
    }
    if ($missing.Count -gt 0) {
        Write-Say "The existing .env is missing required values: $($missing -join ', ')"
        Write-Say "Edit $ENV_FILE and fill them in; the wizard will not replace your existing .env."
        Write-Say 'Use a unique Neo4j password of at least 8 characters. Do not paste secrets into chat or logs.'
        Write-Die 'Required .env settings are incomplete; no container was started.'
    }
}

function Resolve-PrepareBuild {
    # The env file and the mirror probe are only needed by a path that builds
    # or starts something. `Status` and `Quit` must not leave a new `.env`
    # behind or spend twelve seconds probing a registry they will not use.
    if (Test-Path -LiteralPath $ENV_FILE) {
        Write-Say 'Using the existing .env, not overwritten.'
    }
    else {
        Write-EnvFile
    }
    Assert-RequiredEnv
    Resolve-BaseImages
}

function Invoke-StageStart {
    # No build, and no registry probe: both exist to get images, and an image
    # that is already built needs neither. Still validate the required settings
    # before Compose starts a container that can only enter a restart loop.
    Assert-RequiredEnv
    Write-Say 'Starting the existing image without rebuilding.'
    $code = Invoke-Compose up -d
    if ($code -ne 0) { Write-Die 'docker compose failed. The container did not start.' }
    $null = Wait-Ready
}

function Invoke-StageRebuild {
    Write-Say 'Rebuilding. Layer cache is kept, so unchanged steps are not repeated.'
    Write-Say 'The first build downloads images; later ones only fetch what changed.'
    Write-Say 'Build output will stream below; the first build can take several minutes. Please do not interrupt it.'
    $code = Invoke-Compose up -d --build
    if ($code -ne 0) {
        # Print the guidance *before* exiting; `Write-Die` calls `exit`, so a
        # line after it would never run. The batch version had the same trap.
        Write-Say 'Read the output above. Runbook section 1 lists the known causes.'
        Write-Say 'The full transcript is in setup-log.txt.'
        Write-Die 'docker compose failed. The container did not start.'
    }
    $null = Wait-Ready
}

function Invoke-StageStatus {
    Write-Say 'Container state:'
    Invoke-Compose ps | Out-Null
    Write-Say 'Last 40 log lines:'
    Invoke-Compose logs --tail 40 $APP_SERVICE | Out-Null
    Write-Say 'The same output is in setup-log.txt.'
}

function Test-ContainerRunning {
    # `exec` is the honest test: it fails when nothing is running, and it
    # needs no parsing of `ps` output or container-name formats.
    $code = Invoke-Compose exec -T $APP_SERVICE true
    return ($code -eq 0)
}

function Assert-DataContainer {
    if (Test-ContainerRunning) { return $true }
    Write-Warn 'The app container is stopped, so this data step cannot run.'
    Write-Say 'Return to the first menu and choose 2) Start only, then reopen the Data menu.'
    return $false
}

function Invoke-StageData {
    # The download step runs on the host and needs no container, so the
    # liveness check must not stand in front of the whole menu: a first-time
    # operator needs the data before there is anything to run it in.
    #
    # An empty $Data means the menu is about to be shown, and option 1 in it
    # is the download. Refusing here would hide that option from exactly the
    # person who needs it, so the check is left to the step that runs.
    $needsContainer = @('2', '3', '4', '5', '6', 'collect', 'import', 'load', 'train', 'all') -contains $Data
    if ($Data -and $needsContainer -and -not (Test-ContainerRunning)) {
        Write-Warn 'The container is not running, so this step cannot reach it.'
        Write-Say 'Run option 1 or 2 from the first menu, or download the data with -Data download.'
        return
    }
    Invoke-RunMenu -Preset $Data
}

# ---------------------------------------------------------------------------
# Help
# ---------------------------------------------------------------------------

function Show-Help {
    Write-Say 'Guided first run for Windows.'
    Write-Say ''
    Write-Say '  dev_up.bat            ask what to do, then do it'
    Write-Say '  dev_up.bat 1          full setup: build, wait, create the admin'
    Write-Say '  dev_up.bat 2          start only: reuse the image already built'
    Write-Say '  dev_up.bat 3          rebuild, then start and wait'
    Write-Say '  dev_up.bat 4          the data menu, against a running container'
    Write-Say '  dev_up.bat 5          status and the last 40 log lines'
    Write-Say '  dev_up.bat 6          quit'
    Write-Say ''
    Write-Say '  dev_up.bat 4 -Data download  fetch the ratings without the menu'
    Write-Say '  dev_up.bat 4 -Data verify    verify a manually downloaded dataset'
    Write-Say '  dev_up.bat 4 -Data train     run one data step without the menu'
    Write-Say ''
    Write-Say 'Environment:'
    Write-Say '  BBCHI_MIRROR          pin a registry mirror instead of probing'
    Write-Say '  APP_PORT              publish on another port (default 8000)'
    Write-Say ''
    Write-Say 'The administrator email and password are read from this console and'
    Write-Say 'sent to bootstrap_admin on stdin. They never appear in a command'
    Write-Say 'line, in .env, or in setup-log.txt. See docs/runbook.md section 1.'
}

# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if ($Help) { Show-Help; exit 0 }

Initialize-Log
Assert-Docker

if (-not $Stage) {
    Write-Say ''
    Write-Say 'What do you want to do?'
    Write-Host '  1) Full setup      build, wait for ready, create the admin'
    Write-Host '  2) Start only      use the image already built, wait for ready'
    Write-Host '  3) Rebuild         re-run the build, then start and wait'
    Write-Host '  4) Data menu       the app is already running'
    Write-Host '  5) Status and logs show what is running and why it is not ready'
    Write-Host '  6) Quit'
    $Stage = Read-Host 'Choice, default 1'
    if (-not $Stage) { $Stage = '1' }
}

try {
    switch ($Stage) {
        '1' {
            Resolve-PrepareBuild
            Invoke-StageRebuild
            Invoke-AskAdmin
            Invoke-RunMenu -Preset $Data
            Write-Say ''
            Write-Say "Open http://127.0.0.1:$APP_PORT/ and sign in."
        }
        '2' {
            Invoke-StageStart
            Invoke-RunMenu -Preset $Data
        }
        '3' {
            Resolve-PrepareBuild
            Invoke-StageRebuild
            Invoke-RunMenu -Preset $Data
        }
        '4' { Invoke-StageData }
        '5' { Invoke-StageStatus }
        '6' { Write-Say 'Nothing was done.' }
        default {
            Write-Warn 'Not a menu option. Nothing was run.'
            Complete-Wizard 1
        }
    }
}
catch {
    # Dot-sourced: the file stops here, the operator's window stays open, and
    # the code is left where they can look at it. Everything reaching this
    # point is a stop the wizard asked for or a bug; either way the session
    # should survive and the message above says which.
    $global:BEBINCHI_WIZARD_EXIT = 1
    Write-Say ''
    Write-Say 'The wizard stopped. The message above says why.'
    return
}

$global:BEBINCHI_WIZARD_EXIT = 0
Complete-Wizard 0
