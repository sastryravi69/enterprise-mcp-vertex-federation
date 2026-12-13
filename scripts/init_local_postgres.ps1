<#
.SYNOPSIS
Idempotent bootstrap script for local Windows PostgreSQL 16 (Milestone 1).

.DESCRIPTION
Creates database `enterprise_mcp` if missing, executes `schema.sql` and
`semantic_views.sql` with `ON_ERROR_STOP=1`, and enforces least-privilege
attributes and password on `mcp_readonly` and `semantic_owner`.
#>
[CmdletBinding()]
param(
    [string]$PsqlPath = "C:\Program Files\PostgreSQL\16\bin\psql.exe",
    [string]$PgHost = $(if ($env:V2_PG_HOST) { $env:V2_PG_HOST } else { "127.0.0.1" }),
    [int]$Port = $(if ($env:V2_PG_PORT) { [int]$env:V2_PG_PORT } else { 5432 }),
    [string]$AdminUser = "postgres",
    [string]$Database = $(if ($env:V2_PG_DATABASE) { $env:V2_PG_DATABASE } else { "enterprise_mcp" }),
    [string]$ReadonlyUser = $(if ($env:V2_PG_USER) { $env:V2_PG_USER } else { "mcp_readonly" }),
    [string]$ReadonlyPassword = $(if ($env:V2_PG_PASSWORD) { $env:V2_PG_PASSWORD } else { "mcp_readonly_dev" })
)

$ErrorActionPreference = "Stop"

function Assert-SafeIdentifier {
    param([string]$Name, [string]$Label)
    if ($Name -notmatch "^[A-Za-z_][A-Za-z0-9_]*$") {
        throw "Unsafe SQL identifier for ${Label}: '$Name'"
    }
}

