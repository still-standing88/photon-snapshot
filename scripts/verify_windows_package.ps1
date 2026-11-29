param(
    [string]$MsiPath = 'dist\installer\PhotonSnapshot-1.0.0.msi',
    [string]$ReportDir = 'qa-artifacts',
    [string]$Version = '1.0.0'
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $ReportDir | Out-Null
$reportRoot = (Resolve-Path -LiteralPath $ReportDir).Path
$installer = (Resolve-Path -LiteralPath $MsiPath).Path
$installedFolder = Join-Path $env:LOCALAPPDATA 'Joybytes\PhotonSnapshot'
$installedExe = Join-Path $installedFolder 'PhotonSnapshot.exe'
$vendorKey = 'Software\Joybytes\PhotonSnapshot'
$registration = "HKCU:\$vendorKey"
$classes = 'HKCU:\Software\Classes'
$progId = 'PhotonSnapshot.jpg'
$application = "$classes\Applications\PhotonSnapshot.exe"
$registeredApps = 'HKCU:\Software\RegisteredApplications'
if ((Test-Path -LiteralPath $registration) -or (Test-Path -LiteralPath $installedFolder) -or
    (Test-Path -LiteralPath 'HKCU:\Software\still-standing88\Photon Snapshot')) {
    throw 'The installer smoke test requires a clean user account.'
}

function Get-RegistryValue($Path, $Name) {
    $key = Get-Item -LiteralPath $Path -ErrorAction SilentlyContinue
    if ($key) { $key.GetValue($Name) }
}

$installLog = Join-Path $reportRoot 'msi-install.log'
$installArguments = @('/i', ('"' + $installer + '"'), '/qn', '/norestart', 'ADDLOCAL=ProductFeature',
    '/L*v', ('"' + $installLog + '"'))
$installProcess = Start-Process msiexec.exe -ArgumentList $installArguments -PassThru -Wait -WindowStyle Hidden
Write-Output "MSI install exit: $($installProcess.ExitCode)"
if ($installProcess.ExitCode -notin @(0, 3010)) { throw "Installation failed; see $installLog" }
$record = @{install_exit=$installProcess.ExitCode; passed=$false}
$extensions = @()
$originalPlatform = $env:QT_QPA_PLATFORM
try {
    if (-not (Test-Path -LiteralPath $installedExe)) { throw 'Installed executable is missing.' }
    if (-not (Test-Path -LiteralPath (Join-Path $installedFolder 'LICENSE'))) { throw 'Installed license is missing.' }
    $identity = (Get-Item -LiteralPath $installedExe).VersionInfo
    if ($identity.FileDescription -cne 'Photon Snapshot' -or $identity.ProductName -cne 'Photon Snapshot' -or
        $identity.CompanyName -cne 'Joybytes' -or [version]$identity.FileVersion -ne [version]"$Version.0" -or
        [version]$identity.ProductVersion -ne [version]"$Version.0") {
        throw 'Windows executable identity or version does not match the release.'
    }
    $record.installed_version = $identity.FileVersion
    $record.installed_folder = $installedFolder
    $openCommand = '"' + $installedExe + '" "%1"'
    if ((Get-RegistryValue $registration 'InstallDir').TrimEnd('\') -ne $installedFolder -or
        (Get-RegistryValue $registeredApps 'Photon Snapshot') -ne "$vendorKey\Capabilities" -or
        (Get-RegistryValue $application 'FriendlyAppName') -cne 'Photon Snapshot' -or
        (Get-RegistryValue "$application\shell\open\command" '') -ne $openCommand -or
        (Get-RegistryValue "$classes\$progId\shell\open\command" '') -ne $openCommand) {
        throw 'Windows did not register the installed Photon Snapshot application correctly.'
    }
    $env:QT_QPA_PLATFORM = 'offscreen'
    $smokeFolder = Join-Path $reportRoot 'installed-release-smoke'
    $smoke = Start-Process $installedExe -ArgumentList '--self-test', ('"' + $smokeFolder + '"') -PassThru -Wait -WindowStyle Hidden
    Write-Output "Installed smoke exit: $($smoke.ExitCode)"
    $record.smoke = Get-Content -Raw -LiteralPath (Join-Path $smokeFolder 'release-smoke.json') | ConvertFrom-Json
    if ($smoke.ExitCode -ne 0 -or -not $record.smoke.passed) { throw 'Installed workflow checks failed.' }
    $extensions = $record.smoke.openable_extensions
    if (-not $extensions) { throw 'The packaged app did not report its supported image extensions.' }
    $capabilities = "$registration\Capabilities\FileAssociations"
    if (Compare-Object $extensions (Get-Item -LiteralPath $capabilities).GetValueNames()) {
        throw 'The registered format list differs from the packaged app.'
    }
    foreach ($extension in $extensions) {
        if ((Get-RegistryValue $capabilities $extension) -ne $progId -or
            (Get-RegistryValue "$classes\$extension\OpenWithProgids" $progId) -ne '' -or
            (Get-RegistryValue "$application\SupportedTypes" $extension) -ne '') {
            throw "Windows Open with registration is missing for $extension."
        }
    }
    $record.binary_sha256 = (Get-FileHash -LiteralPath $installedExe -Algorithm SHA256).Hash
    $distributionExe = Join-Path $PSScriptRoot '..\dist\app.dist\PhotonSnapshot.exe'
    if ($record.binary_sha256 -ne (Get-FileHash -LiteralPath $distributionExe -Algorithm SHA256).Hash) {
        throw 'Installed binary differs from the verified distribution.'
    }
    foreach ($name in @('PhotonSnapshot.exe.sig', 'windows-x64-manifest.json')) {
        $source = Join-Path (Split-Path -Parent $distributionExe) $name
        if (Test-Path -LiteralPath $source) {
            $installed = Join-Path $installedFolder $name
            if ((Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash -ne
                (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash) {
                throw "Installed signing file differs from the verified distribution: $name"
            }
        }
    }
} finally {
    $env:QT_QPA_PLATFORM = $originalPlatform
    $uninstallLog = Join-Path $reportRoot 'msi-uninstall.log'
    $uninstallArguments = @('/x', ('"' + $installer + '"'), '/qn', '/norestart',
        '/L*v', ('"' + $uninstallLog + '"'))
    $uninstall = Start-Process msiexec.exe -ArgumentList $uninstallArguments -PassThru -Wait -WindowStyle Hidden
    $record.uninstall_exit = $uninstall.ExitCode
    $record.executable_removed = -not (Test-Path -LiteralPath $installedExe)
    $record.registration_removed = -not (Test-Path -LiteralPath $registration)
    $record.install_folder_removed = -not (Test-Path -LiteralPath $installedFolder)
    $record.associations_removed = ($null -eq (Get-RegistryValue $registeredApps 'Photon Snapshot')) -and
        ($null -eq (Get-RegistryValue $application 'FriendlyAppName'))
    foreach ($extension in $extensions) {
        $record.associations_removed = $record.associations_removed -and
            ($null -eq (Get-RegistryValue "$classes\$extension\OpenWithProgids" $progId))
    }
    $record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $reportRoot 'installer-verification.json') -Encoding utf8
}
if ($record.uninstall_exit -notin @(0, 3010) -or -not $record.executable_removed -or
    -not $record.registration_removed -or -not $record.install_folder_removed -or -not $record.associations_removed) {
    throw 'Test installation cleanup failed; inspect msi-uninstall.log.'
}
$record.passed = $true
$record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $reportRoot 'installer-verification.json') -Encoding utf8
$record | ConvertTo-Json -Depth 5
