<#
Author: Ralph Danquah-Acquah, danquahr@iastate.edu
Date: 3 December 2026
Purpose: Configure this computer and register a daily update for an existing app.

Use -ConfigureOnly to write local configuration without registering a task.
Use -ProbeOnly to configure and test the licensed environment without publishing.
An ordinary run probes first, then registers a signed-in-user task at 07:00 Central.
No passwords, tokens, security-policy changes, or new ArcGIS items are created.
#>
[CmdletBinding()]
param(
    [string]$InferencePython,
    [string]$ProInstallPath,
    [string]$ProPython,
    [string]$TaskName,
    [switch]$ConfigureOnly,
    [switch]$ProbeOnly
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $projectRoot 'output\daily_update_config.json'
$journalPath = Join-Path $projectRoot 'output\deployment.json'
$setupFolder = Join-Path $projectRoot 'output\task_setup'
$backupFolder = Join-Path $setupFolder 'before'
$runner = Join-Path $PSScriptRoot 'run_daily_update.cmd'

# Require a completed deployment. Setup never invents or creates hosted items.
if ($ConfigureOnly -and $ProbeOnly) { throw 'Choose ConfigureOnly or ProbeOnly, not both.' }
if (-not (Test-Path -LiteralPath $journalPath -PathType Leaf)) {
    throw 'Build your deployment first, then retain output\deployment.json.'
}
$journal = Get-Content -LiteralPath $journalPath -Raw | ConvertFrom-Json
$deployment = @{}
foreach ($role in @('app', 'webmap', 'service')) {
    $id = [string]$journal.$role.id
    if ($id -notmatch '^[0-9a-fA-F]{32}$') { throw "Missing or invalid journal ID: $role" }
    $deployment[$role] = $id
}
if ((Get-TimeZone).Id -ne 'Central Standard Time') {
    throw 'This 07:00 Chicago schedule requires Windows Central Standard Time. Review the schedule before changing the computer time zone.'
}

# Reuse local settings, but reject an unexpected switch to a different deployment.
$previousConfig = $null
if (Test-Path -LiteralPath $configPath -PathType Leaf) {
    $previousConfig = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    foreach ($role in @('app', 'webmap', 'service')) {
        if ($previousConfig.deployment.$role -ne $deployment[$role]) {
            throw 'Existing configuration and deployment journal disagree. Review both before registering.'
        }
    }
    if (-not $InferencePython) { $InferencePython = $previousConfig.inference_python }
    if (-not $ProInstallPath) { $ProInstallPath = $previousConfig.pro_install }
    if (-not $ProPython) { $ProPython = $previousConfig.pro_python }
    if (-not $TaskName) { $TaskName = $previousConfig.task_name }
}
if (-not $TaskName) { $TaskName = 'Raccoon River Nitrate - Daily Update' }
if ($TaskName -match '[\\/]') { throw 'Use a task name without slash characters.' }

# Interpreter paths are setup inputs, not paths copied from the author's computer.
if (-not $InferencePython) {
    $projectSettings = Get-Content -LiteralPath (Join-Path $projectRoot 'settings.json') -Raw | ConvertFrom-Json
    $InferencePython = $projectSettings.inference_python
}
if (-not $InferencePython -or -not (Test-Path -LiteralPath $InferencePython -PathType Leaf)) {
    throw 'Supply -InferencePython with the separate scikit-learn 1.8.0 environment python.exe.'
}
$InferencePython = (Resolve-Path -LiteralPath $InferencePython).Path
if (-not $ProInstallPath) {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\ArcGIS\Pro'),
        (Join-Path $env:ProgramFiles 'ArcGIS\Pro')
    )
    $ProInstallPath = $candidates | Where-Object {
        Test-Path -LiteralPath (Join-Path $_ 'bin\Python\Scripts\activate.bat') -PathType Leaf
    } | Select-Object -First 1
}
if (-not $ProInstallPath) { throw 'Supply -ProInstallPath with the ArcGIS Pro installation folder.' }
$ProInstallPath = (Resolve-Path -LiteralPath $ProInstallPath).Path
if (-not $ProPython) {
    $ProPython = Join-Path $ProInstallPath 'bin\Python\envs\arcgispro-py3\python.exe'
}
$ProPython = (Resolve-Path -LiteralPath $ProPython).Path
$activation = Join-Path $ProInstallPath 'bin\Python\Scripts\activate.bat'
foreach ($file in @($activation, $ProPython, $runner)) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Required runtime file missing: $file" }
}
if ($ProPython -eq $InferencePython) { throw 'Use separate Pro and prediction environments.' }