function Invoke-Psql {
    param(
        [string[]]$Arguments,
        [string]$StdinSql = $null
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        if (-not [string]::IsNullOrEmpty($StdinSql)) {
            $output = $StdinSql | & $PsqlPath @Arguments 2>&1
        }
        else {
            $output = & $PsqlPath @Arguments 2>&1
        }
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
    return [PSCustomObject]@{
        ExitCode = $code
        Output   = ($output | Out-String).Trim()
    }
}

if (-not (Test-Path $PsqlPath)) {
    throw "psql.exe not found at '$PsqlPath'. Install PostgreSQL 16 or pass -PsqlPath."
}

Assert-SafeIdentifier -Name $AdminUser -Label "AdminUser"
Assert-SafeIdentifier -Name $Database -Label "Database"
Assert-SafeIdentifier -Name $ReadonlyUser -Label "ReadonlyUser"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$SchemaSql = Join-Path $RepoRoot "src\v2_core\semantic\schema.sql"
$ViewsSql = Join-Path $RepoRoot "src\v2_core\semantic\semantic_views.sql"

if (-not (Test-Path $SchemaSql)) {
    throw "Missing schema file: $SchemaSql"
}
if (-not (Test-Path $ViewsSql)) {
    throw "Missing semantic views file: $ViewsSql"
}

$originalPgPassword = $env:PGPASSWORD
try {
    # 1. Probe postgres superuser connectivity without hanging on interactive prompt.
    $probe = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", "postgres",
        "-w", "-v", "ON_ERROR_STOP=1", "-Atqc", "SELECT 1;"
    )

    if ($probe.ExitCode -ne 0) {
        $needsPassword = $probe.Output -match "no password supplied|password authentication failed"
        if ($needsPassword -and [string]::IsNullOrEmpty($env:PGPASSWORD)) {
            if ([Environment]::UserInteractive -and -not [Console]::IsInputRedirected) {
                $secure = Read-Host "Enter PostgreSQL password for user '$AdminUser'" -AsSecureString
                $bstr = [System.Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
                try {
                    $env:PGPASSWORD = [System.Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
                }
                finally {
                    [System.Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
                }
                $probe = Invoke-Psql -Arguments @(
                    "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", "postgres",
                    "-w", "-v", "ON_ERROR_STOP=1", "-Atqc", "SELECT 1;"
                )
            }
            else {
                Write-Error "PGPASSWORD for PostgreSQL user '$AdminUser' on ${PgHost}:${Port} is required ($($probe.Output)). Set `$env:PGPASSWORD and re-run."
                exit 2
            }
        }
        if ($probe.ExitCode -ne 0) {
            throw "Failed to connect to PostgreSQL as '$AdminUser' on ${PgHost}:${Port}: $($probe.Output)"
        }
    }

    Write-Host "[1/5] Connected to PostgreSQL at ${PgHost}:${Port} as '$AdminUser'."

    # 2. Create database if missing.
    $dbCheck = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", "postgres",
        "-w", "-v", "ON_ERROR_STOP=1", "-Atqc",
        "SELECT 1 FROM pg_database WHERE datname = '$Database';"
    )
    if ($dbCheck.ExitCode -ne 0) {
        throw "Database existence check failed: $($dbCheck.Output)"
    }
    if ($dbCheck.Output.Trim() -ne "1") {
        $createDb = Invoke-Psql -Arguments @(
            "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", "postgres",
            "-w", "-v", "ON_ERROR_STOP=1", "-c", "CREATE DATABASE `"$Database`";"
        )
        if ($createDb.ExitCode -ne 0) {
            throw "CREATE DATABASE `"$Database`" failed: $($createDb.Output)"
        }
        Write-Host "[2/5] Created database '$Database'."
    }
    else {
        Write-Host "[2/5] Database '$Database' already exists."
    }

    # 3. Apply schema.sql and semantic_views.sql with ON_ERROR_STOP=1.
    $schemaRes = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", $Database,
        "-w", "-v", "ON_ERROR_STOP=1", "-f", $SchemaSql
    )
    if ($schemaRes.ExitCode -ne 0) {
        throw "Applying schema.sql failed: $($schemaRes.Output)"
    }
    Write-Host "[3/5] Applied schema.sql cleanly."

    $viewsRes = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", $Database,
        "-w", "-v", "ON_ERROR_STOP=1", "-f", $ViewsSql
    )
    if ($viewsRes.ExitCode -ne 0) {
        throw "Applying semantic_views.sql failed: $($viewsRes.Output)"
    }
    Write-Host "[4/5] Applied semantic_views.sql cleanly."

    # 4. Enforce exact role attributes and password on mcp_readonly and semantic_owner.
    $escapedPass = $ReadonlyPassword.Replace("'", "''")
    $roleSql = @"
ALTER ROLE semantic_owner WITH NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
ALTER ROLE $ReadonlyUser WITH LOGIN PASSWORD '$escapedPass' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
"@
    $roleRes = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $AdminUser, "-d", $Database,
        "-w", "-v", "ON_ERROR_STOP=1", "-f", "-"
    ) -StdinSql $roleSql
    if ($roleRes.ExitCode -ne 0) {
        throw "Role hardening failed: $($roleRes.Output)"
    }

    # 5. Verify least-privilege login as mcp_readonly.
    $env:PGPASSWORD = $ReadonlyPassword
    $verifyRes = Invoke-Psql -Arguments @(
        "-h", $PgHost, "-p", "$Port", "-U", $ReadonlyUser, "-d", $Database,
        "-w", "-v", "ON_ERROR_STOP=1", "-Atqc",
        "SELECT rolname || '|login=' || rolcanlogin || '|super=' || rolsuper || '|bypassrls=' || rolbypassrls FROM pg_roles WHERE rolname = '$ReadonlyUser';"
    )
    if ($verifyRes.ExitCode -ne 0) {
        throw "Verification login as '$ReadonlyUser' failed: $($verifyRes.Output)"
    }
    Write-Host "[5/5] Verified role '$ReadonlyUser': $($verifyRes.Output)"
}
finally {
    if ($null -eq $originalPgPassword) {
        Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    }
    else {
        $env:PGPASSWORD = $originalPgPassword
    }
}