# Create export locations before any registration, and preserve existing settings.
New-Item -ItemType Directory -Path $backupFolder -Force | Out-Null
$stamp = [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
$configExisted = Test-Path -LiteralPath $configPath -PathType Leaf
$configBackup = Join-Path $backupFolder "config_$stamp.json"
if ($configExisted) { Copy-Item -LiteralPath $configPath -Destination $configBackup }
$existing = Get-ScheduledTask -TaskName $TaskName -TaskPath '\' -ErrorAction SilentlyContinue
if ($existing) {
    $escapedRunner = $runner.Replace("'", "''")
    $sameRunner = @($existing.Actions | Where-Object {
        $_.Arguments.Contains($runner) -or $_.Arguments.Contains($escapedRunner)
    }).Count -gt 0
    if (-not $sameRunner) { throw 'An existing task with this name runs another program. Nothing was replaced.' }
    Export-ScheduledTask -TaskName $TaskName -TaskPath '\' |
        Set-Content -LiteralPath (Join-Path $backupFolder "task_$stamp.xml") -Encoding Unicode
}
$config = [ordered]@{
    inference_python = $InferencePython
    pro_install = $ProInstallPath
    pro_python = $ProPython
    task_name = $TaskName
    time_zone = 'America/Chicago'
    windows_time_zone = 'Central Standard Time'
    deployment = $deployment
}
$configTemporary = "$configPath.tmp"
try {
    $config | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $configTemporary -Encoding UTF8
    Move-Item -LiteralPath $configTemporary -Destination $configPath -Force
    if ($ConfigureOnly) {
        Write-Output "Configuration saved: $configPath. No task was registered."
        return
    }

    # Test licensing, owner access and item identity before replacing the task.
    & $runner --probe-only
    if ($LASTEXITCODE -ne 0) { throw 'The environment/deployment probe failed. Read output\daily_logs.' }
    if ($ProbeOnly) {
        Write-Output 'Probe passed. No task was registered and no forecasts were published.'
        return
    }

    # Use an interactive Windows token, matching the supported tested logon mode.
    $command = "& '" + $runner.Replace("'", "''") + "'; exit `$LASTEXITCODE"
    $arguments = '-NoLogo -NoProfile -NonInteractive -WindowStyle Hidden -Command "' + $command + '"'
    $action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" `
        -Argument $arguments -WorkingDirectory $projectRoot
    $trigger = New-ScheduledTaskTrigger -Daily -At '07:00'
    $nextRun = (Get-Date).Date.AddHours(7)
    if ($nextRun -le (Get-Date)) { $nextRun = $nextRun.AddDays(1) }
    # An offset-free boundary follows Windows Central time and daylight saving.
    $trigger.StartBoundary = $nextRun.ToString('yyyy-MM-ddTHH:mm:ss')
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun `
        -MultipleInstances IgnoreNew -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 15) `
        -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries
    $windowsUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $principal = New-ScheduledTaskPrincipal -UserId $windowsUser -LogonType Interactive -RunLevel Limited
    $task = New-ScheduledTask -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description 'Refresh the configured Raccoon nitrate deployment daily at 07:00 Chicago. Logs: output\daily_logs.'
    Register-ScheduledTask -TaskName $TaskName -TaskPath '\' -InputObject $task -Force | Out-Null
} catch {
    # Restore prior local configuration if validation or registration fails.
    if ($configExisted) { Copy-Item -LiteralPath $configBackup -Destination $configPath -Force }
    elseif (Test-Path -LiteralPath $configPath) { Remove-Item -LiteralPath $configPath }
    throw
}

# Export a record after registration. An export failure is separate from registration.
try {
    Export-ScheduledTask -TaskName $TaskName -TaskPath '\' |
        Set-Content -LiteralPath (Join-Path $setupFolder "task_$stamp.xml") -Encoding Unicode
} catch {
    Write-Warning 'Task registered, but XML export failed. Inspect the task in Task Scheduler.'
}
Get-ScheduledTask -TaskName $TaskName -TaskPath '\' |
    Select-Object -Property @('TaskName', 'TaskPath', 'State', 'Principal', 'Settings', 'Triggers', 'Actions') |
    ConvertTo-Json -Depth 5
